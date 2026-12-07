"""Read-only, source-backed Delivery Schedule outcomes and movement history.

Schedule tabs never own a persisted status. Physical quantities come from exact
confirmed Transfer Out lines; returns come from their permanent return-line
relationships. Original coverage remains separate from replacement stock.
"""
from __future__ import annotations

from apex_runtime.sql_cte import materialized_cte

from collections import defaultdict

from flask import url_for
from sqlalchemy import BigInteger, String, and_, case, cast, false, func, literal, or_, select, union_all
from sqlalchemy.orm import aliased

from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import (
    BookingInvoiceAllocation, DeliveryArrangement, DeliveryCoverage, DeliveryPhysical, DeliveryShipment,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine,
)
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (
    TransferOut, TransferOutLine, TransferOutReplacementOriginalLine, TransferOutReturn, TransferOutReturnLine,
)
from .models import OperationsBooking, OperationsBookingHeader, OperationsBatchAllocation


LABELS = {
    'PENDING_DELIVERY': 'Pending Delivery', 'DELIVERED': 'Delivered',
    'PARTIALLY_DELIVERED': 'Partially Delivered', 'RETURNED': 'Returned',
    'PARTIALLY_RETURNED': 'Partially Returned', 'CANCELLED': 'Cancelled',
    'NOT_DELIVERED': 'Not Delivered', 'REVIEW': 'Review', 'REJECTED': 'Rejected',
}


def status_tab(code):
    if code == 'PENDING_DELIVERY':
        return 'pending'
    if code in ('DELIVERED', 'PARTIALLY_DELIVERED'):
        return 'delivered'
    if code in ('RETURNED', 'PARTIALLY_RETURNED'):
        return 'returned'
    return 'closed'


def status_label(code):
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import delivery_status_presentation
    return LABELS.get(code) or delivery_status_presentation(code)['label']


def _kind(value):
    value = str(value or '').strip().lower()
    value = 'drq' if value in ('request', 'delivery_request') else value
    if value not in ('asn', 'booking', 'drq'):
        raise ValueError('Select an existing ASN, Booking or Delivery Request.')
    return value


def _keys(keys):
    result = []
    for kind, identity in keys:
        kind = _kind(kind)
        if isinstance(identity, bool):
            raise ValueError('A permanent source ID is required.')
        identity = int(identity)
        if not 0 < identity <= 9223372036854775807:
            raise ValueError('A permanent source ID is required.')
        if (kind, identity) not in result:
            result.append((kind, identity))
    return result


def _candidate_keys(keys):
    rows = [select(cast(literal(kind), String).label('kind'),
                   cast(literal(identity), BigInteger).label('identity')) for kind, identity in keys]
    if not rows:
        return select(cast(literal('booking'), String).label('kind'),
                      cast(literal(0), BigInteger).label('identity')).where(false()).cte()
    return union_all(*rows).cte() if len(rows) > 1 else rows[0].cte()


def _same(left, right):
    return and_(left.c.kind == right.c.kind, left.c.identity == right.c.identity)


def _booking_members(candidates, *, user=None, owner_ids=None):
    """Disjoint FK paths allow indexed joins instead of a candidate cross join."""
    B, H, D, L = OperationsBooking, OperationsBookingHeader, DeliveryRequest, DeliveryRequestLine
    def columns(current):
        return (candidates.c.kind, candidates.c.identity, B.id.label('booking_id'),
            func.coalesce(B.fulfillment_owner_booking_id, B.id).label('owner_id'),
            B.booked_qty, B.delivered_coverage_qty, B.status, B.fulfillment_mode,
            B.operations_entry_id, B.source_workflow_cycle.label('workflow_cycle'), current.label('is_current'))
    asn = (select(*columns(literal(True))).select_from(candidates)
        .join(B, B.booking_header_id == candidates.c.identity).where(candidates.c.kind == 'asn'))
    booking = (select(*columns(literal(True))).select_from(candidates)
        .join(B, B.id == candidates.c.identity).where(candidates.c.kind == 'booking'))
    current = B.source_workflow_cycle == D.workflow_cycle
    header = (select(*columns(current)).select_from(candidates)
        .join(H, H.source_delivery_request_id == candidates.c.identity)
        .join(B, B.booking_header_id == H.id).outerjoin(D, D.id == candidates.c.identity)
        .where(candidates.c.kind == 'drq'))
    legacy = (select(*columns(current)).select_from(candidates)
        .join(L, L.delivery_request_id == candidates.c.identity)
        .join(B, B.source_delivery_request_line_id == L.id).outerjoin(H, H.id == B.booking_header_id)
        .outerjoin(D, D.id == candidates.c.identity)
        .where(candidates.c.kind == 'drq', H.source_delivery_request_id.is_(None)))
    if owner_ids is not None:
        # Resolve the small set of owners with physical evidence before joining
        # every candidate's booking history. Preserve collective-owner priority.
        owner_scope = or_(and_(B.fulfillment_owner_booking_id.is_(None), B.id.in_(owner_ids)),
            B.fulfillment_owner_booking_id.in_(owner_ids))
        asn, booking, header, legacy = (path.where(owner_scope)
            for path in (asn, booking, header, legacy))
    paths = union_all(asn, booking, header, legacy).cte()
    if user is None:
        return paths
    from .booking_queries import booking_list_statement
    allowed = booking_list_statement(state={'status': 'ALL'}, user=user,
        include_asn_management=True, include_details=False)
    return select(paths).where(paths.c.booking_id.in_(
        allowed.with_only_columns(B.id).order_by(None))).cte()


