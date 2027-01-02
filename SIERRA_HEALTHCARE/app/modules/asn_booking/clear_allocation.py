"""Whole-ASN release of outstanding physical reservations in Healthcare."""
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import groupby
import json
from uuid import uuid4

from flask import current_app
from itsdangerous import BadData, URLSafeTimedSerializer
from ..transfer_out.stock_labels import FLAVOUR_ON, STOCK_NAME, STOCK_CODE, ItemFlavour
from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.orm import lazyload, aliased

from apex_runtime.stock_units import label
from apex_runtime.sql_cte import materialized_cte
from ...extensions import db
from ...core.delivery_cost_access import item_cost_visibility_predicate
from ...core.timezone import business_today
from ...core.workflow_actions import begin_action
from ..inventory.models import (InventoryReceipt as Receipt, InventoryReceiptLocation as Position,
    InventoryStockRemoval, SFDA_CLEARED, STOCK_ISSUE_ACTIVE)
from ..items.models import Item
from ..locations.models import Location
from ..locations.selection import approved_aisle_clause
from ..warehouses.models import Warehouse
from ..operations.models import (OperationsBooking as Booking, OperationsBookingHeader as Header,
    OperationsOrder as Order, OperationsOrderLine as Line, OperationsBatchAllocation as Allocation,
    OperationsBatchAllocationLine as Source)
from ..operations import booking_services
from . import services
from .access import line_visibility_predicate, require_clear_allocation
from .models import ASNBooking as ASN, INITIAL_STATUSES
from .status import status_rows

PAGE_SIZE = 20
REVIEW_SECONDS = 30 * 60


def _like(value):
    return '%' + value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def _filters(args):
    values = [str(args.get(k) or '').strip() for k in ('item', 'batch')]
    if any(len(v) > 500 or '\x00' in v for v in values):
        raise ValueError('Shorten the item or batch search.')
    return values


def _scope(user, ids=None):
    # Reject the entire header if any of its lines is outside the editor's
    # scope. Filtering visible lines before this aggregate could hide siblings.
    scope = line_visibility_predicate(user)
    line_ok = and_(scope if scope is not None else true(), Line.is_active.is_(True),
        Line.is_cancelled.is_(False), Order.is_closed.is_(False), Order.po_status == 'Active',
        Line.item_id == Booking.item_id, Booking.status.in_(('AWAITING_DELIVERY', 'DELIVERED')))
    stmt = (select(Booking.booking_header_id.label('id')).select_from(Booking)
        .join(ASN, ASN.id == Booking.booking_header_id)
        .join(Line, Line.id == Booking.operations_entry_id)
        .join(Order, Order.id == Line.operations_order_id)
        .where(ASN.status.in_(INITIAL_STATUSES))
        .group_by(Booking.booking_header_id)
        .having(func.bool_and(func.coalesce(line_ok, False))))
    if ids is not None:
        stmt = stmt.where(ASN.id.in_(ids))
    return stmt


