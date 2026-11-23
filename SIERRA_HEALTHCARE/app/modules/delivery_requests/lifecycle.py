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


def request_status_options(*, warehouse=False):
    from .models import DELIVERY_REQUEST_STATUS_LABELS
    options = {code: label for code, label in DELIVERY_REQUEST_STATUS_LABELS.items() if code != "COMPLETED"}
    options.update({code: _STATUS[code][0] for code in (
        "AWAITING_DELIVERY", "PARTIALLY_DELIVERED", "DELIVERED", "PARTIALLY_RETURNED", "RETURNED")})
    return options


def _booking_code(booking):
    raw = str(getattr(booking, "status", "") or "")
    if raw != "DELIVERED":
        return raw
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
    return "RETURNED" if returned >= total else "PARTIALLY_RETURNED" if returned else "DELIVERED"


def booking_lifecycle(booking):
    return delivery_status_presentation(_booking_code(booking))


def aggregate_booking_code(bookings):
    codes = [_booking_code(row) for row in bookings]
    if not codes:
        return None
    values = set(codes)
    if "FULFILLMENT_REVIEW" in values:
        return "FULFILLMENT_REVIEW"
    if any(value not in {"AWAITING_DELIVERY", "DELIVERED", "RETURNED", "PARTIALLY_RETURNED", "CANCELLED"} for value in values):
        return next(value for value in codes if value not in {"AWAITING_DELIVERY", "DELIVERED", "RETURNED", "PARTIALLY_RETURNED", "CANCELLED"})
    if len(values) == 1:
        return codes[0]
    physically_moved = bool(values & {"DELIVERED", "RETURNED", "PARTIALLY_RETURNED"})
    if "AWAITING_DELIVERY" in values:
        return "PARTIALLY_DELIVERED" if physically_moved else "AWAITING_DELIVERY"
    if "CANCELLED" in values:
        return "PARTIALLY_DELIVERED" if physically_moved else "CANCELLED"
    return "PARTIALLY_RETURNED" if values & {"RETURNED", "PARTIALLY_RETURNED"} else "DELIVERED"


def _private_code(parent, transfers):
    transfers = [t for t in transfers if t.status == "Confirmed" and t.source_type == "Other"
                 and int(t.source_record_id or 0) == int(parent.id) and t.external_reference == parent.request_ref]
    if not transfers:
        return None
    expected, actual = defaultdict(int), defaultdict(int)
    for line in getattr(getattr(parent, "offer", None), "lines", ()):
        if getattr(line, "disposition", None) == "UNABLE_TO_SUPPLY":
            continue
        for allocation in getattr(line, "allocation_lines", ()):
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
    return "RETURNED" if total and returned >= total else "PARTIALLY_RETURNED" if returned else "DELIVERED"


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
            code = aggregate_booking_code(children) or raw
    if raw == "CANCELLED":
        code = "CANCELLED"
    result = delivery_status_presentation(code)
    result.update(request_status=raw, request_status_label=(getattr(parent, "warehouse_status_label", raw) if warehouse else getattr(parent, "status_label", raw)))
    return result


def booking_lifecycle_expression():
    """SQL presentation/filter state for a standalone canonical Booking."""
    from ..operations.models import OperationsBooking
    from ..operations.booking_queries import (
        _effective_transfer_id_expr, _effective_physical_qty_expr, _effective_returned_qty_expr,
    )
    from ..transfer_out.models import TransferOut, TransferOutLine
    transfer_id = _effective_transfer_id_expr()
    confirmed = exists(select(1).select_from(TransferOut).where(
        TransferOut.id == transfer_id, TransferOut.status == "Confirmed")).correlate(OperationsBooking)
    quantity = select(func.coalesce(func.sum(TransferOutLine.quantity), 0)).where(
        TransferOutLine.transfer_out_id == transfer_id).correlate(OperationsBooking).scalar_subquery()
    returned = _effective_returned_qty_expr()
    valid = and_(confirmed, quantity > 0, quantity == _effective_physical_qty_expr())
    return case((OperationsBooking.status != "DELIVERED", OperationsBooking.status),
                (~func.coalesce(valid, False), "FULFILLMENT_REVIEW"),
                (returned >= quantity, "RETURNED"),
                (returned > 0, "PARTIALLY_RETURNED"), else_="DELIVERED")