def _physical_owner_ids():
    """Potential confirmed physical owners through the exact supported FK paths.

    Core tables keep this shared ID set immutable when ORM compilers adapt a
    surrounding report, facet or page query that reuses the same CTE graph.
    """
    B, T, L, P = (model.__table__ for model in (
        OperationsBooking, TransferOut, TransferOutLine, TransferOutReplacementOriginalLine))
    S, D, A = (model.__table__ for model in (
        DeliveryShipment, DeliveryPhysical, OperationsBatchAllocation))
    confirmed = select(T.c.id).where(T.c.status == 'Confirmed')
    paths = materialized_cte(union_all(
        select(L.c.operations_booking_id.label('owner_id')).where(
            L.c.transfer_out_id.in_(confirmed), L.c.operations_booking_id.is_not(None)),
        select(P.c.operations_booking_id.label('owner_id')).join(L, L.c.replacement_pair_id == P.c.id).where(
            L.c.transfer_out_id.in_(confirmed), L.c.operations_booking_id.is_(None), P.c.operations_booking_id.is_not(None)),
        select(B.c.id.label('owner_id')).where(B.c.transfer_out_id.in_(confirmed)),
        select(S.c.operations_booking_id.label('owner_id'))
            .join(D, D.c.shipment_id == S.c.id).join(L, L.c.id == D.c.transfer_out_line_id)
            .where(L.c.transfer_out_id.in_(confirmed), S.c.operations_booking_id.is_not(None)),
        select(A.c.operations_booking_id.label('owner_id'))
            .where(A.c.consumed_transfer_out_id.in_(confirmed)),
    ).cte())
    return select(paths.c.owner_id)


