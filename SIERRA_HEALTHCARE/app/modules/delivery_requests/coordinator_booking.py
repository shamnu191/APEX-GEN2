"""Healthcare coordinator line actions. Draft reads never post or claim stock.

The caller locks the number namespace, then request PO scope and the pending
request. The final submission owns the response, notification and transaction.
The only stock writer here is the canonical Operations booking service.
"""
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
import re
from uuid import uuid4

from flask import current_app
from sqlalchemy import func, or_, select, tuple_

from ...core.delivery_cost_access import item_cost_visibility_predicate
from ...core.timezone import business_today
from ...core.workflow_actions import authorize
from ...extensions import db
from ..asn_booking import services as asn
from ..asn_booking.access import require_action
from ..asn_booking.lifecycle import approval_date
from ..asn_booking.models import ASNBooking, INITIAL_STATUSES
from ..guarantee_letters import access as gl_access
from ..inventory.internal_movements import lock_inventory_receipts
from ..inventory.models import InventoryReceipt as Receipt, InventoryReceiptLocation as Position
from ..inventory.physical_export import shelf_life_fraction
from ..items.excel_units import label_history
from ..items.models import Item
from ..locations.models import Location
from ..operations import booking_services
from ..operations.models import OperationsBooking as Booking
from ..operations_stock_holdings.queries import eligible_sources, source_order, serialize_source
from ..operations_stock_holdings.rules import normalize_draft, validate_fefo
from ..warehouse_stock_holdings.accounting import whole
from . import shared_asn
from .models import DeliveryRequestLine
from .quantity_eligibility import preparation_quantity_snapshots_by_line_ids
from .request_quantities import response_requested_quantity

_PAGE_SIZE = 25
_NEW_KEYS = {'line_id', 'action', 'quantity', 'asn_number', 'status', 'delivery_date', 'allocations'}
_EXISTING_KEYS = {'line_id', 'action', 'asn_number', 'id', 'review'}


class BookingError(ValueError):
    def __init__(self, message, line_id=None, status_code=400):
        super().__init__(message)
        self.line_id = str(line_id) if line_id else None
        self.status_code = status_code


@contextmanager
def _on_line(identity):
    try:
        yield
    except BookingError:
        raise
    except PermissionError as exc:
        raise BookingError(str(exc), identity, 403) from exc
    except ValueError as exc:
        raise BookingError(str(exc), identity, getattr(exc, 'status_code', 400)) from exc


def _respond(actor):
    authorize(actor, 'operations_asn_requests')
    authorize(actor, 'operations_asn_requests', True)
    if getattr(actor, 'access_status', 'ACTIVE') != 'ACTIVE':
        raise PermissionError('An active coordinator account is required.')


def _new_rights(actor):
    require_action(actor, 'create')
    require_action(actor, 'allocate')


def _allowed(fn, *args):
    try:
        fn(*args)
        return True
    except PermissionError:
        return False


def options(actor):
    respond = _allowed(_respond, actor)
    create = respond and _allowed(_new_rights, actor)
    return dict(create=create, approve=create and _allowed(require_action, actor, 'status'),
                existing=respond and shared_asn.can_share(actor),
                gl=create and _allowed(gl_access.require, actor, 'print'))


def _source_line(row, line):
    if (not row.is_po_delivery or line.delivery_request_id != row.id or not line.operations_entry_id
            or not line.operations_entry or line.operations_entry.item_id != line.item_id):
        raise ValueError('The original PO line or item changed. Reload this request.')
    return line.operations_entry


