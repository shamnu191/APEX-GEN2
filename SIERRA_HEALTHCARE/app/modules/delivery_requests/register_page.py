"""Live, scoped pagination for the three Healthcare Delivery Request registers.

Build a narrow candidate relation before examining physical history. Each booking
contributes once, even for shared physical owners, split transfers and returns.
The detail, report and posting queries remain independent.
"""
from flask import request
from sqlalchemy import BigInteger, and_, case, func, literal, or_, select, union_all
from sqlalchemy.orm import aliased, joinedload, with_expression

from ...core.list_pagination import pagination
from ...core.pagination import Page
from ...extensions import db
from ..operations.models import (
    OperationsBatchAllocation as Allocation, OperationsBatchAllocationLine as Issued,
    OperationsBooking as Booking, OperationsBookingHeader as Header,
)
from ..transfer_out.models import (
    TransferOut as Transfer, TransferOutLine as Movement,
    TransferOutReplacementOriginalLine as Pair,
    TransferOutReturn as Return, TransferOutReturnLine as Returned,
)
from .lifecycle import (
    aggregate_booking_result, apply_request_status_filter, apply_warehouse_status_filter,
    booking_result, private_current_transfer_predicate, private_result,
)
from .models import (
    DeliveryRequest as D, DeliveryRequestLine as Line, DeliveryRequestOffer as Offer,
    DeliveryRequestOfferLine as OfferLine, DeliveryRequestOfferAllocationLine as Proposed,
)
from .approval_models import DeliveryRequestApproval as Approval
from .stages import GROUPS, selected_stage

_HISTORY = ('ACCEPTED', 'COMPLETED', 'ASN_RESPONDED', 'ASN_DIRECT_SENT')


def _once(query, name):
    return query.cte('drq_' + name).prefix_with('MATERIALIZED')


def _bookings(candidates):
    """Keep current header and legacy line ownership mutually exclusive."""
    c = candidates.c
    fields = (c.id.label('request_id'), Booking.id, Booking.status,
              Booking.delivered_coverage_qty, Booking.fulfillment_owner_booking_id,
              Booking.actual_fulfillment_qty, Booking.transfer_out_id)
    current = and_(c.request_type != 'PRIVATE', c.status.in_(('ACCEPTED','COMPLETED')),
                   Booking.source_workflow_cycle == c.workflow_cycle)
    header = (select(*fields).select_from(candidates)
              .join(Header, Header.source_delivery_request_id == c.id)
              .join(Booking, Booking.booking_header_id == Header.id).where(current))
    legacy = (select(*fields).select_from(candidates)
              .join(Line, Line.delivery_request_id == c.id)
              .join(Booking, Booking.source_delivery_request_line_id == Line.id)
              .outerjoin(Header, Header.id == Booking.booking_header_id)
              .where(current, Header.source_delivery_request_id.is_(None)))
    from .coordinator_models import AsnResult as R, AsnTask as T
    responses = (select(*fields).select_from(candidates)
                 .join(T, and_(T.request_id == c.id, T.cycle == c.workflow_cycle))
                 .join(R, R.task_id == T.id).join(Booking, Booking.id == R.booking_id)
                 .where(c.status == 'ASN_RESPONDED'))
    from .lifecycle import direct_response_rows
    linked = union_all(header, legacy, responses, direct_response_rows(candidates)).subquery()
    b = linked.c
    owner = aliased(Booking)
    return _once(select(b.request_id, b.id, b.status, b.delivered_coverage_qty,
                        func.coalesce(b.fulfillment_owner_booking_id, b.id).label('owner_id'),
                        func.coalesce(owner.actual_fulfillment_qty, b.actual_fulfillment_qty).label('expected'),
                        func.coalesce(b.transfer_out_id, owner.transfer_out_id).label('transfer_id'))
                 .select_from(linked).outerjoin(owner, owner.id == b.fulfillment_owner_booking_id),
                 'bookings')


