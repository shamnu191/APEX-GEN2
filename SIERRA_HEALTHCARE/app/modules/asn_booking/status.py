"""One read-only ASN delivery status for lists, previews and filters.

The stored header retains approval/closure history. Delivery completion is
proved by the same physical-owner quantities and stock-source identities used
by the canonical stock lifecycle. No inventory or operational record is changed
while retrieving status, including older headers whose stored status is stale.
"""

from apex_runtime.sql_cte import materialized_cte
from sqlalchemy import String, and_, case, cast, func, or_, select, union_all

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBooking as Booking, OperationsBatchAllocation as Allocation,
    OperationsBatchAllocationLine as AllocationLine,
)
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (
    TransferOut, TransferOutLine, TransferOutReplacementOriginalLine,
    TransferOutReturn, TransferOutReturnLine,
)
from .models import ASNBooking, RELEASED_STATES


# Core table expressions keep this shared graph immutable when an ORM list
# compiler adapts its outer query. The graph is shared by multiple facet branches.
Booking = Booking.__table__
Allocation = Allocation.__table__
AllocationLine = AllocationLine.__table__
TransferOut = TransferOut.__table__
TransferOutLine = TransferOutLine.__table__
TransferOutReplacementOriginalLine = TransferOutReplacementOriginalLine.__table__
TransferOutReturn = TransferOutReturn.__table__
TransferOutReturnLine = TransferOutReturnLine.__table__
ASNBooking = ASNBooking.__table__