def _sources(actor, item_ids, positions=None):
    """Use the native ASN FEFO eligibility, warehouse and unit boundaries."""
    src = eligible_sources(None, sorted(item_ids)).where(item_cost_visibility_predicate(actor))
    allowed = getattr(actor, 'warehouse_ids', None)
    if allowed is not None:
        src = src.where(Location.warehouse_id.in_(allowed))
    if positions is not None:
        src = src.where(src.selected_columns.allocation_id.in_(positions))
    # Preserve approved label corrections. A different physical unit is never
    # a conversion, and must be filtered before counting or paging.
    aliases = [(item, previous, new) for item, (new, codes) in label_history(db.session, item_ids).items()
               for previous in codes]
    units = [Receipt.stock_uom.is_(None), Receipt.stock_uom == func.coalesce(Item.stock_uom, 'H87')]
    if aliases:
        units.append(tuple_(Receipt.item_id, Receipt.stock_uom, Item.stock_uom).in_(aliases))
    return src.where(or_(*units)).subquery('coordinator_sources')


def stock(row, line, actor, params):
    with _on_line(line.id):
        _respond(actor)
        _new_rights(actor)
        asn.validate_asn_line(_source_line(row, line))
        page = whole(params.get('page', 1), 'Page')
        src = _sources(actor, [line.item_id])
        offset = (page - 1) * _PAGE_SIZE
        if offset > 2**63 - 1:
            raise ValueError('Invalid page number.')
        rows = db.session.execute(select(src, func.count().over().label('total'))
            .order_by(*source_order(src.c)).limit(_PAGE_SIZE).offset(offset)).mappings().all()
        if not rows and page > 1:
            raise ValueError('Batch availability changed. Reopen the batch list.')
        total = int(rows[0]['total']) if rows else 0
        today = business_today()
        result = []
        for part in rows:
            source = serialize_source(part)
            value = {key: source[key] for key in ('allocation_id', 'inventory_id', 'location_id',
                     'batch', 'mfg_date', 'exp_date', 'warehouse_code', 'location', 'available_qty')}
            value.update({key: part.get(key) for key in ('item_code', 'item_name', 'flavour')})
            mfg, exp = part['mfg_date'], part['exp_date']
            value['shelf_life'] = (f'{100 * shelf_life_fraction(mfg, exp, today):.2f}%'
                                   if mfg and exp and mfg < exp else '—')
            result.append(value)
        return dict(ok=True, rows=result, page=page, total=total,
                    pages=max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE))


def _original(booking, line):
    if (not booking or booking.operations_entry_id != line.operations_entry_id
            or booking.item_id != line.item_id or booking.fulfillment_mode != 'NORMAL'
            or booking.replacement_item_id or booking.fulfillment_owner_booking_id):
        raise ValueError('Use an ASN for this exact PO line and original item. Replacement items are unavailable.')
    return booking


def lookup(row, line, actor, payload):
    with _on_line(line.id):
        _respond(actor)
        _source_line(row, line)
        if (set(payload) - {'request_id', 'version', 'line_id', 'action', 'asn_number'}
                or payload.get('action', 'EXISTING') != 'EXISTING'):
            raise ValueError('Supply only the existing ASN number for this line.')
        match = shared_asn.lookup(row, actor, dict(asn_number=payload.get('asn_number'), keys=[f'request:{line.id}']))
        header = match['booking']
        part = header['lines'][0]
        booking = _original(db.session.get(Booking, int(part['booking_id'])), line)
        from .coordinator_downloads import booking_proof
        return dict(ok=True, id=header['id'], asn_number=header['asn_number'], review=match['review'],
                    booking_proof=booking_proof(actor, row, line, booking),
                    booked_qty=part['booked_qty'], item=part['item'], status=header['status'],
                    delivery_date=part['delivery_date'])


@dataclass
class _Plan:
    line: DeliveryRequestLine
    quantity: int
    when: date | None
    targets: dict
    entries: dict
    native: dict