def _physical_rows(candidates, *, user=None):
    """One physical line per canonical schedule identity, including legacy FKs."""
    members = _booking_members(candidates, user=user)
    physical_members = _booking_members(candidates, user=user, owner_ids=_physical_owner_ids())
    owners = (select(physical_members.c.kind, physical_members.c.identity, physical_members.c.owner_id,
        func.bool_or(physical_members.c.is_current).label('is_current'))
        .group_by(physical_members.c.kind, physical_members.c.identity, physical_members.c.owner_id).cte())
    B = aliased(OperationsBooking)
    T, L, P = TransferOut, TransferOutLine, TransferOutReplacementOriginalLine
    physical_columns = lambda source: (source.c.kind, source.c.identity, L.id.label('line_id'), source.c.is_current)
    explicit = (select(*physical_columns(owners)).select_from(owners)
        .join(L, L.operations_booking_id == owners.c.owner_id))
    pair = (select(*physical_columns(owners)).select_from(owners)
        .join(P, P.operations_booking_id == owners.c.owner_id)
        .join(L, L.replacement_pair_id == P.id).where(L.operations_booking_id.is_(None)))
    legacy = (select(*physical_columns(owners)).select_from(owners)
        .join(B, B.id == owners.c.owner_id).join(L, L.transfer_out_id == B.transfer_out_id)
        .outerjoin(P, P.id == L.replacement_pair_id)
        .where(L.operations_booking_id.is_(None), P.operations_booking_id.is_(None)))
    shipment = (select(*physical_columns(owners)).select_from(owners)
        .join(DeliveryShipment, DeliveryShipment.operations_booking_id == owners.c.owner_id)
        .join(DeliveryPhysical, DeliveryPhysical.shipment_id == DeliveryShipment.id)
        .join(L, L.id == DeliveryPhysical.transfer_out_line_id)
        .outerjoin(P, P.id == L.replacement_pair_id)
        .where(L.operations_booking_id.is_(None), P.operations_booking_id.is_(None)))
    allocation = (select(*physical_columns(owners)).select_from(owners)
        .join(OperationsBatchAllocation, OperationsBatchAllocation.operations_booking_id == owners.c.owner_id)
        .join(L, L.transfer_out_id == OperationsBatchAllocation.consumed_transfer_out_id)
        .outerjoin(P, P.id == L.replacement_pair_id)
        .where(L.operations_booking_id.is_(None), P.operations_booking_id.is_(None)))
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import private_current_transfer_predicate
    private_current = private_current_transfer_predicate()
    private = (select(candidates.c.kind, candidates.c.identity, L.id.label('line_id'), private_current.label('is_current'))
        .select_from(candidates).join(DeliveryRequest, and_(candidates.c.kind == 'drq', DeliveryRequest.id == candidates.c.identity,
            DeliveryRequest.request_type == 'PRIVATE'))
        .join(T, T.delivery_request_id == DeliveryRequest.id).join(L, L.transfer_out_id == T.id))
    # Historical normalized shipments can predate the Transfer Out header FK.
    private_shipment = (select(candidates.c.kind, candidates.c.identity, L.id.label('line_id'), private_current.label('is_current'))
        .select_from(candidates).join(DeliveryRequest, and_(candidates.c.kind == 'drq', DeliveryRequest.id == candidates.c.identity,
            DeliveryRequest.request_type == 'PRIVATE'))
        .join(DeliveryShipment, DeliveryShipment.delivery_request_id == DeliveryRequest.id)
        .join(DeliveryPhysical, DeliveryPhysical.shipment_id == DeliveryShipment.id)
        .join(L, L.id == DeliveryPhysical.transfer_out_line_id).join(T, T.id == L.transfer_out_id))
    paths = union_all(explicit, pair, legacy, shipment, allocation, private, private_shipment).cte()
    linked = (select(paths.c.kind, paths.c.identity, paths.c.line_id,
        func.bool_or(paths.c.is_current).label('is_current'))
        .group_by(paths.c.kind, paths.c.identity, paths.c.line_id).cte())
    returned = (select(TransferOutReturnLine.transfer_out_line_id.label('line_id'),
        func.sum(TransferOutReturnLine.return_qty).label('quantity'))
        .join(TransferOutReturn, TransferOutReturn.id == TransferOutReturnLine.return_id)
        .where(TransferOutReturn.status == 'Confirmed',
            TransferOutReturnLine.transfer_out_line_id.in_(select(linked.c.line_id)))
        .group_by(TransferOutReturnLine.transfer_out_line_id).cte())
    statement = (select(linked.c.kind, linked.c.identity, linked.c.line_id, linked.c.is_current,
        T.id.label('transfer_id'), T.transfer_date, T.replacement_mode, L.quantity,
        func.coalesce(returned.c.quantity, 0).label('returned_qty'))
        .select_from(linked).join(L, L.id == linked.c.line_id).join(T, T.id == L.transfer_out_id)
        .outerjoin(returned, returned.c.line_id == linked.c.line_id).where(T.status == 'Confirmed'))
    if user is not None:
        from SIERRA_HEALTHCARE.app.modules.transfer_out.navigation import visible_transfer_statement
        visible = visible_transfer_statement(user, select(T.id))
        statement = statement.where(T.id.in_(visible))
    return statement.cte(), members


def _source_states(candidates):
    from SIERRA_HEALTHCARE.app.modules.asn_booking.status import status_rows as asn_status_rows
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import lifecycle_status_expression, booking_lifecycle_expression
    asns = asn_status_rows(select(candidates.c.identity).where(candidates.c.kind == 'asn'))
    a = select(literal('asn').label('kind'), asns.c.id.label('identity'),
        func.upper(func.replace(asns.c.status, ' ', '_')).label('code'))
    d = select(literal('drq').label('kind'), DeliveryRequest.id.label('identity'),
        lifecycle_status_expression(booking_cte_name='schedule_request_booking_status').label('code')).where(DeliveryRequest.id.in_(
            select(candidates.c.identity).where(candidates.c.kind == 'drq')))
    b = select(literal('booking').label('kind'), OperationsBooking.id.label('identity'),
        booking_lifecycle_expression().label('code')).where(OperationsBooking.id.in_(
            select(candidates.c.identity).where(candidates.c.kind == 'booking')))
    return materialized_cte(union_all(a, d, b).cte())