def _eligible(user, item='', batch='', ids=None):
    """Filter groups using active positions only. Never filter away a sibling
    position before validating permissions, source ownership and releaseability.
    """
    headers = _scope(user, ids).subquery()
    physical = and_(Location.location_kind == 'PHYSICAL', Location.is_system.is_(False),
        or_(Warehouse.is_rack_based.is_(False),
            and_(Location.rack != '', Location.level != '')))
    allowed = getattr(user, 'warehouse_ids', None)
    valid = and_(Booking.status == 'AWAITING_DELIVERY',
        Booking.fulfillment_owner_booking_id.is_(None),
        Booking.delivered_coverage_qty < Booking.booked_qty,
        Booking.operations_entry_id == Allocation.operations_entry_id,
        Allocation.consumed_transfer_out_id.is_(None),
        Allocation.released_at.is_(None), or_(Booking.fulfillment_mode == 'NORMAL', Allocation.item_id == Receipt.item_id),
        or_(Booking.fulfillment_mode == 'REPLACEMENT', Booking.item_id == Allocation.item_id),
        Position.receipt_id == Source.inventory_receipt_id,
        Position.location_id == Source.location_id,
        Location.is_active.is_(True), Warehouse.is_active.is_(True),
        or_(physical, approved_aisle_clause()),
        Warehouse.id.in_(tuple(allowed)) if allowed is not None else true(),
        Item.is_active.is_(True), item_cost_visibility_predicate(user),
        Receipt.inventory_reset_run_id.is_(None), InventoryStockRemoval.id.is_(None),
        Receipt.exp_date >= business_today(), Receipt.sfda_status == SFDA_CLEARED,
        Receipt.stock_issue_status != STOCK_ISSUE_ACTIVE)
    positive = Source.allocated_qty > Source.issued_qty
    match = and_(positive,
        or_(ItemFlavour.code.ilike(_like(item), escape='\\'),
            ItemFlavour.name.ilike(_like(item), escape='\\'),
            Item.item_name.ilike(_like(item), escape='\\'),
            Item.item_code.ilike(_like(item), escape='\\')) if item else true(),
        Receipt.batch.ilike(_like(batch), escape='\\') if batch else true())
    # Work from the indexed active groups. A position reserved in full can
    # have zero FREE stock and must still appear here.
    candidates = materialized_cte((select(Booking.booking_header_id.label('id'))
        .select_from(Allocation)
        .join(Booking, Booking.id == Allocation.operations_booking_id)
        .join(headers, headers.c.id == Booking.booking_header_id)
        .outerjoin(Source, Source.allocation_id == Allocation.id)
        .outerjoin(Position, Position.id == Source.inventory_allocation_id)
        .outerjoin(Receipt, Receipt.id == Source.inventory_receipt_id)
        .outerjoin(ItemFlavour, FLAVOUR_ON)
        .outerjoin(Item, Item.id == Receipt.item_id)
        .outerjoin(Location, Location.id == Source.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .outerjoin(InventoryStockRemoval, InventoryStockRemoval.inventory_receipt_id == Receipt.id)
        .where(Allocation.status == 'ACTIVE')
        .group_by(Booking.booking_header_id)
        .having(func.bool_or(match),
            func.bool_and(func.coalesce(or_(~positive, valid), False)))).cte())
    blocked = status_rows(select(candidates.c.id), release_blocks=True)
    return select(candidates.c.id).where(~candidates.c.id.in_(blocked))


def _facts(headers, batch):
    # One ordered stream. Include unallocated booking lines in the snapshot and
    # commitment but never add their quantities again for each lot or bin.
    Original = aliased(Item)
    match = Receipt.batch.ilike(_like(batch), escape='\\') if batch else False
    return (select(ASN.id.label('aid'), ASN.asn_number.label('ref'), ASN.status.label('state'),
        ASN.proforma_number, ASN.batch_instructions,
        Booking.id.label('bid'), Booking.booking_ref, Booking.status.label('booking_state'),
        Booking.operations_entry_id.label('line_id'), Booking.item_id.label('original_id'),
        Booking.booked_qty, Booking.delivery_date, Booking.updated_at, Booking.transfer_out_id,
        Booking.actual_fulfillment_qty, Booking.delivered_coverage_qty,
        Booking.fulfillment_owner_booking_id, Booking.fulfillment_mode, Booking.replacement_item_id,
        Original.stock_uom.label('book_unit'), Original.item_name.label('original_name'),
        Allocation.id.label('gid'), Allocation.allocation_ref, Receipt.item_id,
        Allocation.allocated_qty.label('group_qty'), Source.id.label('sid'),
        Source.allocated_qty, Source.issued_qty, Source.inventory_allocation_id.label('pid'),
        Source.inventory_receipt_id.label('rid'), Source.location_id, Location.warehouse_id,
        Receipt.inventory_ref, Receipt.batch, Receipt.mfg_date, Receipt.exp_date,
        Receipt.stock_uom.label('receipt_unit'), Item.stock_uom, STOCK_NAME, STOCK_CODE,
        func.coalesce(match, False).label('matched'))
        .select_from(ASN).join(headers, headers.c.id == ASN.id)
        .join(Booking, Booking.booking_header_id == ASN.id)
        .join(Original, Original.id == Booking.item_id)
        .outerjoin(Allocation, and_(Allocation.operations_booking_id == Booking.id, Allocation.status == 'ACTIVE'))
        .outerjoin(Source, Source.allocation_id == Allocation.id)
        .outerjoin(Receipt, Receipt.id == Source.inventory_receipt_id)
        .outerjoin(ItemFlavour, FLAVOUR_ON)
        .outerjoin(Location, Location.id == Source.location_id)
        .outerjoin(Item, Item.id == Receipt.item_id)
        .order_by(ASN.id.desc(), Booking.id, Allocation.id, Source.id))


def _digest(value):
    return sha256(json.dumps(value, default=str, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':')).encode()).hexdigest()


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='healthcare.asn.clear-allocation.0388')