def _plan(row, line, actor, data, *, draft=False, authorized=False):
    entry = _source_line(row, line)
    if not authorized:
        _new_rights(actor)
    if set(data) - _NEW_KEYS or data.get('action', 'NEW') != 'NEW':
        raise ValueError('Choose New ASN for batch selection.')
    status = data.get('status', 'New' if draft else None)
    if status not in INITIAL_STATUSES:
        raise ValueError('Select New or Approved.')
    if status == 'Approved':
        require_action(actor, 'status')
    date_value = data.get('delivery_date')
    when = None if draft and not date_value else approval_date(status, date_value)
    quantity = whole(data.get('quantity'), 'Booked Qty')
    if quantity > response_requested_quantity(line):
        raise ValueError('Booked Qty exceeds the outstanding requested quantity.')
    splits = data.get('allocations')
    if not isinstance(splits, list) or not 1 <= len(splits) <= 500:
        raise ValueError('Select between 1 and 500 batch locations for this line.')
    fields = {'allocation_id', 'inventory_id', 'location_id', 'quantity'}
    if any(not isinstance(s, dict) or set(s) != fields for s in splits):
        raise ValueError('Select the original inventory positions again.')
    if sum(whole(x['quantity'], 'Allocate Qty') for x in splits) != quantity:
        raise ValueError('The selected batch quantities must equal Booked Qty.')
    targets, entries = normalize_draft([dict(item_id=line.item_id, required_qty=quantity)],
                                      [dict(s, item_id=line.item_id) for s in splits])
    native = dict(asn_number=None if draft else asn.normalize_number(data.get('asn_number')),
                  status=status, delivery_date=when.isoformat() if when else None, quantity=str(quantity),
                  po_number=entry.order.external_po_number, line_number=entry.line_number)
    return _Plan(line, quantity, when, targets, entries, native)


def _validate_sources(actor, plans, *, lock):
    item_ids = {plan.line.item_id for plan in plans}
    aids = sorted({aid for plan in plans for aid in plan.entries})
    if len(aids) > 10000:
        raise ValueError('Select no more than 10,000 stock positions in one response.')
    if lock:
        # Acquire every receipt root and position in canonical order, including
        # where two different POs use the very same lot. Re-read after waiting.
        receipt_ids = db.session.scalars(select(Position.receipt_id).where(Position.id.in_(aids)))
        lock_inventory_receipts(receipt_ids)
    src = _sources(actor, item_ids, aids)
    sources = {int(s['allocation_id']): s for s in db.session.execute(select(src)).mappings()}
    demand = Counter()
    for plan in plans:
        demand.update({k: s['quantity'] for k, s in plan.entries.items()})
    for plan in plans:
        with _on_line(plan.line.id):
            if not set(plan.entries).issubset(sources):
                raise ValueError('A selected batch or location is unavailable. Review the batch selection.')
            selected = [sources[k] for k in plan.entries]
            validate_fefo({plan.line.item_id: selected}, plan.targets, plan.entries, complete=True)
            for source in selected:
                amount = demand[int(source['allocation_id'])]
                if amount > source['available_qty']:
                    raise ValueError(f"Batch {source['batch']} has {source['available_qty']} available "
                                     f"at this location. These lines together request {amount}.")
                if plan.when and source['exp_date'] < plan.when:
                    raise ValueError(f"Batch {source['batch']} expires before the ASN delivery date.")
    return sources