def _quantity_rows(candidates, members):
    delivered = case((and_(members.c.status.in_(('DELIVERED', 'RETURNED')),
        members.c.delivered_coverage_qty == 0), members.c.booked_qty), else_=members.c.delivered_coverage_qty)
    booking_rows = select(members.c.kind, members.c.identity, members.c.booked_qty,
        delivered.label('delivered_qty'), members.c.is_current, members.c.workflow_cycle)
    private_rows = (select(candidates.c.kind, candidates.c.identity,
        DeliveryRequestOfferLine.original_qty_consumed.label('booked_qty'),
        case((and_(DeliveryRequestOffer.requires_delivery_confirmation.is_(False),
                   DeliveryRequest.status == 'COMPLETED', DeliveryRequestOfferLine.delivered_coverage_qty == 0),
              DeliveryRequestOfferLine.original_qty_consumed),
             else_=DeliveryRequestOfferLine.delivered_coverage_qty).label('delivered_qty'),
        (DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle).label('is_current'),
        DeliveryRequestOffer.workflow_cycle)
        .select_from(candidates).join(DeliveryRequest, and_(candidates.c.kind == 'drq',
            DeliveryRequest.id == candidates.c.identity, DeliveryRequest.request_type == 'PRIVATE'))
        .join(DeliveryRequestOffer, DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id)
        .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.offer_id == DeliveryRequestOffer.id)
        .where(DeliveryRequestOfferLine.disposition == 'STOCK_PROPOSED',
            DeliveryRequestOffer.confirmed_delivery_to.is_not(None)))
    rows = union_all(booking_rows, private_rows).cte()
    cycles = (select(rows.c.kind, rows.c.identity, rows.c.workflow_cycle,
        func.sum(rows.c.booked_qty).label('booked_qty'), func.sum(rows.c.delivered_qty).label('delivered_qty'))
        .group_by(rows.c.kind, rows.c.identity, rows.c.workflow_cycle).cte())
    latest = (select(cycles, func.max(cycles.c.workflow_cycle).over(
        partition_by=(cycles.c.kind, cycles.c.identity)).label('latest_cycle')).cte())
    # Historical cancelled cycles are never added as fresh commitments. When a
    # new cycle has been booked, only its approved balance joins earlier issues.
    # Before then retain the complete last scheduled cycle, not one item's max.
    booked = func.sum(case((latest.c.workflow_cycle == latest.c.latest_cycle, latest.c.booked_qty),
        else_=latest.c.delivered_qty))
    return (materialized_cte(select(latest.c.kind, latest.c.identity, booked.label('booked_qty'),
        func.sum(latest.c.delivered_qty).label('delivered_coverage_qty'))
        .group_by(latest.c.kind, latest.c.identity).cte()))


def schedule_evidence(candidates, *, include_quantities=True):
    """One SQL row per authorized candidate; use before filtering/pagination."""
    candidates = materialized_cte(select(candidates.c.kind, candidates.c.identity).distinct().cte(), materialized=False)
    physical, members = _physical_rows(candidates)
    states = _source_states(candidates)
    aggregate = (select(physical.c.kind, physical.c.identity,
        func.sum(physical.c.quantity).label('transferred_qty'),
        func.sum(physical.c.returned_qty).label('returned_qty'),
        func.sum(case((physical.c.is_current, physical.c.quantity), else_=0)).label('current_transferred'),
        func.sum(case((physical.c.is_current, physical.c.returned_qty), else_=0)).label('current_returned'),
        func.min(physical.c.transfer_date).label('transfer_date'),
        func.max(physical.c.transfer_date).label('latest_transfer_date'))
        .group_by(physical.c.kind, physical.c.identity).cte())
    quantities = _quantity_rows(candidates, members) if include_quantities else None
    raw = states.c.code
    current_returned = func.coalesce(aggregate.c.current_returned, 0)
    current_transferred = func.coalesce(aggregate.c.current_transferred, 0)
    code = case(
        (raw.in_(('REVIEW', 'NOT_DELIVERED', 'CANCELLED', 'REJECTED')), raw),
        (raw == 'FULFILLMENT_REVIEW', 'REVIEW'),
        (raw == 'REJECTED_BY_WAREHOUSE', 'REJECTED'),
        (current_returned > 0, case((current_returned >= current_transferred, 'RETURNED'), else_='PARTIALLY_RETURNED')),
        (raw.in_(('NEW', 'APPROVED', 'AWAITING_DELIVERY')), 'PENDING_DELIVERY'),
        # A legacy returned status without an actual return is never invented
        # into the Returns tab. It remains a source record requiring review.
        (raw.in_(('RETURNED', 'PARTIALLY_RETURNED')), 'REVIEW'),
        else_=raw)
    transferred = func.coalesce(aggregate.c.transferred_qty, 0)
    returned = func.coalesce(aggregate.c.returned_qty, 0)
    booked = func.coalesce(quantities.c.booked_qty, 0) if include_quantities else literal(0)
    delivered = func.coalesce(quantities.c.delivered_coverage_qty, 0) if include_quantities else literal(0)
    result = (select(candidates.c.kind, candidates.c.identity, code.label('status_code'),
        booked.label('booked_qty'), delivered.label('delivered_coverage_qty'),
        func.greatest(0, booked - delivered).label('outstanding_qty'),
        transferred.label('transferred_qty'), returned.label('returned_qty'),
        func.greatest(0, transferred - returned).label('net_physical_qty'),
        aggregate.c.transfer_date, aggregate.c.latest_transfer_date)
        .select_from(candidates).join(states, _same(candidates, states))
        .outerjoin(aggregate, _same(candidates, aggregate)))
    if include_quantities:
        result = result.outerjoin(quantities, _same(candidates, quantities))
    return materialized_cte(result.cte())


