"""Warehouse PO reply backed by a single normal ASN.

The locked request and submission audit belong to preparation.submit_preparation.
All writes below join its transaction. Only Operations Booking owns the PO
commitment and only its batch allocations reserve inventory.
"""
from uuid import uuid4

from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from ..asn_booking import services as asn
from ..asn_booking.access import require_action
from ..asn_booking.models import ASNBooking, INITIAL_STATUSES
from ..inventory.models import InventoryReceipt
from ..operations.models import (
    OperationsBooking as Booking, OperationsBookingHeader as Header,
    OperationsBatchAllocation as Allocation, OperationsBatchAllocationLine as Batch,
)
from ..operations_stock_holdings.queries import serialize_source, source_order
from ..warehouses.models import Warehouse
from .models import (
    DELIVERY_REQUEST_ACCEPTED, DELIVERY_REQUEST_REVISION, DELIVERY_REQUEST_UNABLE_TO_SUPPLY,
    OFFER_LINE_STOCK_PROPOSED, OFFER_LINE_UNABLE_TO_SUPPLY, OFFER_STATUS_ACCEPTED,
    OFFER_STATUS_CHANGES_REQUESTED, DeliveryRequestOffer, DeliveryRequestOfferLine,
    current_cycle_offer,
)
from .offer_services import DeliveryRequestOfferError, _release_offer_holds, _require_full_request_scope
from .revisions import record_revision
from .stock_response_contract import response_version
from .workflow_notifications import emit_event
from . import shared_asn


def _permitted(actor, action):
    try:
        require_action(actor, action)
    except PermissionError:
        return False
    return True


def options(actor):
    create = _permitted(actor, 'create')
    approve = create and _permitted(actor, 'status')
    return {'create': create, 'existing': shared_asn.can_share(actor), 'approve': approve, 'allocate': approve and _permitted(actor, 'allocate')}


def _require(actor, *actions):
    try:
        for action in actions:
            require_action(actor, action)
    except PermissionError as exc:
        raise DeliveryRequestOfferError(str(exc), status_code=403) from exc


def stock_source_page(row, actor, key, warehouse, page):
    """Read stock only when the user explicitly opens optional allocation."""
    _require(actor, 'create', 'status', 'allocate')
    line = next((item for item in row.lines if key == f'request:{item.id}'), None)
    if not row.is_po_delivery or line is None or not line.operations_entry:
        raise DeliveryRequestOfferError('Choose a line of this PO Delivery Request.')
    asn.validate_asn_line(line.operations_entry)
    allowed = getattr(actor, 'warehouse_ids', None)
    warehouses = [{'id': str(identity), 'code': code} for identity, code in db.session.execute(
        select(Warehouse.id, Warehouse.warehouse_code).where(Warehouse.is_active.is_(True),
            Warehouse.id.in_(allowed) if allowed is not None else True)
        .order_by(Warehouse.warehouse_code))]
    if not warehouse:
        return {'ok': True, 'warehouses': warehouses}
    if str(warehouse) not in {w['id'] for w in warehouses}:
        raise ValueError('Choose an active Warehouse.')
    page = asn.whole(page, 'Page')
    from .coordinator_booking import _sources
    from ..items.stock_match import expand
    active = _sources(actor, expand([line.item_id]))
    stmt = select(active, func.count().over().label("total")).where(active.c.warehouse_id == int(warehouse))
    offset = (page-1)*10
    if offset > 2**63-1:
        raise ValueError("Invalid page.")
    sources = db.session.execute(stmt.order_by(*source_order(active.c)).offset(offset).limit(10)).mappings().all()
    if not sources and page > 1:
        raise ValueError("Stock changed. Reopen the available batches.")
    total = int(sources[0]["total"]) if sources else 0
    return {'ok': True, 'rows': [serialize_source(dict(s, item_id=line.item_id, source_item_id=s["item_id"]))
                                 for s in sources], 'total': total,
            'page': page, 'pages': max(1, (total+9)//10)}


def lock_number(actor, payload):
    """Match native ASN create's lock order before taking PO or request locks."""
    data = payload.get('asn')
    if not isinstance(data, dict) or data.get('mode') not in ('new', 'existing') or payload.get('plans'):
        raise DeliveryRequestOfferError('Select New Booking or Existing Booking for this response.')
    if data['mode'] == 'existing':
        shared_asn.require_view(actor)
        return
    if set(data) - {'mode','asn_number','proforma_number','delivery_date','status','lines'}:
        raise DeliveryRequestOfferError('Select New Booking and enter the new booking details only.')
    _require(actor, 'create')
    if not isinstance(data, dict) or not isinstance(data.get('asn_number'), str):
        raise DeliveryRequestOfferError('Enter the ASN Number.')
    try:
        number = asn.normalize_number(data['asn_number'])
    except ValueError as exc:
        raise DeliveryRequestOfferError(str(exc)) from exc
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('asn-number:' + number, 0))))