def guarantee(row, line, actor, payload):
    """Print the exact manual proposal, even before a number is assigned."""
    from ..auto_allocation import guarantee_pdf as pdf
    from ..guarantee_letters import queries as gl
    from ..guarantee_letters.services import recipient

    with _on_line(line.id):
        _respond(actor)
        gl_access.require(actor, 'print')
        plan = _plan(row, line, actor, payload, draft=True)
        lines = gl.authorized_lines(actor, [line.operations_entry_id])
        entry = lines[line.operations_entry_id]
        asn.validate_asn_line(entry)
        if entry.item_id != line.item_id or entry.line_type != 'NORMAL' or not entry.item.is_active:
            raise ValueError('Only an original, active PO product can appear on a GL.')
        limits = preparation_quantity_snapshots_by_line_ids([entry.id], celiac_request_id=0)
        if entry.id not in limits or plan.quantity > limits[entry.id].bookable_qty:
            raise ValueError('Booked Qty exceeds the live available PO quantity.')
        name, attention, evidence = recipient(lines)
        stock = _validate_sources(actor, [plan], lock=False)
        batches = [dict(inventory_id=stock[k]['inventory_id'], batch=stock[k]['batch'],
                        exp_date=stock[k]['exp_date'], qty=split['quantity'])
                   for k, split in plan.entries.items()]
        from .coordinator_downloads import issue
        from ...core.timezone import to_business_tz
        letter, token = issue(row, plan, stock, actor)
        data = pdf.letter_data(dict(po_number=entry.order.external_po_number, line_number=entry.line_number,
                                    item_name=entry.item.item_name, area=entry.area,
                                    qty=plan.quantity, batches=batches),
                               issue_date=to_business_tz(letter.created_at).date(), provisional=True,
                               booking_reference=letter.reference)
        custom = evidence['source'] == 'approved_po_configuration'
        return pdf.render(data, current_app.config, recipient=name if custom else None,
                          attention=attention), pdf.filename(data), letter, token


def lock_numbers(actor, actions):
    """Take the native ASN lock prefix before locking POs and the request."""
    _respond(actor)
    if not isinstance(actions, list) or not 1 <= len(actions) <= 300:
        raise ValueError('Provide an outcome for each pending line.')
    numbers = set()
    headers = set()
    for part in actions:
        if not isinstance(part, dict):
            raise ValueError('Invalid line response.')
        with _on_line(part.get('line_id')):
            action = part.get('action')
            if action == 'NEW':
                _new_rights(actor)
                if not isinstance(part.get('asn_number'), str):
                    raise ValueError('Enter an ASN number.')
                number = asn.normalize_number(part['asn_number'])
                if number in numbers:
                    raise ValueError('Each new ASN must have a different number.')
                numbers.add(number)
            elif action == 'EXISTING':
                shared_asn.require_view(actor)
                headers.add(whole(part.get('id'), 'Reviewed ASN'))
    for number in sorted(numbers):
        db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('asn-number:' + number, 0))))
    if headers:
        from ..invoices.booking_locks import lock_booking_sources
        lock_booking_sources([('booking', identity) for identity in sorted(headers)], bulk=True)


def _existing(row, line, actor, raw):
    if set(raw) != _EXISTING_KEYS:
        raise ValueError('Use only the reviewed existing ASN number.')
    _source_line(row, line)
    key = f'request:{line.id}'
    data = {k: raw[k] for k in ('asn_number', 'id', 'review')}
    data.update(mode='existing', keys=[key])
    header, snapshot, _ = shared_asn.reviewed(row, actor, data,
        [dict(key=key, requested_qty=response_requested_quantity(line))])
    booking = _original(db.session.get(Booking, int(snapshot['lines'][0]['booking_id'])), line)
    if booking.booking_header_id != header.id:
        raise ValueError('The linked ASN changed. Look up the exact number again.')
    return booking