def _read(token, purpose, user):
    if not isinstance(token, str):
        raise ValueError('Select the ASNs again and review their allocations.')
    try:
        value = _signer().loads(token, max_age=REVIEW_SECONDS)
    except BadData as error:
        raise ValueError('This selection is invalid or expired. Refresh and review the ASNs again.') from error
    if value[0:2] != [purpose, user.id]:
        raise PermissionError('This review belongs to a different action or user.')
    return value[2:]


def _amounts(amounts):
    return [{'unit': label(code) or code, 'qty': str(qty)} for code, qty in sorted(amounts.items())]


def _describe(rows, *, detail=False):
    first = rows[0]
    booked, allocated = Counter(), Counter()
    bookings, lots, items = set(), {}, {}
    for pos in rows:
        if pos.bid not in bookings:
            bookings.add(pos.bid)
            booked[pos.book_unit or 'H87'] += int(pos.booked_qty)
        remaining = int(pos.allocated_qty or 0) - int(pos.issued_qty or 0)
        if remaining <= 0:
            continue
        code = pos.receipt_unit or pos.stock_uom or 'H87'
        allocated[code] += remaining
        if detail:
            items[pos.item_id, pos.item_code] = {'name': pos.item_name, 'code': pos.item_code}
            lot = lots.setdefault(pos.rid, dict(receipt=str(pos.rid), reference=pos.inventory_ref,
                batch=pos.batch, item=pos.item_code, mfg=pos.mfg_date.strftime('%d-%m-%Y') if pos.mfg_date else '',
                exp=pos.exp_date.strftime('%d-%m-%Y') if pos.exp_date else '',
                unit=label(code), qty='0', matched=pos.matched))
            lot['qty'] = str(int(lot['qty']) + remaining)
    # Search highlighting is presentation only. Source IDs and all amounts are
    # bound independently of the page, search terms and UI number precision.
    revision = _digest([list(pos)[:-1] for pos in rows])
    result = dict(id=str(first.aid), ref=first.ref, totals=_amounts(allocated))
    if detail:
        result.update(state=first.state, booked=_amounts(booked), items=list(items.values()), lots=list(lots.values()))
    return result, revision


def _groups(headers, batch=''):
    rows = db.session.execute(_facts(headers, batch).execution_options(yield_per=500))
    try:
        for aid, group in groupby(rows, key=lambda row: row.aid):
            yield aid, list(group)
    finally:
        rows.close()


def browse(user, args, *, everything=False):
    require_clear_allocation(user)
    item, batch = _filters(args)
    eligible = materialized_cte(_eligible(user, item, batch).cte())
    query = select(eligible.c.id).order_by(eligible.c.id.desc())
    if everything:
        page, pages, total = 1, 1, None
    else:
        total = db.session.scalar(select(func.count()).select_from(eligible))
        pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        try:
            page = min(pages, max(1, int(args.get('page') or 1)))
        except (ValueError, TypeError):
            page = 1
        query = query.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)
    results = []
    signer = _signer()
    for aid, rows in _groups(query.subquery(), batch):
        result, revision = _describe(rows, detail=not everything)
        result['token'] = signer.dumps(['select', user.id, aid, result['ref'], revision])
        results.append(result)
    return dict(rows=results, total=len(results) if everything else total, page=page, pages=pages)


def _selection(user, tokens):
    if not isinstance(tokens, list) or not tokens:
        raise ValueError('Select at least one ASN.')
    selected = {}
    for token in tokens:
        aid, ref, revision = _read(token, 'select', user)
        if aid in selected:
            raise ValueError('Each ASN can be selected only once.')
        selected[aid] = (ref, revision)
    return selected