def _physical(bookings):
    """Indexed, disjoint equivalents of StockBookingLifecycle.booking_line_predicate.

    A transfer fallback is valid only on lines with neither direct nor paired
    ownership. Aggregate returns per movement before summing issued quantities.
    """
    b = bookings.c
    fields = (b.id.label('booking_id'), Movement.id.label('line_id'), Movement.quantity)
    delivered = b.status == 'DELIVERED'
    direct = (select(*fields).select_from(bookings)
              .join(Movement, Movement.operations_booking_id == b.owner_id)
              .join(Transfer, Transfer.id == Movement.transfer_out_id)
              .where(delivered, Transfer.status == 'Confirmed'))
    paired = (select(*fields).select_from(bookings)
              .join(Pair, Pair.operations_booking_id == b.owner_id)
              .join(Movement, Movement.replacement_pair_id == Pair.id)
              .join(Transfer, Transfer.id == Movement.transfer_out_id)
              .where(delivered, Movement.operations_booking_id.is_(None), Transfer.status == 'Confirmed'))
    legacy = (select(*fields).select_from(bookings).join(Transfer, Transfer.id == b.transfer_id)
              .join(Movement, Movement.transfer_out_id == Transfer.id)
              .outerjoin(Pair, Pair.id == Movement.replacement_pair_id)
              .where(delivered, Transfer.status == 'Confirmed', Movement.operations_booking_id.is_(None),
                     Pair.operations_booking_id.is_(None)))
    # The same existing booking can be displayed on its own request and a
    # coordinator response. Count a physical movement once per booking.
    moved = _once(direct.union(paired, legacy), 'physical_lines')
    m = moved.c
    # Several collective bookings can point to one line. A semi-join keeps
    # that line's return total independent of the number of such bookings.
    returned = (select(Returned.transfer_out_line_id, func.sum(Returned.return_qty).label('qty'))
                .join(Return, Return.id == Returned.return_id)
                .where(Return.status == 'Confirmed', Returned.transfer_out_line_id.in_(select(m.line_id)))
                .group_by(Returned.transfer_out_line_id).subquery())
    return (select(m.booking_id, func.sum(m.quantity).label('qty'),
                   func.sum(returned.c.qty).label('returned'))
            .select_from(moved).outerjoin(returned, returned.c.transfer_out_line_id == m.line_id)
            .group_by(m.booking_id).subquery())


def _booking_states(candidates):
    bookings = _bookings(candidates)
    b = bookings.c
    proof = _physical(bookings)
    issued = (select(Allocation.operations_booking_id.label('owner_id'))
              .join(Issued, Issued.allocation_id == Allocation.id)
              .where(Issued.issued_qty > 0, Allocation.operations_booking_id.in_(
                  select(b.owner_id).where(b.status == 'AWAITING_DELIVERY')))
              .distinct().subquery())
    valid = and_(proof.c.qty > 0, proof.c.qty == b.expected)
    code = booking_result(b.status, b.delivered_coverage_qty, issued.c.owner_id.is_not(None),
                          valid, proof.c.returned)
    code = case((b.id.is_(None), b.status), else_=code)
    codes = _once(select(b.request_id, code.label('code')).select_from(bookings)
                  .outerjoin(proof, proof.c.booking_id == b.id)
                  .outerjoin(issued, issued.c.owner_id == b.owner_id), 'booking_codes')
    return (select(codes.c.request_id, aggregate_booking_result(codes, None).label('code'))
            .group_by(codes.c.request_id).subquery())


