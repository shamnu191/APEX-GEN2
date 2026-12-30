"""Read-only Healthcare delivery lifecycle for request/schedule views and filters.

Approval state remains on DeliveryRequest.status.  Completed physical delivery
is derived from canonical Booking -> confirmed Transfer Out lineage (or exact
Private/Cash source allocations).  No UI action writes a status through here.
"""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import and_, case, exists, func, literal, or_, select

# Presentation codes do not add/rename any persisted database status.
_STATUS = {
    'PENDING_ASN_BOOKING': ('Pending ASN Booking', 'amber'),
    'ASN_EDIT_REQUIRED': ('Edit Required — Direct Delivery', 'orange'),
    'ASN_RESPONDED': ('ASN Response', 'teal'),
    'ASN_DIRECT_SENT': ('Direct Delivery Requested', 'blue'),
    'ASN_DECLINED': ('ASN Request Rejected', 'red'),
    "DRAFT": ("Draft", "neutral"),
    "PENDING_DELIVERY_APPROVAL": ("Pending Delivery Request Approval", "amber"),
    "PENDING_APPROVAL": ("Pending Approval", "amber"),
    "PENDING": ("Pending Warehouse Review", "blue"),
    "PENDING_WAREHOUSE_REVIEW": ("Pending Warehouse Review", "blue"),
    "AWAITING_WAREHOUSE_REVISION": ("Awaiting Warehouse Revision", "cyan"),
    "AWAITING_REQUESTER_RESPONSE": ("Awaiting Sales Approval", "amber"),
    "AWAITING_RESPONSE": ("Awaiting Sales Approval", "amber"),
    "RETURNED_FOR_EDIT": ("Returned for Edit", "orange"),
    "CHANGES_REQUESTED": ("Changes Requested", "orange"),
    "ACCEPTED": ("Accepted", "teal"),
    "APPROVED": ("Approved", "teal"),
    "AUTO_APPROVED": ("Auto Approved", "teal"),
    "CONVERTED_TO_BOOKING": ("Accepted", "teal"),
    "AWAITING_DELIVERY": ("Pending Delivery", "indigo"),
    "PARTIALLY_DELIVERED": ("Partially Delivered", "blue"),
    "DELIVERED": ("Delivered", "green"),
    "CANCELLED": ("Cancelled", "neutral"),
    "REJECTED": ("Rejected", "red"),
    "REJECTED_BY_WAREHOUSE": ("Rejected by Warehouse", "red"),
    "UNABLE_TO_SUPPLY": ("Unable to Supply", "coral"),
    "RETURNED": ("Returned", "orange"),
    "PARTIALLY_RETURNED": ("Partially Returned", "orange"),
    "EXPIRED": ("Expired", "neutral"),
    "REVIEW": ("Review", "amber"),
    "NOT_DELIVERED": ("Not Delivered", "neutral"),
    "RELEASED": ("Released", "neutral"),
    "CLOSED": ("Closed", "neutral"),
    "COMPLETED": ("Completed", "neutral"),
    "FULFILLMENT_REVIEW": ("Delivery Record Needs Review", "amber"),
}
# Display-label inputs are allowed for retained server templates; no business
# query or state transition matches display text.
_LABEL_CODES = {label.upper(): code for code, (label, _) in _STATUS.items()}
_LABEL_CODES.update({"PENDING DELIVERY": "AWAITING_DELIVERY", "PENDING APPROVAL": "PENDING_DELIVERY_APPROVAL",
                     "UNABLE TO DELIVER": "UNABLE_TO_SUPPLY"})


def delivery_status_presentation(code, label=None):
    source = str(code or "").strip()
    key = source.upper()
    key = _LABEL_CODES.get(key, key) if key not in _STATUS else key
    known = _STATUS.get(key)
    return {"code": key, "label": str(label) if label is not None else known[0] if known else source.replace("_", " ").title() or "Not Recorded",
            "css_class": "status-delivery-" + (known[1] if known else "neutral")}