def status_rows(kind, ids_select):
    kind = _kind(kind)
    ids = ids_select.subquery()
    candidates = select(literal(kind).label('kind'), list(ids.c)[0].label('identity')).cte()
    evidence = schedule_evidence(candidates)
    return select(evidence.c.identity.label('id'), evidence.c.status_code.label('code')).cte()


def _authorized_keys(keys, user):
    from .booking_queries import booking_list_statement
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import operations_delivery_request_statement
    result = set()
    requests = [identity for kind, identity in keys if kind == 'drq']
    if requests:
        query = operations_delivery_request_statement(user=user).where(DeliveryRequest.id.in_(requests))
        result.update(('drq', int(identity)) for identity in db.session.scalars(query.with_only_columns(DeliveryRequest.id).order_by(None)))
    children = booking_list_statement(state={'status': 'ALL'}, user=user, include_asn_management=True).order_by(None)
    bookings = [identity for kind, identity in keys if kind == 'booking']
    asns = [identity for kind, identity in keys if kind == 'asn']
    if asns:
        asns = list(db.session.scalars(select(ASNBooking.id).where(ASNBooking.id.in_(asns))))
    if bookings or asns:
        query = children.where(or_(OperationsBooking.id.in_(bookings), OperationsBooking.booking_header_id.in_(asns)))
        for identity, header in db.session.execute(query.with_only_columns(OperationsBooking.id, OperationsBooking.booking_header_id)):
            if identity in bookings:
                result.add(('booking', int(identity)))
            if header in asns:
                result.add(('asn', int(header)))
    return [key for key in keys if key in result]