def status_rows(asn_ids, *, release_blocks=False):
    """A bounded SQL projection, keyed by the permanent ASN/header ID.

    ``asn_ids`` may be a scoped SQL select or an already authorized ID list.
    All children participate in completion, so one visible/delivered line can
    never make a partially delivered multi-line ASN appear fully delivered.
    """
    headers = select(ASNBooking.c.id, ASNBooking.c.status).where(ASNBooking.c.id.in_(asn_ids)).cte()
    children = (select(Booking.c.id, Booking.c.booking_header_id.label('asn_id'), Booking.c.status,
        func.coalesce(Booking.c.fulfillment_owner_booking_id, Booking.c.id).label('owner_id'))
        .where(Booking.c.booking_header_id.in_(select(headers.c.id))).cte())
    owners = (select(Booking.c.id, Booking.c.transfer_out_id,
        func.coalesce(Booking.c.actual_fulfillment_qty, Booking.c.booked_qty).label('physical_qty'),
        Booking.c.item_id, Booking.c.replacement_item_id, Booking.c.fulfillment_mode)
        .where(Booking.c.id.in_(select(children.c.owner_id))).cte())
    # The explicit line/coverage owner takes precedence over a legacy header
    # pointer. References and remarks are never used to identify a delivery.
    explicit_owner = func.coalesce(TransferOutLine.c.operations_booking_id,
        TransferOutReplacementOriginalLine.c.operations_booking_id)
    actual_columns = (owners.c.id.label('owner_id'), TransferOutLine.c.id.label('line_id'),
        TransferOutLine.c.inventory_receipt_location_id.label('source_id'),
        TransferOutLine.c.item_id, TransferOutLine.c.quantity)
    def actual_base():
        return (select(*actual_columns).select_from(TransferOutLine)
            .join(TransferOut, TransferOut.c.id == TransferOutLine.c.transfer_out_id)
            .where(TransferOut.c.status == 'Confirmed'))
    direct = actual_base().join(owners, owners.c.id == TransferOutLine.c.operations_booking_id)
    pair = (actual_base().join(TransferOutReplacementOriginalLine,
        TransferOutReplacementOriginalLine.c.id == TransferOutLine.c.replacement_pair_id)
        .join(owners, owners.c.id == TransferOutReplacementOriginalLine.c.operations_booking_id)
        .where(TransferOutLine.c.operations_booking_id.is_(None)))
    legacy = (actual_base().outerjoin(TransferOutReplacementOriginalLine,
        TransferOutReplacementOriginalLine.c.id == TransferOutLine.c.replacement_pair_id)
        .join(owners, owners.c.transfer_out_id == TransferOutLine.c.transfer_out_id)
        .where(TransferOutLine.c.operations_booking_id.is_(None),
            TransferOutReplacementOriginalLine.c.operations_booking_id.is_(None)))
    actual_lines = union_all(direct, pair, legacy).cte()
    actual_sources = (select(actual_lines.c.owner_id, actual_lines.c.source_id,
        func.sum(actual_lines.c.quantity).label('quantity'))
        .group_by(actual_lines.c.owner_id, actual_lines.c.source_id).cte())
    actual = (select(actual_sources.c.owner_id,
        func.sum(actual_sources.c.quantity).label('quantity'),
        func.jsonb_object_agg(cast(actual_sources.c.source_id, String), actual_sources.c.quantity).label('sources'))
        .group_by(actual_sources.c.owner_id).cte())
    expected_quantity = case((Allocation.c.status.in_(('ACTIVE', 'CONSUMED')),
        AllocationLine.c.allocated_qty), else_=AllocationLine.c.issued_qty)
    expected_sources = (select(Allocation.c.operations_booking_id.label('owner_id'),
        AllocationLine.c.inventory_allocation_id.label('source_id'),
        func.sum(expected_quantity).label('quantity'))
        .join(AllocationLine, AllocationLine.c.allocation_id == Allocation.c.id)
        .where(Allocation.c.operations_booking_id.in_(select(owners.c.id)),
            expected_quantity > 0)
        .group_by(Allocation.c.operations_booking_id, AllocationLine.c.inventory_allocation_id).cte())
    expected = (select(expected_sources.c.owner_id,
        func.jsonb_object_agg(cast(expected_sources.c.source_id, String), expected_sources.c.quantity).label('sources'))
        .group_by(expected_sources.c.owner_id).cte())
    issued_sources = (select(Allocation.c.operations_booking_id.label('owner_id'),
        AllocationLine.c.inventory_allocation_id.label('source_id'),
        func.sum(AllocationLine.c.issued_qty).label('quantity'))
        .join(AllocationLine, AllocationLine.c.allocation_id == Allocation.c.id)
        .where(Allocation.c.operations_booking_id.in_(select(owners.c.id)), AllocationLine.c.issued_qty > 0)
        .group_by(Allocation.c.operations_booking_id, AllocationLine.c.inventory_allocation_id).cte())
    issued = (select(issued_sources.c.owner_id,
        func.jsonb_object_agg(cast(issued_sources.c.source_id, String), issued_sources.c.quantity).label('sources'))
        .group_by(issued_sources.c.owner_id).cte())
    # This is the existing legacy fallback when there are no current allocation
    # sources. Preserve its recorded single delivery-item identity.
    recorded_items = (select(Allocation.c.operations_booking_id.label('owner_id'),
        func.count(func.distinct(Allocation.c.item_id)).label('item_count'),
        func.min(Allocation.c.item_id).label('item_id'))
        .where(Allocation.c.operations_booking_id.in_(select(owners.c.id)))
        .group_by(Allocation.c.operations_booking_id).cte())
    fallback_item = case((recorded_items.c.item_count == 1, recorded_items.c.item_id),
        (and_(owners.c.fulfillment_mode == 'REPLACEMENT', owners.c.replacement_item_id.is_not(None)),
            owners.c.replacement_item_id), else_=owners.c.item_id)
    item_mismatch = (select(actual_lines.c.owner_id)
        .join(owners, owners.c.id == actual_lines.c.owner_id)
        .outerjoin(recorded_items, recorded_items.c.owner_id == owners.c.id)
        .where(actual_lines.c.item_id != fallback_item).distinct().cte())
    returns = (select(actual_lines.c.owner_id)
        .join(TransferOutReturnLine, TransferOutReturnLine.c.transfer_out_line_id == actual_lines.c.line_id)
        .join(TransferOutReturn, TransferOutReturn.c.id == TransferOutReturnLine.c.return_id)
        .where(TransferOutReturn.c.status == 'Confirmed', TransferOutReturnLine.c.return_qty > 0)
        .distinct().cte())
    if release_blocks:
        # Share physical evidence with the register. A partially issued source
        # can release its remainder only if the posted issues reconcile exactly.
        # A legacy transfer without matched child progress needs individual review.
        return (select(children.c.asn_id).select_from(children)
            .join(owners, owners.c.id == children.c.owner_id)
            .outerjoin(actual, actual.c.owner_id == owners.c.id)
            .outerjoin(issued, issued.c.owner_id == owners.c.id)
            .where(or_(owners.c.id.in_(select(returns.c.owner_id)),
                children.c.status == 'RETURNED',
                and_(children.c.status == 'AWAITING_DELIVERY', or_(
                    actual.c.sources.is_distinct_from(issued.c.sources),
                    actual.c.quantity >= owners.c.physical_qty,
                    and_(owners.c.transfer_out_id.is_not(None), actual.c.quantity.is_(None))))))
            .distinct())
    verified = (materialized_cte(select(owners.c.id,
        func.coalesce(and_(actual.c.quantity > 0, actual.c.quantity == owners.c.physical_qty,
            case((expected.c.sources.is_not(None), expected.c.sources == actual.c.sources),
                else_=~owners.c.id.in_(select(item_mismatch.c.owner_id)))), False).label('complete'),
        func.coalesce(and_(actual.c.quantity > 0, actual.c.quantity <= owners.c.physical_qty,
            issued.c.sources.is_not(None), issued.c.sources == actual.c.sources), False).label('started'),
        owners.c.id.in_(select(returns.c.owner_id)).label('returned'))
        .outerjoin(actual, actual.c.owner_id == owners.c.id)
        .outerjoin(issued, issued.c.owner_id == owners.c.id)
        .outerjoin(expected, expected.c.owner_id == owners.c.id).cte()))
    summary = (materialized_cte(select(children.c.asn_id,
        func.count(children.c.id).label('line_count'),
        func.sum(case((and_(children.c.status == 'DELIVERED', verified.c.complete), 1), else_=0)).label('completed'),
        func.sum(case((verified.c.started, 1), else_=0)).label('started'),
        func.sum(case((or_(children.c.status == 'RETURNED', verified.c.returned), 1), else_=0)).label('returned'))
        .join(verified, verified.c.id == children.c.owner_id)
        .group_by(children.c.asn_id).cte()))
    status = case(
        (headers.c.status.in_(RELEASED_STATES), headers.c.status),
        (or_(headers.c.status == 'Returned', summary.c.returned > 0), 'Returned'),
        (and_(summary.c.line_count > 0, summary.c.completed == summary.c.line_count), 'Delivered'),
        (or_(summary.c.completed > 0, summary.c.started > 0), 'Partially Delivered'),
        (headers.c.status == 'Delivered', 'Not Delivered'),
        else_=headers.c.status)
    return (select(headers.c.id, status.label('status'))
        .outerjoin(summary, summary.c.asn_id == headers.c.id).cte())


def statuses_by_ids(asn_ids):
    ids = sorted({int(identity) for identity in asn_ids})
    if not ids:
        return {}
    rows = status_rows(ids)
    return dict(db.session.execute(select(rows.c.id, rows.c.status)).all())


def filter_value(value):
    text = ' '.join(str(value or '').split())
    if text.casefold() in ('partially delivered', 'partially_delivered'):
        return 'Partially Delivered'
    from .services import status_value
    return status_value(text, allow_returned=True)