def _create(row, actor, plans):
    """Create one standard header per new line, preserving all prior header FKs."""
    try:
        result = asn.create_asns(actor, dict(request_key=str(uuid4()), rows=[p.native for p in plans]))
    except ValueError as exc:
        # The native validator numbers rows from 2. Translate its error back
        # to the permanent request line used in the coordinator's form.
        message = str(exc)
        match = re.match(r'Row (\d+): ', message)
        index = int(match[1]) - 2 if match else 0
        plan = plans[index] if 0 <= index < len(plans) else plans[0]
        raise BookingError(message[match.end():] if match else message, plan.line.id) from exc
    ids = [int(i) for i in result['ids']]
    created = db.session.execute(select(ASNBooking, Booking)
        .join(Booking, Booking.booking_header_id == ASNBooking.id)
        .where(ASNBooking.id.in_(ids)).order_by(ASNBooking.id, Booking.id)).all()
    pairs = {parent.asn_number: (parent, booking) for parent, booking in created}
    if len(created) != len(plans) or len(pairs) != len(plans) or result['created_count'] != len(plans):
        raise BookingError('Each new ASN must have one distinct PO line.', plans[0].line.id)
    for plan in plans:
        with _on_line(plan.line.id):
            parent, booking = pairs[plan.native['asn_number']]
            _original(booking, plan.line)
            if (booking.booked_qty != plan.quantity or booking.delivery_date != plan.when
                    or parent.status != plan.native['status'] or booking.source_delivery_request_line_id):
                raise ValueError('The ASN booking details changed. Review the line.')
            # The AsnResult -> AsnTask relationship records this exact line,
            # booking and cycle in the same transaction. Legacy source fields
            # imply a Warehouse offer and would suppress ASN staging and dates.
            if booking.created_by != actor.id or parent.header.source_delivery_request_id is not None:
                raise ValueError('The new booking has conflicting source information.')

    _validate_sources(actor, plans, lock=True)
    posted = {}
    for plan in plans:
        with _on_line(plan.line.id):
            parent, booking = pairs[plan.native['asn_number']]
            allocation = booking_services.allocate_booking_stock(
                booking_id=booking.id, actor_id=actor.id, allow_partial=True,
                _reservation_capability=booking_services._COORDINATOR_RESERVATION,
                lines=[dict(allocation_id=key, quantity=value['quantity'])
                       for key, value in sorted(plan.entries.items())])
            asn.audit(actor, parent, 'allocated', None, dict(booking_id=str(booking.id),
                allocation_id=str(allocation.id), quantity=plan.quantity, request_id=str(row.id),
                request_line_id=str(plan.line.id), workflow_cycle=int(row.workflow_cycle)))
            posted[plan.line.id] = booking
    return posted


def book(row, actor, actions):
    """Called only after checking version, pending line set and ownership.

    Neither a rejected line nor a direct edit needs booking or stock rights.
    An existing link consumes no new capacity. It never changes the booking.
    """
    _respond(actor)
    lines = {line.id: line for line in row.lines}
    plans, matches = [], []
    seen, numbers = set(), set()
    for raw in actions:
        rid = whole(raw.get('line_id'), 'Request line')
        with _on_line(rid):
            if rid not in lines or rid in seen:
                raise ValueError('Choose exactly one action on each requested line.')
            seen.add(rid)
            line = lines[rid]
            if raw.get('action') == 'NEW':
                if not isinstance(raw.get('asn_number'), str):
                    raise ValueError('Enter the new ASN details and select only original stock.')
                plan = _plan(row, line, actor, raw)
                number = plan.native['asn_number']
                if number in numbers:
                    raise ValueError('A new ASN number can only be used once.')
                numbers.add(number)
                plans.append(plan)
            elif raw.get('action') == 'EXISTING':
                matches.append((whole(raw.get('id'), 'Reviewed ASN'), rid, raw))
    # Lock existing ASN headers and child bookings in stable order. The signed
    # snapshot binds the actor, request, cycle, PO line, header and saved values.
    booked = {}
    for _, rid, raw in sorted(matches):
        with _on_line(rid):
            booked[rid] = _existing(row, lines[rid], actor, raw)
    if plans:
        plans.sort(key=lambda p: p.line.operations_entry_id)
        limits = preparation_quantity_snapshots_by_line_ids(
            [p.line.operations_entry_id for p in plans], celiac_request_id=0)
        for plan in plans:
            key = plan.line.operations_entry_id
            available = max(0, limits[key].bookable_qty) if key in limits else 0
            if plan.quantity > available:
                raise BookingError(f'This PO line has {available:,} available to book.', plan.line.id)
        # Check the whole split before any native booking is created. Recheck
        # under inventory locks after the Operations/ASN writes and before reservation.
        _validate_sources(actor, plans, lock=False)
        booked.update(_create(row, actor, plans))
    return booked