WAREHOUSE_GROUPS = {
    'PENDING': 'Pending',
    'REJECTED': 'Rejected',
    'APPROVED': 'Approved',
    'DELIVERED': 'Delivered',
}
WAREHOUSE_PENDING = ('PENDING', 'PENDING_WAREHOUSE_REVIEW', 'AWAITING_WAREHOUSE_REVISION')


def warehouse_status_group(value):
    """Normalize old warehouse links without changing operational statuses."""
    value = str(value or '').strip().upper()
    if value in (*WAREHOUSE_PENDING, 'HOME_PENDING', 'ACTION_REQUIRED'):
        return 'PENDING'
    if value == 'REJECTED_BY_WAREHOUSE':
        return 'REJECTED'
    if value in ('ACCEPTED', 'AWAITING_DELIVERY', 'PARTIALLY_DELIVERED', 'CONVERTED_TO_BOOKING'):
        return 'APPROVED'
    if value == 'COMPLETED':
        return 'DELIVERED'
    return value if value in WAREHOUSE_GROUPS else ''


def apply_warehouse_status_filter(stmt, status, *, effective=None, stored=None):
    from .models import DeliveryRequest as D
    raw = D.status if stored is None else stored
    group = warehouse_status_group(status)
    if group == 'PENDING':
        return stmt.where(raw.in_(WAREHOUSE_PENDING))
    if group == 'REJECTED':
        return stmt.where(raw.in_(('REJECTED', 'REJECTED_BY_WAREHOUSE')))
    if group in ('DELIVERED', 'APPROVED'):
        # Only a response accepted for fulfillment enters the booking / direct
        # transfer lifecycle. The initial request approval sends it to review.
        lifecycle = lifecycle_status_expression() if effective is None else effective
        stmt = stmt.where(raw.in_(('ACCEPTED', 'COMPLETED', 'DELIVERED')))
        if group == 'DELIVERED':
            return stmt.where(lifecycle == 'DELIVERED')
        return stmt.where(lifecycle.in_(('ACCEPTED', 'AWAITING_DELIVERY', 'PARTIALLY_DELIVERED')))
    return stmt


def request_status_options(*, warehouse=False):
    if warehouse:
        return dict(WAREHOUSE_GROUPS)
    from .models import DELIVERY_REQUEST_STATUS_LABELS
    options = {code: label for code, label in DELIVERY_REQUEST_STATUS_LABELS.items() if code != "COMPLETED"}
    options.update({code: _STATUS[code][0] for code in (
        "AWAITING_DELIVERY", "PARTIALLY_DELIVERED", "DELIVERED", "PARTIALLY_RETURNED", "RETURNED")})
    return options


def _booking_code(booking):
    raw = str(getattr(booking, "status", "") or "")
    if raw == 'AWAITING_DELIVERY':
        owner = getattr(booking, 'fulfillment_owner_booking', None) or booking
        issued = sum(int(getattr(line, 'issued_qty', 0) or 0)
            for group in getattr(owner, 'batch_allocations', ()) for line in group.lines)
        if int(getattr(booking, 'delivered_coverage_qty', 0) or 0) > 0 or issued > 0:
            return 'PARTIALLY_DELIVERED'
    if raw != "DELIVERED":
        return raw
    if hasattr(booking, '_sa_instance_state'):
        from ..operations.stock_lifecycle import lifecycle
        lines = lifecycle.booking_lines([booking])
        if not lifecycle._verified_delivery(lifecycle._owner(booking), lines):return "FULFILLMENT_REVIEW"
        return "RETURNED" if lifecycle.return_rows(lines) else "DELIVERED"
    transfer = getattr(booking, "transfer_out", None)
    owner = getattr(booking, "fulfillment_owner_booking", None)
    if transfer is None and owner is not None:
        transfer = getattr(owner, "transfer_out", None)
    if transfer is None or getattr(transfer, "status", None) != "Confirmed" or int(getattr(transfer, "total_quantity", 0) or 0) <= 0:
        return "FULFILLMENT_REVIEW"
    total = int(transfer.total_quantity or 0)
    physical_owner = owner if owner is not None else booking
    expected = int(getattr(physical_owner, "physical_delivery_qty", getattr(physical_owner, "actual_fulfillment_qty", 0)) or 0)
    if expected <= 0 or total != expected:
        return "FULFILLMENT_REVIEW"
    returned = int(getattr(transfer, "returned_quantity", 0) or 0)
    return "RETURNED" if returned else "DELIVERED"