def evidence_by_keys(keys, *, user):
    """Batch a page's metrics and exact references; never load the whole ledger."""
    keys = _authorized_keys(_keys(keys), user)
    if not keys:
        return {}
    candidates = _candidate_keys(keys)
    projection = schedule_evidence(candidates)
    result = {(row['kind'], int(row['identity'])): dict(row)
              for row in db.session.execute(select(projection)).mappings()}
    physical, members = _physical_rows(candidates, user=user)
    quantities = _quantity_rows(candidates, members)
    for row in db.session.execute(select(quantities)).mappings():
        target = result[(row['kind'], int(row['identity']))]
        target['booked_qty'] = int(row['booked_qty'] or 0)
        target['delivered_coverage_qty'] = int(row['delivered_coverage_qty'] or 0)
        target['outstanding_qty'] = max(0, target['booked_qty'] - target['delivered_coverage_qty'])
    records = list(db.session.execute(select(physical)).mappings())
    lines_by_key, keys_by_line = defaultdict(set), defaultdict(set)
    quantities_by_key = defaultdict(lambda: [0, 0])
    for row in records:
        key = (row['kind'], int(row['identity']))
        line = int(row['line_id'])
        lines_by_key[key].add(line)
        keys_by_line[line].add(key)
        quantities_by_key[key][0] += int(row['quantity'])
        quantities_by_key[key][1] += int(row['returned_qty'])
    line_ids = list(keys_by_line)
    transfer_ids = sorted({int(row['transfer_id']) for row in records})
    transfer_rows = list(db.session.execute(select(TransferOut.id, TransferOut.transfer_ref, TransferOut.transfer_date)
        .where(TransferOut.id.in_(transfer_ids)).order_by(TransferOut.transfer_date, TransferOut.id))) if transfer_ids else []
    transfers_by_id = {int(row.id): row for row in transfer_rows}
    source_kind = {'asn': 'ASN', 'booking': 'BOOKING', 'drq': 'REQUEST'}
    can_navigate = bool(module_permissions(user, 'transfer_out').view)
    for key, target in result.items():
        kind, identity = key
        target['status_label'] = status_label(target['status_code'])
        target['tab'] = status_tab(target['status_code'])
        target['key'] = f'{kind}:{identity}'
        target['transferred_qty'], target['returned_qty'] = quantities_by_key[key]
        target['net_physical_qty'] = max(0, target['transferred_qty'] - target['returned_qty'])
        linked = {int(row['transfer_id']) for row in records if (row['kind'], int(row['identity'])) == key}
        target['transfers'] = [{'id': str(row.id), 'reference': row.transfer_ref,
            'date': format_business_date(row.transfer_date),
            'url': url_for('transfer_out.list_transfers', open_transfer=row.id,
                source_kind=source_kind[kind], source_id=identity) if can_navigate else None}
            for row in transfer_rows if row.id in linked]
        dates = [transfers_by_id[tid].transfer_date for tid in linked]
        target['transfer_date'] = format_business_date(min(dates)) if dates else ''
        target['latest_transfer_date'] = format_business_date(max(dates)) if dates else ''
        target['returns'] = []
        target['net_coverage_qty'] = None
    if line_ids:
        return_rows = db.session.execute(select(TransferOutReturn.id, TransferOutReturn.return_ref,
            TransferOutReturn.created_at, TransferOutReturn.transfer_out_id,
            TransferOutReturnLine.transfer_out_line_id, TransferOutReturnLine.return_qty)
            .select_from(TransferOutReturn).join(TransferOutReturnLine, TransferOutReturnLine.return_id == TransferOutReturn.id)
            .where(TransferOutReturn.status == 'Confirmed', TransferOutReturnLine.transfer_out_line_id.in_(line_ids))
            .order_by(TransferOutReturn.created_at, TransferOutReturn.id))
        grouped = {}
        for row in return_rows:
            for key in keys_by_line[int(row.transfer_out_line_id)]:
                record = grouped.setdefault((key, int(row.id)), {'id': str(row.id), 'reference': row.return_ref,
                    'date': format_business_date(row.created_at), 'quantity': 0,
                    'transfer_id': str(row.transfer_out_id), 'transfer_reference': transfers_by_id[row.transfer_out_id].transfer_ref,
                    'url': url_for('transfer_out.list_transfers', open_transfer=row.transfer_out_id,
                        source_kind=source_kind[key[0]], source_id=key[1], _anchor='transfer-return-' + str(row.id)) if can_navigate else None})
                record['quantity'] += int(row.return_qty)
        for (key, identity), record in grouped.items():
            result[key]['returns'].append(record)
        _net_coverage(result, keys_by_line, records, members)
    for target in result.values():
        if target['net_coverage_qty'] is None:
            # No normalized coverage exists for some legacy deliveries. Only
            # exact original stock can supply a coverage fallback; replacement
            # physical quantities are deliberately never converted into units.
            key = (target['kind'], int(target['identity']))
            original_returns = sum(int(row['returned_qty']) for row in records
                if (row['kind'], int(row['identity'])) == key and not row['replacement_mode'])
            target['net_coverage_qty'] = max(0, target['delivered_coverage_qty'] - original_returns)
    return result