def _private_states(candidates):
    """Compare proposed and confirmed units once per request and position."""
    c = candidates.c
    private = _once(select(c.id, c.workflow_cycle, c.status)
                    .where(c.status.in_(_HISTORY), c.request_type == 'PRIVATE'), 'private')
    p = private.c
    transfers = _once(select(p.id.label('request_id'), Transfer.id).select_from(private)
                      .join(D, D.id == p.id).join(Transfer, Transfer.delivery_request_id == D.id)
                      .where(Transfer.status == 'Confirmed', private_current_transfer_predicate()),
                      'private_transfers')
    t = transfers.c
    offers = _once(select(p.id.label('request_id'), Offer.id, Offer.status, Offer.requires_delivery_confirmation)
                   .select_from(private).join(Offer, and_(Offer.delivery_request_id == p.id,
                                                        Offer.workflow_cycle == p.workflow_cycle)),
                   'private_offers')
    o = offers.c
    pending = (select(o.request_id).where(o.status == 'ACCEPTED', o.requires_delivery_confirmation.is_(True))
               .distinct().subquery())
    expected = (select(o.request_id, Proposed.inventory_allocation_id.label('position'),
                       func.sum(Proposed.allocated_qty).label('qty'))
                .select_from(offers).join(OfferLine, OfferLine.offer_id == o.id)
                .join(Proposed, Proposed.offer_line_id == OfferLine.id)
                .where(OfferLine.disposition == 'STOCK_PROPOSED', Proposed.allocated_qty > 0)
                .group_by(o.request_id, Proposed.inventory_allocation_id).subquery())
    actual = (select(t.request_id, Movement.inventory_receipt_location_id.label('position'),
                     func.sum(Movement.quantity).label('qty'))
              .select_from(transfers).join(Movement, Movement.transfer_out_id == t.id)
              .group_by(t.request_id, Movement.inventory_receipt_location_id).subquery())
    a, e = actual.c, expected.c
    key = func.coalesce(a.request_id, e.request_id)
    balance = (select(key.label('request_id'),
                      func.bool_or(a.request_id.is_not(None)).label('has_actual'),
                      func.bool_or(or_(e.qty.is_(None), a.qty > e.qty)).label('extra'),
                      func.bool_or(func.coalesce(a.qty, 0) < e.qty).label('missing'))
               .select_from(actual.join(expected, and_(a.request_id == e.request_id,
                                                        a.position == e.position), full=True))
               .group_by(key).subquery())
    returned = (select(t.request_id, func.sum(Returned.return_qty).label('qty'))
                .select_from(transfers).join(Return, Return.transfer_out_id == t.id)
                .join(Returned, Returned.return_id == Return.id)
                .where(Return.status == 'Confirmed').group_by(t.request_id).subquery())
    code = private_result(p.status, func.coalesce(balance.c.has_actual, False),
                          pending.c.request_id.is_not(None), balance.c.extra,
                          balance.c.missing, returned.c.qty)
    return (select(p.id.label('request_id'), code.label('code')).select_from(private)
            .outerjoin(pending, pending.c.request_id == p.id)
            .outerjoin(balance, balance.c.request_id == p.id)
            .outerjoin(returned, returned.c.request_id == p.id).subquery())


def _filtered(statement, status, warehouse, request_type):
    """The caller already applied the original user, attention and search scope."""
    group = GROUPS[selected_stage()]
    apply_status = apply_warehouse_status_filter if warehouse else apply_request_status_filter
    base = statement.order_by(None).with_only_columns(
        D.id, D.created_at, D.status, D.workflow_cycle, D.request_type, maintain_column_froms=True)
    # These explicit filters cannot accept a derived booking or transfer status.
    raw_only = (status in ('PENDING', 'REJECTED') if warehouse else
                status in GROUPS['response'] + ('REJECTED', 'REJECTED_BY_WAREHOUSE', 'EXPIRED',
                                                 'RELEASED', 'CLOSED', 'NOT_DELIVERED', 'UNABLE_TO_SUPPLY'))
    if raw_only:
        raw = apply_status(base.where(D.status.in_(group)), status, effective=D.status)
        return raw.add_columns(D.status.label('effective'))
    if warehouse and status in ('APPROVED', 'DELIVERED'):
        base = base.where(D.status.in_(_HISTORY + ('DELIVERED',) if status=='DELIVERED' else _HISTORY))
    else:
        base = base.where(D.status.in_(tuple(dict.fromkeys(group + _HISTORY))))
    candidates = _once(base, 'candidates')
    c = candidates.c
    parts = []
    resolved = select(c.id, c.created_at, c.status).select_from(candidates)
    if request_type != 'PRIVATE':
        bookings = _booking_states(candidates)
        resolved = resolved.outerjoin(bookings, bookings.c.request_id == c.id)
        parts.append(bookings.c.code)
    if not request_type or request_type == 'PRIVATE':
        private = _private_states(candidates)
        resolved = resolved.outerjoin(private, private.c.request_id == c.id)
        parts.append(private.c.code)
    # A request without current-cycle evidence retains its actual stored state.
    states = _once(resolved.add_columns(func.coalesce(*parts, c.status).label('effective')), 'states')
    s = states.c
    selected = select(s.id, s.created_at, s.effective).where(s.effective.in_(group))
    return apply_status(selected, status, effective=s.effective, stored=s.status)