def booking_lifecycle(booking):
    return delivery_status_presentation(_booking_code(booking))


def aggregate_booking_code(bookings):
    codes = [_booking_code(row) for row in bookings]
    if not codes:
        return None
    values = set(codes)
    if "FULFILLMENT_REVIEW" in values:
        return "FULFILLMENT_REVIEW"
    if any(value not in {"AWAITING_DELIVERY", "PARTIALLY_DELIVERED", "DELIVERED", "RETURNED", "PARTIALLY_RETURNED", "CANCELLED"} for value in values):
        return next(value for value in codes if value not in {"AWAITING_DELIVERY", "PARTIALLY_DELIVERED", "DELIVERED", "RETURNED", "PARTIALLY_RETURNED", "CANCELLED"})
    if len(values) == 1:
        return codes[0]
    if values & {"RETURNED", "PARTIALLY_RETURNED"}:return "RETURNED"
    if 'PARTIALLY_DELIVERED' in values:return 'PARTIALLY_DELIVERED'
    physically_moved = bool(values & {"DELIVERED", "RETURNED", "PARTIALLY_RETURNED"})
    if "AWAITING_DELIVERY" in values:
        return "PARTIALLY_DELIVERED" if physically_moved else "AWAITING_DELIVERY"
    if "CANCELLED" in values:
        return "PARTIALLY_DELIVERED" if physically_moved else "CANCELLED"
    return "PARTIALLY_RETURNED" if values & {"RETURNED", "PARTIALLY_RETURNED"} else "DELIVERED"


def _private_code(parent, transfers):
    transfers = [t for t in transfers if t.status == "Confirmed" and int(t.delivery_request_id or 0) == int(parent.id)]
    if hasattr(parent, '_sa_instance_state') and transfers:
        from SIERRA_HEALTHCARE.app.extensions import db
        from .models import DeliveryRequest
        from ..transfer_out.models import TransferOut
        current = set(db.session.scalars(select(TransferOut.id)
            .join(DeliveryRequest, DeliveryRequest.id == TransferOut.delivery_request_id)
            .where(TransferOut.id.in_([value.id for value in transfers]), private_current_transfer_predicate())))
        transfers = [value for value in transfers if value.id in current]
    if not transfers:
        from .private_delivery import pending_private_delivery
        return 'AWAITING_DELIVERY' if pending_private_delivery(parent) else None
    expected, actual = defaultdict(int), defaultdict(int)
    for line in getattr(getattr(parent, "offer", None), "lines", ()):
        if getattr(line, "disposition", None) == "UNABLE_TO_SUPPLY":
            continue
        for allocation in getattr(line, "allocation_lines", ()):
            if int(allocation.allocated_qty) > 0:
                expected[int(allocation.inventory_allocation_id)] += int(allocation.allocated_qty)
    for transfer in transfers:
        for line in transfer.lines:
            actual[int(line.inventory_receipt_location_id)] += int(line.quantity)
    if not expected or any(key not in expected or amount > expected[key] for key, amount in actual.items()):
        return "FULFILLMENT_REVIEW"
    if actual != expected:
        return "PARTIALLY_DELIVERED"
    total = sum(int(t.total_quantity or 0) for t in transfers)
    returned = sum(int(t.returned_quantity or 0) for t in transfers)
    return "RETURNED" if returned else "DELIVERED"