def _selected(actor, payload, lines):
    data = payload['asn']
    raw = data.get('lines')
    if not isinstance(raw, list) or not 1 <= len(raw) <= len(lines) or payload.get('plans'):
        raise ValueError('Select PO lines for this ASN only.')
    status = data.get('status', INITIAL_STATUSES[0])
    if status not in INITIAL_STATUSES:
        raise ValueError('Initial ASN status must be New or Approved.')
    if status == 'Approved':
        _require(actor, 'status')
    source = {line['key']: line for line in lines}
    selected = {}
    for choice in raw:
        key = choice.get('key') if isinstance(choice, dict) else None
        if not isinstance(key, str) or key not in source or key in selected:
            raise ValueError('Select each original request line only once.')
        line = source[key]
        qty = asn.whole(choice.get('quantity'), 'Booked Quantity')
        if qty > int(line['requested_qty']) or qty > int(line['remaining_eligible_qty']):
            raise ValueError(f"PO {line['po_number']} line {line['line_number']} exceeds the outstanding request or available PO balance.")
        allocation = choice.get('allocation')
        if allocation is not None:
            _require(actor, 'allocate')
            if status != 'Approved' or not isinstance(allocation, dict) or not allocation.get('lines'):
                raise ValueError('Select stock on an Approved ASN or skip allocation.')
        selected[key] = (qty, allocation)
    return selected, [
        {'asn_number': data['asn_number'], 'proforma_number': data.get('proforma_number'),
         'status': status, 'delivery_date': data.get('delivery_date'),
         'po_number': line['po_number'], 'line_number': line['line_number'],
         'quantity': str(selected[line['key']][0])}
        for line in lines if line['key'] in selected]


def _prepare_revision(row, payload, actor):
    offer = current_cycle_offer(row)
    if response_version(payload) != (offer.version if offer else 0):
        raise DeliveryRequestOfferError('The Warehouse response changed. Refresh the request.', status_code=409)
    if row.status == DELIVERY_REQUEST_REVISION:
        if not offer or offer.status != OFFER_STATUS_CHANGES_REQUESTED:
            raise ValueError('This response is no longer awaiting revision.')
        if offer.inventory_removal_run_id is not None:
            _release_offer_holds(offer, terminal_status=OFFER_STATUS_CHANGES_REQUESTED,
                request_status=DELIVERY_REQUEST_REVISION, actor_id=actor.id,
                reason='Revalidating the previous response before ASN booking.')
            offer.inventory_removal_run_id = None
            db.session.flush()
    return offer