def _stale(selected, changed):
    refs = [selected[key][0] for key in sorted(changed)]
    raise ValueError('Refresh and review the selection. These ASNs changed or are no longer eligible: '
                     + ', '.join(refs) + '. No allocations were cleared.')


def _checked(user, selected):
    rows = dict(_groups(_eligible(user, ids=sorted(selected)).subquery()))
    changed = selected.keys() - rows.keys()
    summary = []
    for aid, sources in rows.items():
        result, revision = _describe(sources)
        if selected[aid] != (result['ref'], revision) or not result['totals']:
            changed.add(aid)
        summary.append(result)
    if changed:
        _stale(selected, changed)
    return rows, summary


def _totals(summary):
    result = Counter()
    for entry in summary:
        for amount in entry['totals']:
            result[amount['unit']] += int(amount['qty'])
    return [dict(unit=unit, qty=str(qty)) for unit, qty in sorted(result.items())]


def review(user, data):
    require_clear_allocation(user)
    selected = _selection(user, data.get('tokens'))
    _, summary = _checked(user, selected)
    key = str(uuid4())
    # Bind the precise selection, not just the search or a client-supplied sum.
    approval = _signer().dumps(['confirm', user.id, key, sorted(
        (aid, ref, version) for aid, (ref, version) in selected.items())])
    return dict(request_key=key, confirmation=approval, entries=summary, totals=_totals(summary))


def _live_access(user):
    from apex_runtime.user_access import invalidate_user
    from ...core.models import User
    from ...core.access_models import UserSubmoduleGrant as Grant
    actor = db.session.scalar(select(User).where(User.id == user.id)
        .options(lazyload('*')).with_for_update(read=True, of=User).execution_options(populate_existing=True))
    if actor is None:
        raise PermissionError('This Healthcare account is no longer active.')
    list(db.session.scalars(select(Grant.id).where(Grant.user_id == actor.id)
        .order_by(Grant.id).with_for_update(read=True)))
    invalidate_user(actor.id)
    # Re-evaluate the role on the locked, refreshed identity, including replays.
    require_clear_allocation(actor)


def _locked_objects(model, criterion):
    stmt = (select(model).where(criterion).options(lazyload('*')).order_by(model.id)
            .with_for_update(of=model).execution_options(populate_existing=True))
    return {row.id:row for row in db.session.scalars(stmt)}


def _lock(ids):
    from ..customer_delivery.services import _lock_po_lines
    from ..inventory.internal_movements import lock_inventory_receipts
    from ..invoices.booking_locks import lock_booking_sources
    # Same source keys and order as ASN Update and Customer Delivery. Acquire
    # each class of locks in one ordered pass for the entire selection.
    lock_booking_sources((('booking', aid) for aid in ids), bulk=True)
    _lock_po_lines(db.session.scalars(select(Booking.operations_entry_id)
        .where(Booking.booking_header_id.in_(ids))))
    list(db.session.scalars(select(Header.id).where(Header.id.in_(ids))
                            .order_by(Header.id).with_for_update()))
    headers = _locked_objects(ASN, ASN.id.in_(ids))
    bookings = _locked_objects(Booking, Booking.booking_header_id.in_(ids))
    groups = _locked_objects(Allocation, and_(Allocation.operations_booking_id.in_(bookings.keys()),
                                               Allocation.status == 'ACTIVE'))
    sources = _locked_objects(Source, Source.allocation_id.in_(groups.keys()))
    receipts, positions = lock_inventory_receipts({s.inventory_receipt_id for s in sources.values()})
    for model, keys in (
            (Item, {r.item_id for r in receipts.values()} | {b.item_id for b in bookings.values()}),
            (Location, {s.location_id for s in sources.values()}),
            (Warehouse, {p.location.warehouse_id for p in positions.values() if p.location.warehouse_id})):
        list(db.session.scalars(select(model.id).where(model.id.in_(sorted(keys)))
            .order_by(model.id).with_for_update(read=True, of=model)))
    return headers, bookings, groups, sources