def delivery_lifecycle(row, *, warehouse=False, bookings=None):
    if hasattr(row, "booking_header_id") and hasattr(row, "booked_qty"):
        return booking_lifecycle(row)
    parent = getattr(row, "request", row)
    if parent is None:  # standalone schedule record
        children = list(bookings if bookings is not None else getattr(row, "bookings", ()))
        return delivery_status_presentation(aggregate_booking_code(children) or getattr(row, "status_label", ""))
    raw = str(getattr(parent, "status", "") or "")
    code = raw
    # Current query projection is one canonical SQL expression used by filtering
    # and pagination. Explicit bookings supplied after a mutation take priority.
    projected = getattr(parent, "lifecycle_status", None) if bookings is None else None
    if projected is not None:
        code = projected
    elif raw in ('ASN_RESPONDED', 'ASN_DIRECT_SENT'):
        from .models import DeliveryRequest as D
        from ...extensions import db
        code = db.session.scalar(select(lifecycle_status_expression()).select_from(D).where(D.id == parent.id)) or raw
    elif raw in {"ACCEPTED", "COMPLETED"}:
        if str(getattr(parent, "request_type", "")) == "PRIVATE":
            transfers = getattr(row, "transfers", None)
            if transfers is None:
                from sqlalchemy import inspect
                state = inspect(parent, raiseerr=False)
                session = state.session if state is not None else None
                if session is not None:
                    code = session.scalar(select(lifecycle_status_expression()).where(type(parent).id == parent.id)) or raw
            else:
                code = _private_code(parent, transfers) or raw
        else:
            header = getattr(parent, "booking_header", None)
            children = list(bookings if bookings is not None else getattr(header, "lines", ()))
            children = [child for child in children if int(getattr(child, 'source_workflow_cycle', 1)) == int(getattr(parent, 'workflow_cycle', 1))]
            code = aggregate_booking_code(children) or raw
    if raw in {'CANCELLED', 'REVIEW', 'NOT_DELIVERED'}:
        code = raw
    result = delivery_status_presentation(code)
    result.update(request_status=raw, request_status_label=(getattr(parent, "warehouse_status_label", raw) if warehouse else getattr(parent, "status_label", raw)))
    return result


def booking_lifecycle_expression():
    """SQL presentation/filter state for a standalone canonical Booking."""
    from ..operations.models import OperationsBooking, OperationsBatchAllocation, OperationsBatchAllocationLine
    from ..operations.booking_queries import (
        _effective_physical_qty_expr, _effective_returned_qty_expr,
    )
    from ..operations.stock_lifecycle import lifecycle
    quantity = lifecycle.delivered_quantity_expression()
    returned = _effective_returned_qty_expr()
    valid = and_(quantity > 0, quantity == _effective_physical_qty_expr())
    issued = exists(select(OperationsBatchAllocationLine.id).join(OperationsBatchAllocation,
        OperationsBatchAllocation.id == OperationsBatchAllocationLine.allocation_id)
        .where(OperationsBatchAllocation.operations_booking_id == func.coalesce(
            OperationsBooking.fulfillment_owner_booking_id, OperationsBooking.id),
               OperationsBatchAllocationLine.issued_qty > 0)).correlate(OperationsBooking)
    return booking_result(OperationsBooking.status, OperationsBooking.delivered_coverage_qty,
                          issued, valid, returned)


def booking_result(status, coverage, issued, valid, returned):
    """Use the same precedence for a single booking and the register's grouped facts."""
    return case((and_(status == 'AWAITING_DELIVERY', or_(coverage > 0, issued)), 'PARTIALLY_DELIVERED'),
                (status != 'DELIVERED', status),
                (~func.coalesce(valid, False), 'FULFILLMENT_REVIEW'),
                (returned > 0, 'RETURNED'), else_='DELIVERED')