def _reply(row, actor, offer, selected, lines, booking, *, shared=None):
    now = utcnow()
    if offer:
        offer.version += 1
    else:
        offer = DeliveryRequestOffer(offer_ref=next_reference('DRO'), version=1, created_at=now,
            delivery_request_id=row.id, workflow_cycle=row.workflow_cycle, created_by_user_id=actor.id)
        db.session.add(offer)
    offer.status = OFFER_STATUS_ACCEPTED
    offer.expires_at = offer.rejection_reason = offer.responded_by_user_id = None
    offer.response_at = offer.responded_at = offer.updated_at = now
    offer.shared_asn = shared
    offer.warehouse_reply_remarks = (f'Existing ASN shared · {booking.asn_number}' if shared
                                     else f'ASN {booking.asn_number}')
    # The requested timing is historical. Current delivery dates come from the
    # ASN lines, including an optional, as yet unscheduled New booking.
    for part in ('mode', 'from', 'to'):
        setattr(offer, 'requested_delivery_' + part, getattr(row, 'requested_delivery_' + part))
        setattr(offer, 'confirmed_delivery_' + part, None)
    offer.delivery_confirmation_choice = offer.delivery_change_reason = None
    offer.delivery_confirmed_by_user_id = offer.delivery_confirmed_at = None
    row.status = DELIVERY_REQUEST_ACCEPTED
    row.updated_at = now
    previous = {line.delivery_request_line_id: line for line in offer.lines}
    remaining = {int(line['request_line_id']) for line in lines}
    with db.session.no_autoflush:
        for line in row.lines:
            line.updated_at = now
            if line.id not in remaining:
                line.status = 'COMPLETED'
                continue
            qty = selected.get(f'request:{line.id}', (0, None))[0]
            line.status = DELIVERY_REQUEST_ACCEPTED if qty else DELIVERY_REQUEST_UNABLE_TO_SUPPLY
            child = previous.get(line.id)
            if child is None:
                child = DeliveryRequestOfferLine(delivery_request_line_id=line.id, created_at=now)
                offer.lines.append(child)
            else:
                child.fulfillment_owner_line = child.replacement_group = None
                child.allocation_lines.clear()
            child.preparation_method = 'ORIGINAL' if qty else None
            child.disposition = OFFER_LINE_STOCK_PROPOSED if qty else OFFER_LINE_UNABLE_TO_SUPPLY
            child.unable_remark = None if qty else 'Not selected for this Warehouse response.'
            child.actual_item = line.item if qty else None
            child.original_qty_consumed = child.proposed_qty = child.actual_fulfillment_qty = qty
    db.session.flush()
    db.session.expire(row, ['offer', 'booking_header'])
    if shared:
        revision = record_revision(offer, 'ASN_SHARED', actor.id, offer.warehouse_reply_remarks)
        shared_asn.remember(revision, shared)
        message = f"Existing ASN shared · {booking.asn_number} ({shared['status']}) for {row.request_ref}."
    else:
        record_revision(offer, 'ASN_BOOKED', actor.id, f'ASN {booking.asn_number} booked from PO Delivery Request.',
                        asn_header_id=booking.id)
        message = f'Warehouse booked ASN {booking.asn_number} ({booking.status}) for {row.request_ref}.'
    emit_event(event_code='DELIVERY_REQUEST_RESPONSE', user_ids=(row.requested_by_user_id,),
        permission_key='operations_delivery_request', source_type='DELIVERY_REQUEST', source_id=row.id,
        message=message,
        target_action='DELIVERY_REQUESTER_REVIEW', event_key=f'delivery-request-asn:{offer.id}:{offer.version}',
        reference=row.request_ref)
    return offer