def _booking_status_rows():
    from .models import DeliveryRequestLine
    from ..operations.models import OperationsBooking, OperationsBookingHeader
    from ..transfer_out.models import TransferOut, TransferOutLine, TransferOutReturn, TransferOutReturnLine
    b = OperationsBooking.__table__.alias("lifecycle_booking")
    owner = OperationsBooking.__table__.alias("lifecycle_owner")
    h = OperationsBookingHeader.__table__.alias("lifecycle_header")
    line = DeliveryRequestLine.__table__.alias("lifecycle_source")
    transfer = TransferOut.__table__.alias("lifecycle_transfer")
    totals = select(TransferOutLine.transfer_out_id.label("transfer_id"), func.sum(TransferOutLine.quantity).label("quantity")).group_by(TransferOutLine.transfer_out_id).subquery("lifecycle_transfer_qty")
    returns = select(TransferOutReturn.transfer_out_id.label("transfer_id"), func.sum(TransferOutReturnLine.return_qty).label("quantity")).join(TransferOutReturnLine, TransferOutReturnLine.return_id == TransferOutReturn.id).where(TransferOutReturn.status == "Confirmed").group_by(TransferOutReturn.transfer_out_id).subquery("lifecycle_return_qty")
    returned = func.coalesce(returns.c.quantity, 0)
    physical = func.coalesce(owner.c.actual_fulfillment_qty, b.c.actual_fulfillment_qty, b.c.booked_qty)
    valid = and_(transfer.c.status == "Confirmed", func.coalesce(totals.c.quantity, 0) > 0, totals.c.quantity == physical)
    code = case((b.c.status != "DELIVERED", b.c.status),
                (~func.coalesce(valid, False), "FULFILLMENT_REVIEW"),
                (returned >= totals.c.quantity, "RETURNED"),
                (returned > 0, "PARTIALLY_RETURNED"), else_="DELIVERED")
    return select(func.coalesce(h.c.source_delivery_request_id, line.c.delivery_request_id).label("request_id"), code.label("code")).select_from(b).outerjoin(h, h.c.id == b.c.booking_header_id).outerjoin(line, line.c.id == b.c.source_delivery_request_line_id).outerjoin(owner, owner.c.id == b.c.fulfillment_owner_booking_id).outerjoin(transfer, transfer.c.id == func.coalesce(b.c.transfer_out_id, owner.c.transfer_out_id)).outerjoin(totals, totals.c.transfer_id == transfer.c.id).outerjoin(returns, returns.c.transfer_id == transfer.c.id).subquery("lifecycle_booking_states")


def _booking_status_expression():
    from .models import DeliveryRequest
    rows = _booking_status_rows()
    def count_code(*codes):
        return func.coalesce(func.sum(case((rows.c.code.in_(codes), 1), else_=0)), 0)
    total = func.count(rows.c.code)
    moved = count_code("DELIVERED", "RETURNED", "PARTIALLY_RETURNED")
    pending, cancelled = count_code("AWAITING_DELIVERY"), count_code("CANCELLED")
    unknown = func.min(case((~rows.c.code.in_(("AWAITING_DELIVERY", "DELIVERED", "RETURNED", "PARTIALLY_RETURNED", "CANCELLED", "FULFILLMENT_REVIEW")), rows.c.code), else_=None))
    code = case((total == 0, DeliveryRequest.status),
                (count_code("FULFILLMENT_REVIEW") > 0, "FULFILLMENT_REVIEW"),
                (unknown.is_not(None), unknown),
                (and_(pending > 0, moved > 0), "PARTIALLY_DELIVERED"),
                (pending > 0, "AWAITING_DELIVERY"),
                (and_(cancelled > 0, moved > 0), "PARTIALLY_DELIVERED"),
                (cancelled > 0, "CANCELLED"),
                (count_code("RETURNED") == total, "RETURNED"),
                (count_code("RETURNED", "PARTIALLY_RETURNED") > 0, "PARTIALLY_RETURNED"),
                else_="DELIVERED")
    return select(code).select_from(rows).where(rows.c.request_id == DeliveryRequest.id).correlate(DeliveryRequest).scalar_subquery()