def direct_response_rows(scope=None):
    """Follow only the linked Direct request and its current-cycle bookings.

    A pending approval or Warehouse response keeps coverage outstanding.
    Use the same relation for the register and for a single request.
    """
    from sqlalchemy.orm import aliased
    from .models import DeliveryRequest as D
    from .coordinator_models import AsnResult as R, AsnTask as T
    from ..operations.models import OperationsBooking as B, OperationsBookingHeader as H
    from .stages import GROUPS
    parent = D if scope is None else scope.c
    child = aliased(D)
    fallback = case((child.status.in_(GROUPS['cancelled']), 'CANCELLED'),
                    (child.status == 'COMPLETED', 'DELIVERED'), else_='AWAITING_DELIVERY')
    if scope is None:
        fields = (T.request_id.label('request_id'),
                  case((B.id.is_(None), fallback), else_=booking_lifecycle_expression()).label('code'))
        stmt = (select(*fields).select_from(T).where(T.request_id == D.id, T.cycle == D.workflow_cycle)
                .correlate(D))
    else:
        fields = (parent.id.label('request_id'), B.id, func.coalesce(B.status, fallback).label('status'),
                  B.delivered_coverage_qty, B.fulfillment_owner_booking_id, B.actual_fulfillment_qty, B.transfer_out_id)
        stmt = (select(*fields).select_from(scope)
                .join(T, and_(T.request_id == parent.id, T.cycle == parent.workflow_cycle)))
    return (stmt.join(R, R.task_id == T.id).join(child, child.id == R.direct_request_id)
            .outerjoin(H, and_(H.source_delivery_request_id == child.id, child.status.in_(('ACCEPTED', 'COMPLETED'))))
            .outerjoin(B, and_(B.booking_header_id == H.id, B.source_workflow_cycle == child.workflow_cycle))
            .where(parent.status.in_(('ASN_RESPONDED','ASN_DIRECT_SENT')), R.action == 'DIRECT'))


def _booking_status_rows(*, cte_name=None):
    from sqlalchemy import union_all
    from .models import DeliveryRequest, DeliveryRequestLine
    from ..operations.models import OperationsBooking, OperationsBookingHeader
    # Header-linked and legacy line-linked bookings are disjoint. Each path
    # reaches the current request through its FK before computing child status.
    header = (select(OperationsBookingHeader.source_delivery_request_id.label('request_id'),
        booking_lifecycle_expression().label('code')).select_from(OperationsBookingHeader)
        .join(OperationsBooking, OperationsBooking.booking_header_id == OperationsBookingHeader.id)
        .where(OperationsBookingHeader.source_delivery_request_id == DeliveryRequest.id,
            OperationsBooking.source_workflow_cycle == DeliveryRequest.workflow_cycle).correlate(DeliveryRequest))
    legacy = (select(DeliveryRequestLine.delivery_request_id.label('request_id'),
        booking_lifecycle_expression().label('code')).select_from(DeliveryRequestLine)
        .join(OperationsBooking, OperationsBooking.source_delivery_request_line_id == DeliveryRequestLine.id)
        .outerjoin(OperationsBookingHeader, OperationsBookingHeader.id == OperationsBooking.booking_header_id)
        .where(DeliveryRequestLine.delivery_request_id == DeliveryRequest.id,
            OperationsBookingHeader.source_delivery_request_id.is_(None),
            OperationsBooking.source_workflow_cycle == DeliveryRequest.workflow_cycle).correlate(DeliveryRequest))
    from .coordinator_models import AsnResult as R, AsnTask as T
    linked = (select(T.request_id.label('request_id'), booking_lifecycle_expression().label('code'))
              .select_from(T).join(R, R.task_id == T.id).join(OperationsBooking, OperationsBooking.id == R.booking_id)
              .where(T.request_id == DeliveryRequest.id, T.cycle == DeliveryRequest.workflow_cycle,
                     DeliveryRequest.status == 'ASN_RESPONDED').correlate(DeliveryRequest))
    own = DeliveryRequest.status.in_(('ACCEPTED','COMPLETED'))
    return union_all(header.where(own), legacy.where(own), linked, direct_response_rows()).cte(cte_name, nesting=True).prefix_with('MATERIALIZED')


def _booking_status_expression(*, cte_name=None):
    from .models import DeliveryRequest
    rows = _booking_status_rows(cte_name=cte_name)
    code = aggregate_booking_result(rows, DeliveryRequest.status)
    return select(code).select_from(rows).correlate(DeliveryRequest).scalar_subquery()