def save(row, actor, payload, lines):
    if not row.is_po_delivery:
        raise DeliveryRequestOfferError('ASN is available only for PO Delivery Requests.', status_code=403)
    _require_full_request_scope(db.session.get(User, row.requested_by_user_id), row)
    data = payload['asn']
    if data['mode'] == 'existing':
        prior = current_cycle_offer(row)
        if prior and prior.inventory_removal_run_id is not None:
            raise ValueError('Resolve the existing stock holds before sharing this ASN.')
    else:
        if db.session.scalar(select(ASNBooking.id).where(
                ASNBooking.asn_number == asn.normalize_number(data['asn_number']))):
            raise ValueError('This ASN Number already exists. Choose Existing Booking to share it.')
        selected, rows = _selected(actor, payload, lines)
    existing = _prepare_revision(row, payload, actor)
    from .schedule_lifecycle import current_bookings
    previous = row.booking_header
    if current_bookings(row) or (previous and (row.workflow_cycle <= 1 or
            any(b.status == 'AWAITING_DELIVERY' for b in previous.lines))):
        raise ValueError('This request already has a booking. Reload the saved request.')

    if data['mode'] == 'existing':
        parent, snapshot, selected = shared_asn.reviewed(row, actor, data, lines)
        offer = _reply(row, actor, existing, selected, lines, parent, shared=snapshot)
        add_audit_event(module='delivery_requests', action='warehouse_asn_shared', actor_id=actor.id,
            summary=f'{row.request_ref} · Existing ASN shared · {parent.asn_number}', entity_type='delivery_request',
            entity_id=row.id, reference=row.request_ref, metadata={'offer_id':str(offer.id),
                'workflow_cycle':row.workflow_cycle, 'shared_asn':snapshot})
        return offer

    # Only the outer, locked submission may replay. Internal native action
    # tokens are private to this transaction and cannot attach another ASN.
    result = asn.create_asns(actor, {'request_key': str(uuid4()), 'rows': rows})
    if result['created_count'] != 1 or len(result['ids']) != 1:
        raise ValueError('Exactly one new ASN is required.')
    identity = int(result['ids'][0])
    header = db.session.get(Header, identity)
    parent = db.session.get(ASNBooking, identity)
    by_entry = {line.operations_entry_id: line for line in row.lines if f'request:{line.id}' in selected}
    bookings = sorted(header.lines, key=lambda line: line.operations_entry_id)
    if len(bookings) != len(selected) or set(by_entry) != {b.operations_entry_id for b in bookings}:
        raise ValueError('The original PO lines changed. Reload the request.')
    if previous:
        # Reopened cycles have a single current header pointer. Prior booking
        # lines retain their immutable request identity and source cycle.
        previous.source_delivery_request_id = None
        db.session.flush()
    header.source_delivery_request_id = row.id
    for b in bookings:
        line = by_entry[b.operations_entry_id]
        qty, _ = selected[f'request:{line.id}']
        if b.item_id != line.item_id or b.booked_qty != qty:
            raise ValueError('The original item or quantity changed. Reload the request.')
        b.source_delivery_request_line_id = line.id
        b.source_workflow_cycle = row.workflow_cycle
    db.session.flush()
    for b in bookings:
        _, allocation = selected[f'request:{b.source_delivery_request_line_id}']
        if allocation is not None:
            asn.allocate(actor, identity, {'request_key': str(uuid4()), 'booking_id': str(b.id),
                'warehouse_id': allocation.get('warehouse_id'), 'lines': allocation['lines']})
    offer = _reply(row, actor, existing, selected, lines, parent)
    add_audit_event(module='delivery_requests', action='warehouse_asn_booked', actor_id=actor.id,
        summary=f'{row.request_ref} linked to ASN {parent.asn_number}.', entity_type='delivery_request',
        entity_id=row.id, reference=row.request_ref, metadata={'offer_id': str(offer.id),
        'booking_header_id': str(identity), 'workflow_cycle': row.workflow_cycle,
        'previous_header_id': str(previous.id) if previous else None,
        'booking_line_ids': [str(b.id) for b in bookings]})
    return offer


def details(row, visible_lines):
    """Only authorized request lines, never other lines later added to this ASN."""
    if not row.is_po_delivery or not row.offer or row.offer.status != OFFER_STATUS_ACCEPTED:
        return None
    visible = {line.id: line for line in visible_lines}
    if row.offer.shared_asn:
        return shared_asn.present(row.offer.shared_asn, visible)
    matches = db.session.execute(select(ASNBooking, Booking)
        .join(Booking, Booking.booking_header_id == ASNBooking.id)
        .where(Booking.source_delivery_request_line_id.in_(visible),
               Booking.source_workflow_cycle == row.workflow_cycle).order_by(Booking.id)).all()
    if not matches:
        return None
    parent = matches[0][0]
    lines = {b.id: {'line': visible[b.source_delivery_request_line_id], 'booking': b, 'stock': []}
             for _, b in matches}
    for item in db.session.execute(select(Allocation.operations_booking_id, Allocation.status,
            InventoryReceipt.batch, InventoryReceipt.exp_date, Batch.allocated_qty, Batch.issued_qty)
            .join(Batch, Batch.allocation_id == Allocation.id)
            .join(InventoryReceipt, InventoryReceipt.id == Batch.inventory_receipt_id)
            .where(Allocation.operations_booking_id.in_(lines), Allocation.status.in_(('ACTIVE','CONSUMED')))
            .order_by(Allocation.id, Batch.id)):
        lines[item.operations_booking_id]['stock'].append(item)
    from ..asn_booking.status import statuses_by_ids
    included = {b.source_delivery_request_line_id for _, b in matches}
    return {'asn': parent, 'status': statuses_by_ids([parent.id]).get(parent.id, parent.status),
            'lines': list(lines.values()), 'skipped': [item for rid, item in visible.items() if rid not in included]}