def _net_coverage(result, keys_by_line, physical_records, members):
    """Combine exact normalized and legacy coverage without converting stock.

    Immutable original coverage identifies the normalized part of a historical
    delivery. Its current correction may legitimately be zero. Only physical
    portions with no such lineage use the original-delivery legacy fallback.
    """
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import coverage_rows_subquery, physical_quantities_subquery
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import (
        DeliveryReconciliation, DeliveryReconciliationCoverage, DeliveryReconciliationPhysical,
    )
    from SIERRA_HEALTHCARE.app.modules.invoices.models import InvoiceLine
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNoteLine
    line_ids = list(keys_by_line)
    direct = list(db.session.execute(select(DeliveryPhysical.id.label('physical_id'),
        DeliveryPhysical.transfer_out_line_id, DeliveryPhysical.original_coverage_id, DeliveryCoverage.id,
        DeliveryCoverage.invoice_line_id, DeliveryCoverage.delivery_note_line_id,
        DeliveryCoverage.covered_qty, DeliveryCoverage.revoked_correction_id,
        DeliveryShipment.operations_booking_id, DeliveryShipment.delivery_request_offer_line_id,
        DeliveryArrangement.method,
        func.coalesce(InvoiceLine.operations_order_line_id, DeliveryNoteLine.operations_order_line_id).label('po_line_id'))
        .select_from(DeliveryPhysical).join(DeliveryCoverage, DeliveryCoverage.shipment_id == DeliveryPhysical.shipment_id)
        .join(DeliveryShipment, DeliveryShipment.id == DeliveryPhysical.shipment_id)
        .join(DeliveryArrangement, DeliveryArrangement.id == DeliveryShipment.arrangement_id)
        .outerjoin(InvoiceLine, InvoiceLine.id == DeliveryCoverage.invoice_line_id)
        .outerjoin(DeliveryNoteLine, DeliveryNoteLine.id == DeliveryCoverage.delivery_note_line_id)
        .where(DeliveryPhysical.transfer_out_line_id.in_(line_ids))))
    reconciled = list(db.session.execute(select(DeliveryPhysical.id.label('physical_id'),
        DeliveryPhysical.transfer_out_line_id, DeliveryReconciliationCoverage.id,
        DeliveryReconciliationCoverage.invoice_line_id, DeliveryReconciliation.revoked_correction_id,
        DeliveryShipment.operations_booking_id, DeliveryReconciliation.method,
        InvoiceLine.operations_order_line_id.label('po_line_id'))
        .select_from(DeliveryPhysical).join(DeliveryReconciliationPhysical,
            DeliveryReconciliationPhysical.delivery_physical_id == DeliveryPhysical.id)
        .join(DeliveryReconciliation, DeliveryReconciliation.id == DeliveryReconciliationPhysical.reconciliation_id)
        .join(DeliveryReconciliationCoverage, DeliveryReconciliationCoverage.reconciliation_id == DeliveryReconciliation.id)
        .join(DeliveryShipment, DeliveryShipment.id == DeliveryPhysical.shipment_id)
        .join(InvoiceLine, InvoiceLine.id == DeliveryReconciliationCoverage.invoice_line_id)
        .where(DeliveryPhysical.transfer_out_line_id.in_(line_ids))))
    member_rows = list(db.session.execute(select(members)).mappings())
    member_ids = {int(row['booking_id']) for row in member_rows}
    active_links, historical_links = defaultdict(set), defaultdict(set)
    if member_ids:
        for booking_id, invoice_line_id, revoked in db.session.execute(select(BookingInvoiceAllocation.booking_id,
                BookingInvoiceAllocation.invoice_line_id, BookingInvoiceAllocation.revoked_correction_id)
                .where(BookingInvoiceAllocation.booking_id.in_(member_ids))):
            historical_links[int(booking_id)].add(int(invoice_line_id))
            if revoked is None:
                active_links[int(booking_id)].add(int(invoice_line_id))
    members_by_key = defaultdict(list)
    for row in member_rows:
        members_by_key[(row['kind'], int(row['identity']))].append(row)
    owner_ids = {int(row['owner_id']) for row in member_rows}
    all_members = defaultdict(set)
    if owner_ids:
        for identity, owner in db.session.execute(select(OperationsBooking.id,
                func.coalesce(OperationsBooking.fulfillment_owner_booking_id, OperationsBooking.id))
                .where(or_(OperationsBooking.id.in_(owner_ids), OperationsBooking.fulfillment_owner_booking_id.in_(owner_ids)))):
            all_members[int(owner)].add(int(identity))

    def source_matches(row, key, *, historical=False):
        source_members = members_by_key[key]
        if not source_members:
            # Private bookings use approved offer-line identities, not PO
            # bookings; the whole request was authorized before this query.
            return key[0] == 'drq'
        matching = [member for member in source_members if row.operations_booking_id is None
                    or int(member['owner_id']) == int(row.operations_booking_id)]
        if not matching:
            return False
        visible = {int(member['booking_id']) for member in matching}
        if row.operations_booking_id is not None and all_members[int(row.operations_booking_id)].issubset(visible):
            # A complete authorized group also sees its expressly corrected
            # invoice coverage when the later invoice PO has changed.
            return True
        links_by_member = historical_links if historical else active_links
        links = set().union(*(links_by_member[int(member['booking_id'])] for member in matching))
        explicit = row.invoice_line_id is not None and int(row.invoice_line_id) in links
        legacy = row.po_line_id is not None and any(int(member['operations_entry_id']) == int(row.po_line_id)
            and (historical or not links_by_member[int(member['booking_id'])]) for member in matching)
        return explicit or legacy

    by_coverage, by_reconciliation = defaultdict(set), defaultdict(set)
    active_direct_physical = set()
    recorded_by_key = defaultdict(dict)
    normalized_physical = {int(row.physical_id) for row in reconciled}
    totals = {}
    for row in direct:
        if row.original_coverage_id is not None or row.method == 'REPLACEMENT':
            normalized_physical.add(int(row.physical_id))
        for key in keys_by_line[int(row.transfer_out_line_id)]:
            if source_matches(row, key, historical=True):
                recorded_by_key[key][int(row.id)] = int(row.covered_qty)
            if row.revoked_correction_id is not None or not source_matches(row, key):
                continue
            if row.method == 'REPLACEMENT' or row.original_coverage_id == row.id:
                by_coverage[int(row.id)].add(key)
                active_direct_physical.add((key, int(row.physical_id)))
                totals.setdefault(key, 0)
    for row in reconciled:
        if row.revoked_correction_id is not None:
            continue
        for key in keys_by_line[int(row.transfer_out_line_id)]:
            # A Delivery Note's direct coverage and its later invoice
            # reconciliation describe the same delivered obligation.
            if (key, int(row.physical_id)) not in active_direct_physical and source_matches(row, key):
                by_reconciliation[int(row.id)].add(key)
                totals.setdefault(key, 0)
    invoice_ids = {int(row.invoice_line_id) for row in direct + reconciled if row.invoice_line_id is not None}
    note_ids = {int(row.delivery_note_line_id) for row in direct if row.delivery_note_line_id is not None}
    for kind, ids in (('invoice_line_ids', invoice_ids), ('note_line_ids', note_ids)):
        if not ids:
            continue
        rows = coverage_rows_subquery('schedule_net_coverage_' + kind, **{kind: sorted(ids)})
        for coverage, reconciliation, quantity in db.session.execute(select(rows.c.coverage_id,
                rows.c.reconciliation_coverage_id, rows.c.covered_qty).where(or_(
                    rows.c.coverage_id.in_(list(by_coverage)), rows.c.reconciliation_coverage_id.in_(list(by_reconciliation))))):
            mapped = by_coverage[int(coverage)] if coverage is not None else by_reconciliation[int(reconciliation)]
            for key in mapped:
                totals[key] += int(quantity)

    # An old Original line and a newer normalized line can share one source.
    # Keep each exact legacy net quantity instead of discarding it as soon as
    # the source has any normalized coverage. Known normalized zeroes stay zero.
    net = physical_quantities_subquery('schedule_legacy_physical_net', transfer_line_ids=line_ids)
    physical = list(db.session.execute(select(net.c.physical_id, net.c.transfer_out_line_id,
        net.c.physical_qty, net.c.net_qty, DeliveryArrangement.method)
        .select_from(net).join(DeliveryShipment, DeliveryShipment.id == net.c.shipment_id)
        .join(DeliveryArrangement, DeliveryArrangement.id == DeliveryShipment.arrangement_id)))
    allocated, legacy_original, legacy_replacement = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0]), set()
    for row in physical:
        line_id = int(row.transfer_out_line_id)
        allocated[line_id][0] += int(row.physical_qty)
        allocated[line_id][1] += int(row.net_qty)
        for key in keys_by_line[line_id]:
            if int(row.physical_id) in normalized_physical:
                totals.setdefault(key, 0)
            elif row.method == 'ORIGINAL':
                legacy_original[key][0] += int(row.physical_qty)
                legacy_original[key][1] += int(row.net_qty)
            else:
                legacy_replacement.add(key)
    for row in physical_records:
        key = (row['kind'], int(row['identity']))
        recorded, net_recorded = allocated[int(row['line_id'])]
        unrecorded = max(0, int(row['quantity']) - recorded)
        if not unrecorded:
            continue
        if row['replacement_mode']:
            legacy_replacement.add(key)
        else:
            legacy_original[key][0] += unrecorded
            legacy_original[key][1] += max(0, int(row['quantity']) - int(row['returned_qty']) - net_recorded)
    for key, (quantity, net_quantity) in legacy_original.items():
        totals[key] = totals.get(key, 0) + net_quantity
    for key in legacy_replacement:
        # A legacy Replacement's original business stamp is authoritative.
        # Remove only immutable recorded portions already represented above;
        # later corrections never restore them through this fallback.
        remainder = max(0, result[key]['delivered_coverage_qty'] - sum(recorded_by_key[key].values())
            - legacy_original[key][0])
        totals[key] = totals.get(key, 0) + remainder
    for key, total in totals.items():
        result[key]['net_coverage_qty'] = total


def schedule_history(user, kind, identity):
    key = _keys([(kind, identity)])[0]
    result = evidence_by_keys([key], user=user)
    if key not in result:
        raise PermissionError('The scheduled delivery is unavailable in your authorized scope.')
    return result[key]


schedule_history_details = schedule_history