def aggregate_booking_result(rows, fallback):
    """Aggregate current-cycle child states, including historical review exceptions."""
    def count_code(*codes):
        return func.coalesce(func.sum(case((rows.c.code.in_(codes), 1), else_=0)), 0)
    total = func.count(rows.c.code)
    moved = count_code("DELIVERED", "RETURNED", "PARTIALLY_RETURNED", 'PARTIALLY_DELIVERED')
    pending, cancelled = count_code("AWAITING_DELIVERY"), count_code("CANCELLED")
    unknown = func.min(case((~rows.c.code.in_(("AWAITING_DELIVERY", "PARTIALLY_DELIVERED", "DELIVERED", "RETURNED", "PARTIALLY_RETURNED", "CANCELLED", "FULFILLMENT_REVIEW")), rows.c.code), else_=None))
    return case((total == 0, fallback),
                (count_code("FULFILLMENT_REVIEW") > 0, "FULFILLMENT_REVIEW"),
                (unknown.is_not(None), unknown),
                (count_code("RETURNED", "PARTIALLY_RETURNED") > 0, "RETURNED"),
                (count_code('PARTIALLY_DELIVERED') > 0, 'PARTIALLY_DELIVERED'),
                (and_(pending > 0, moved > 0), "PARTIALLY_DELIVERED"),
                (pending > 0, "AWAITING_DELIVERY"),
                (and_(cancelled > 0, moved > 0), "PARTIALLY_DELIVERED"),
                (cancelled > 0, "CANCELLED"),
                else_="DELIVERED")



def private_current_transfer_predicate():
    from .models import DeliveryRequest, DeliveryRequestOffer, DeliveryRequestOfferLine
    from ..customer_delivery.models import DeliveryShipment
    from ..transfer_out.models import TransferOut
    mapped = exists(select(DeliveryShipment.id).join(DeliveryRequestOfferLine,
        DeliveryRequestOfferLine.id == DeliveryShipment.delivery_request_offer_line_id)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .where(DeliveryShipment.transfer_out_id == TransferOut.id,
               DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id,
               DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle)).correlate(TransferOut, DeliveryRequest)
    legacy = and_(DeliveryRequest.workflow_cycle == 1, ~exists(select(DeliveryShipment.id)
        .where(DeliveryShipment.transfer_out_id == TransferOut.id,
               DeliveryShipment.delivery_request_offer_line_id.is_not(None))).correlate(TransferOut))
    return or_(mapped, legacy)