def _private_status_expression():
    from .models import DeliveryRequest, DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine
    from ..transfer_out.models import TransferOut, TransferOutLine, TransferOutReturn, TransferOutReturnLine
    expected = select(DeliveryRequestOffer.delivery_request_id.label("request_id"), DeliveryRequestOfferAllocationLine.inventory_allocation_id.label("allocation_id"), func.sum(DeliveryRequestOfferAllocationLine.allocated_qty).label("quantity")).join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.offer_id == DeliveryRequestOffer.id).join(DeliveryRequestOfferAllocationLine, DeliveryRequestOfferAllocationLine.offer_line_id == DeliveryRequestOfferLine.id).where(DeliveryRequestOfferLine.disposition == "STOCK_PROPOSED").group_by(DeliveryRequestOffer.delivery_request_id, DeliveryRequestOfferAllocationLine.inventory_allocation_id).subquery("lifecycle_private_expected")
    actual = select(TransferOut.source_record_id.label("request_id"), TransferOut.external_reference.label("reference"), TransferOutLine.inventory_receipt_location_id.label("allocation_id"), func.sum(TransferOutLine.quantity).label("quantity")).join(TransferOutLine, TransferOutLine.transfer_out_id == TransferOut.id).where(TransferOut.source_type == "Other", TransferOut.status == "Confirmed").group_by(TransferOut.source_record_id, TransferOut.external_reference, TransferOutLine.inventory_receipt_location_id).subquery("lifecycle_private_actual")
    same = and_(actual.c.request_id == expected.c.request_id, actual.c.reference == DeliveryRequest.request_ref, actual.c.allocation_id == expected.c.allocation_id)
    has_actual = exists(select(1).select_from(actual).where(actual.c.request_id == DeliveryRequest.id, actual.c.reference == DeliveryRequest.request_ref)).correlate(DeliveryRequest)
    missing = exists(select(1).select_from(expected.outerjoin(actual, same)).where(expected.c.request_id == DeliveryRequest.id, func.coalesce(actual.c.quantity, 0) < expected.c.quantity)).correlate(DeliveryRequest)
    extra = exists(select(1).select_from(actual.outerjoin(expected, and_(actual.c.request_id == expected.c.request_id, actual.c.allocation_id == expected.c.allocation_id))).where(actual.c.request_id == DeliveryRequest.id, actual.c.reference == DeliveryRequest.request_ref, or_(expected.c.quantity.is_(None), actual.c.quantity > expected.c.quantity))).correlate(DeliveryRequest)
    total = select(func.coalesce(func.sum(actual.c.quantity), 0)).where(actual.c.request_id == DeliveryRequest.id, actual.c.reference == DeliveryRequest.request_ref).correlate(DeliveryRequest).scalar_subquery()
    returned = select(func.coalesce(func.sum(TransferOutReturnLine.return_qty), 0)).join(TransferOutReturn, TransferOutReturn.id == TransferOutReturnLine.return_id).join(TransferOut, TransferOut.id == TransferOutReturn.transfer_out_id).where(TransferOut.source_type == "Other", TransferOut.status == "Confirmed", TransferOutReturn.status == "Confirmed", TransferOut.source_record_id == DeliveryRequest.id, TransferOut.external_reference == DeliveryRequest.request_ref).correlate(DeliveryRequest).scalar_subquery()
    return case((~has_actual, DeliveryRequest.status), (extra, "FULFILLMENT_REVIEW"),
                (missing, "PARTIALLY_DELIVERED"), (and_(total > 0, returned >= total), "RETURNED"),
                (returned > 0, "PARTIALLY_RETURNED"), else_="DELIVERED")


def lifecycle_status_expression():
    """SQL equivalent of delivery_lifecycle; usable before pagination/facets."""
    from .models import DeliveryRequest
    return case((~DeliveryRequest.status.in_(("ACCEPTED", "COMPLETED")), DeliveryRequest.status),
                (DeliveryRequest.request_type == "PRIVATE", _private_status_expression()),
                else_=_booking_status_expression())


def apply_request_status_filter(stmt, status):
    from .models import DeliveryRequest, DELIVERY_REQUEST_TERMINAL_STATUSES
    value = str(status or "").strip().upper()
    if not value or value == "ALL":
        return stmt
    effective = lifecycle_status_expression()
    if value in {"HOME_PENDING", "ACTION_REQUIRED"}:
        return stmt.where(~effective.in_(tuple(DELIVERY_REQUEST_TERMINAL_STATUSES | {"DELIVERED", "RETURNED", "PARTIALLY_RETURNED"})))
    if value == "COMPLETED":  # retained bookmarks target the visible Delivered lifecycle
        value = "DELIVERED"
    if value == "AWAITING_DELIVERY":
        return stmt.where(effective.in_(("AWAITING_DELIVERY", "PARTIALLY_DELIVERED")))
    if value in {"DELIVERED", "PARTIALLY_DELIVERED", "RETURNED", "PARTIALLY_RETURNED", "CANCELLED"}:
        return stmt.where(effective == value)
    # Approval filters remain useful, while a finished delivery cannot leak into
    # the Accepted / pending workflow list under its historical approval status.
    return stmt.where(DeliveryRequest.status == value, ~effective.in_(("DELIVERED", "RETURNED", "PARTIALLY_RETURNED", "CANCELLED")))