def _verify_positions(selected, rows, holdings, parts):
    from ..inventory.balances import live_position_balances
    reserved = Counter()
    affected = defaultdict(set)
    gross = Counter()
    changed = set()
    for aid, facts in rows.items():
        for pos in facts:
            if not pos.gid:
                continue
            group = holdings.get(pos.gid)
            part = parts.get(pos.sid)
            if (group is None or part is None or part.allocation_id != group.id
                    or group.operations_booking_id != pos.bid or pos.pid != part.inventory_allocation_id
                    or pos.rid != part.inventory_receipt_id or pos.location_id != part.location_id):
                changed.add(aid)
                continue
            gross[pos.gid] += int(pos.allocated_qty)
            quantity = int(pos.allocated_qty) - int(pos.issued_qty)
            if quantity:
                reserved[pos.pid] += quantity
                affected[pos.pid].add(aid)
        if any(pos.gid and gross[pos.gid] != pos.group_qty for pos in facts):
            changed.add(aid)
    if changed:
        _stale(selected, changed)
    # Existence of the reservation, not unreserved free stock, is the test.
    # Independently validate the physical and protected totals under source locks.
    balances = live_position_balances('asn_clear_stock', allocation_ids=sorted(reserved))
    for balance in db.session.execute(select(balances)):
        pid = balance.allocation_id
        needed = reserved.pop(pid, 0)
        if (needed > balance.booking_allocated_qty or
                balance.raw_remaining_qty < balance.allocated_qty + balance.warehouse_held_qty + balance.unavailable_shelf_qty):
            changed.update(affected[pid])
    for pid in reserved:
        changed.update(affected[pid])
    if changed:
        _stale(selected, changed)


def confirm(user, data):
    require_clear_allocation(user)
    if data.get('confirmed') is not True:
        raise ValueError('Confirm Clear Allocation to release stock.')
    key, entries = _read(data.get('confirmation'), 'confirm', user)
    if key != data.get('request_key'):
        raise ValueError('This confirmation does not belong to the selection.')
    selected = {aid: (ref, revision) for aid, ref, revision in entries}
    ids = sorted(selected)
    action, replay = begin_action(user, 'asn_clear_allocation', data)
    if replay:
        _live_access(user)
        if set(db.session.scalars(_scope(user, ids))) != set(ids):
            raise PermissionError('The original selection is no longer available to this user.')
        return action.result
    try:
        headers, bookings, groups, sources = _lock(ids)
    except ValueError:
        # A reset can retire the receipt while we wait for its row lock.
        # Identify affected ASNs from the live query without releasing any.
        _live_access(user)
        _checked(user, selected)
        raise
    _live_access(user)
    rows, summary = _checked(user, selected)
    _verify_positions(selected, rows, groups, sources)
    # Validate the whole set before changing even one allocation. The caller
    # commits the ledger, action receipt and audit records as one unit.
    for aid in ids:
        header = headers[aid]
        events = []
        by_booking = defaultdict(dict)
        for pos in rows[aid]:
            qty = int(pos.allocated_qty or 0) - int(pos.issued_qty or 0)
            if qty <= 0:
                continue
            by_booking[pos.bid][pos.gid] = groups[pos.gid]
            events.append(dict(booking_id=str(pos.bid), booking_ref=pos.booking_ref,
                po_line_id=str(pos.line_id), allocation_id=str(pos.gid), allocation_ref=pos.allocation_ref,
                source_id=str(pos.sid), item_id=str(pos.item_id), inventory_id=str(pos.rid),
                inventory_ref=pos.inventory_ref, inventory_allocation_id=str(pos.pid),
                location_id=str(pos.location_id), warehouse_id=str(pos.warehouse_id),
                batch=pos.batch, mfg=str(pos.mfg_date or ''), exp=str(pos.exp_date or ''),
                quantity=qty, issued_quantity=int(pos.issued_qty), uom=pos.receipt_unit or pos.stock_uom or 'H87'))
        before = dict(status=header.status, batch_instructions=header.batch_instructions, sources=events)
        for bid, locked in sorted(by_booking.items()):
            booking_services.release_active_booking_allocation(booking=bookings[bid],
                actor_id=user.id, reason='Clear Allocation for ASN ' + header.asn_number,
                _locked_groups=locked.values())
        header.batch_instructions = None
        services.audit(user, header, 'allocation_cleared', before,
            dict(status=header.status, released=events, request_key=key, batch_instructions=None))
    action.result = dict(ids=[str(aid) for aid in ids], totals=_totals(summary), count=len(ids))
    db.session.flush()
    return action.result