def _private_status_expression():
    from .models import DeliveryRequest, DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine
    from ..transfer_out.models import TransferOut, TransferOutLine, TransferOutReturn, TransferOutReturnLine
    expected = select(DeliveryRequestOffer.delivery_request_id.label("request_id"), DeliveryRequestOfferAllocationLine.inventory_allocation_id.label("allocation_id"), func.sum(DeliveryRequestOfferAllocationLine.allocated_qty).label("quantity")).join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.offer_id == DeliveryRequestOffer.id).join(DeliveryRequestOfferAllocationLine, DeliveryRequestOfferAllocationLine.offer_line_id == DeliveryRequestOfferLine.id).join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id).where(DeliveryRequestOfferLine.disposition == "STOCK_PROPOSED", DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle, DeliveryRequestOfferAllocationLine.allocated_qty > 0).group_by(DeliveryRequestOffer.delivery_request_id, DeliveryRequestOfferAllocationLine.inventory_allocation_id).subquery("lifecycle_private_expected")
    actual = select(TransferOut.delivery_request_id.label("request_id"), TransferOutLine.inventory_receipt_location_id.label("allocation_id"), func.sum(TransferOutLine.quantity).label("quantity")).join(TransferOutLine, TransferOutLine.transfer_out_id == TransferOut.id).join(DeliveryRequest, DeliveryRequest.id == TransferOut.delivery_request_id).where(TransferOut.delivery_request_id.is_not(None), TransferOut.status == "Confirmed", private_current_transfer_predicate()).group_by(TransferOut.delivery_request_id, TransferOutLine.inventory_receipt_location_id).subquery("lifecycle_private_actual")
    same = and_(actual.c.request_id == expected.c.request_id, actual.c.allocation_id == expected.c.allocation_id)
    has_actual = exists(select(1).select_from(actual).where(actual.c.request_id == DeliveryRequest.id)).correlate(DeliveryRequest)
    missing = exists(select(1).select_from(expected.outerjoin(actual, same)).where(expected.c.request_id == DeliveryRequest.id, func.coalesce(actual.c.quantity, 0) < expected.c.quantity)).correlate(DeliveryRequest)
    extra = exists(select(1).select_from(actual.outerjoin(expected, and_(actual.c.request_id == expected.c.request_id, actual.c.allocation_id == expected.c.allocation_id))).where(actual.c.request_id == DeliveryRequest.id, or_(expected.c.quantity.is_(None), actual.c.quantity > expected.c.quantity))).correlate(DeliveryRequest)
    returned = select(func.coalesce(func.sum(TransferOutReturnLine.return_qty), 0)).join(TransferOutReturn, TransferOutReturn.id == TransferOutReturnLine.return_id).join(TransferOut, TransferOut.id == TransferOutReturn.transfer_out_id).where(TransferOut.delivery_request_id.is_not(None), TransferOut.status == "Confirmed", TransferOutReturn.status == "Confirmed", TransferOut.delivery_request_id == DeliveryRequest.id, private_current_transfer_predicate()).correlate(DeliveryRequest).scalar_subquery()
    pending = exists(select(1).select_from(DeliveryRequestOffer).where(
        DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id,
        DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle,
        DeliveryRequestOffer.status == 'ACCEPTED',
        DeliveryRequestOffer.requires_delivery_confirmation.is_(True))).correlate(DeliveryRequest)
    return private_result(DeliveryRequest.status, has_actual, pending, extra, missing, returned)


def private_result(raw, has_actual, pending, extra, missing, returned):
    return case((~has_actual, case((pending, 'AWAITING_DELIVERY'), else_=raw)),
                (extra, 'FULFILLMENT_REVIEW'), (missing, 'PARTIALLY_DELIVERED'),
                (returned > 0, 'RETURNED'), else_='DELIVERED')


def lifecycle_status_expression(*, booking_cte_name=None):
    """SQL equivalent of delivery_lifecycle; usable before pagination/facets."""
    from .models import DeliveryRequest
    return case((~DeliveryRequest.status.in_(("ACCEPTED", "COMPLETED", "ASN_RESPONDED", "ASN_DIRECT_SENT")), DeliveryRequest.status),
                (DeliveryRequest.request_type == "PRIVATE", _private_status_expression()),
                else_=_booking_status_expression(cte_name=booking_cte_name))


def apply_request_status_filter(stmt, status, *, effective=None, stored=None):
    from .models import DeliveryRequest, DELIVERY_REQUEST_TERMINAL_STATUSES
    value = str(status or "").strip().upper()
    if not value or value == "ALL":
        return stmt
    if effective is None:
        effective = lifecycle_status_expression()
    if value in {"HOME_PENDING", "ACTION_REQUIRED"}:
        return stmt.where(~effective.in_(tuple((DELIVERY_REQUEST_TERMINAL_STATUSES - {'REVIEW'}) | {"DELIVERED", "RETURNED", "PARTIALLY_RETURNED"})))
    if value == "COMPLETED":  # retained bookmarks target the visible Delivered lifecycle
        value = "DELIVERED"
    if value == "AWAITING_DELIVERY":
        return stmt.where(effective.in_(("AWAITING_DELIVERY", "PARTIALLY_DELIVERED")))
    if value in {"DELIVERED", "PARTIALLY_DELIVERED", "RETURNED", "PARTIALLY_RETURNED", "CANCELLED"}:
        return stmt.where(effective == value)
    # Approval filters remain useful, while a finished delivery cannot leak into
    # the Accepted / pending workflow list under its historical approval status.
    raw = DeliveryRequest.status if stored is None else stored
    return stmt.where(raw == value, ~effective.in_(("DELIVERED", "RETURNED", "PARTIALLY_RETURNED", "CANCELLED")))