def status_choices(statement, *, warehouse=False):
    """Project all requested labels in one pass over authorized stage rows."""
    from sqlalchemy.dialects.postgresql import array
    from .lifecycle import request_status_options
    selected = _filtered(statement, '', warehouse, '').subquery()
    apply = apply_warehouse_status_filter if warehouse else apply_request_status_filter
    codes = request_status_options(warehouse=warehouse)
    flags = []
    for code in codes:
        condition = apply(select(D.id), code, effective=selected.c.effective, stored=D.status).whereclause
        flags.append(case((func.bool_or(condition if condition is not None else literal(True)), literal(code))))
    values = (select(func.unnest(array(flags)).label('value')).select_from(selected)
              .join(D, D.id == selected.c.id).subquery())
    return select(values.c.value, case(codes, value=values.c.value).label('label')).where(values.c.value.is_not(None))


def _display(warehouse):
    # These are all scalar relationships with unique keys. Load them only
    # after the slice. A requester's permissions, profile and shortcuts are
    # unrelated to their display name and must not be prefetched per page.
    yield joinedload(D.requested_by).lazyload('*')
    yield joinedload(D.asn_task)
    yield joinedload(D.celiac_area)
    yield joinedload(D.booking_header).load_only(Header.id)
    if warehouse:
        yield joinedload(D.operations_order)
        yield joinedload(D.source_order)
        yield joinedload(D.approval).load_only(Approval.status)
        yield joinedload(D.offer).load_only(Offer.workflow_cycle, Offer.version)
    else:
        # Requested and proposed delivery windows belong to this cycle only.
        yield joinedload(D.offer)


def register_page(statement, filters, page, *, warehouse=False, approval=False):
    """Count, validate retained selection and slice the same status snapshot."""
    # Restricted line visibility alone can cross PostgreSQL's JIT threshold.
    # This read-only GET transaction ends with request teardown. Never change
    # the pool's session defaults or affect actions and detail requests.
    db.session.connection().exec_driver_sql('SET LOCAL jit = off')
    size = pagination.size()
    requested = max(1, page or 1)
    # Reject offsets outside the BIGINT row-number domain before binding.
    if requested > (2**63 - 1) // size:
        requested = 1
    start = (requested - 1) * size
    raw = request.headers.get('X-APEX-Selected-Request', '')
    retained = int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 19 else 0
    if not 0 < retained <= 2**63 - 1:
        retained = 0
    # Approval status is already applied to the approval row. Never apply that
    # string as a second filter on the distinct request lifecycle.
    status = '' if approval else filters['status']
    filtered = _filtered(statement, status, warehouse, filters['request_type']).subquery('drq_filtered')
    f = filtered.c
    order = (f.created_at.desc().nulls_last(), f.id.desc())
    columns = [f.id, f.effective, func.count().over().label('total'),
               func.row_number().over(order_by=order).label('rn')]
    if retained:
        columns.append(func.bool_or(f.id == retained).over().label('retain'))
    ranked = select(*columns).subquery('drq_ranked')
    r = ranked.c
    offset = case((r.total > start, literal(start, type_=BigInteger)), else_=0)
    visible = _once(select(ranked).where(r.rn > offset, r.rn <= offset + size), 'visible')
    v = visible.c
    if approval:
        from .approval_services import approval_load_options
        options = approval_load_options()
    else:
        options = tuple(_display(warehouse))
    query = (select(D, v.total).select_from(visible).join(D, D.id == v.id)
             .options(*options, with_expression(D.lifecycle_status, v.effective))
             .order_by(v.rn).execution_options(populate_existing=True))
    if retained:
        query = query.add_columns(v.retain)
    result = db.session.execute(query).all()
    total = result[0].total if result else 0
    items = [row[0] for row in result]
    selection = raw if retained and result and result[0].retain else ''
    return Page(items, requested if start < total else 1, size, total), selection

