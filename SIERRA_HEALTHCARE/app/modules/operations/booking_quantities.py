from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import case, func

from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine


class OperationsQuantityError(ValueError):
    pass


@dataclass(frozen=True)
class OperationsQuantitySnapshot:
    quantity: int
    on_hold: int
    booked: int
    delivered: int
    remaining: int


def _whole(value) -> int:
    return max(0, int(value or 0))




def canonical_remaining_expression():
    """PostgreSQL expression matching :func:`canonical_quantities` Remaining.

    Persisted ``remaining`` is a legacy synchronized workflow cache, not the
    authoritative Sales Orders source. Delivered is intentionally not
    subtracted; ACTIVE Invoice Quantity is supplied by the normalized tracking layer.
    """
    return func.greatest(
        0,
        func.coalesce(OperationsOrderLine.quantity, 0)
        - func.coalesce(OperationsOrderLine.on_hold, 0)
        - func.coalesce(OperationsOrderLine.booked, 0)
        - func.coalesce(OperationsOrderLine.opening_delivered_qty, 0)
        + func.coalesce(OperationsOrderLine.historical_remaining_adjustment, 0)
        + func.coalesce(OperationsOrderLine.opening_invoiced_overlap_qty, 0),
    )

def canonical_quantities(line: OperationsOrderLine) -> OperationsQuantitySnapshot:
    quantity = _whole(line.quantity)
    on_hold = _whole(line.on_hold)
    booked = _whole(line.booked)
    delivered = _whole(line.delivered)
    # Legacy synchronized workflow balance deliberately excludes Delivered.
    # The authoritative Sales Orders Remaining also subtracts ACTIVE Invoice
    # Qty through the normalized tracking aggregate service.
    remaining = quantity - on_hold - booked - _whole(getattr(line, "opening_delivered_qty", 0)) + int(getattr(line, "historical_remaining_adjustment", 0) or 0) + int(getattr(line, "opening_invoiced_overlap_qty", 0) or 0)
    return OperationsQuantitySnapshot(
        quantity=quantity,
        on_hold=on_hold,
        booked=booked,
        delivered=delivered,
        remaining=max(0, remaining),
    )


def sync_operations_quantities(line: OperationsOrderLine, *, validate: bool = True) -> OperationsQuantitySnapshot:
    snap = canonical_quantities(line)
    if validate and (snap.on_hold + snap.booked) > snap.quantity:
        raise OperationsQuantityError(
            "Active Booked + On Hold quantities exceed the ordered Quantity. Reduce active bookings/holds before lowering the order Quantity."
        )
    line.on_hold = snap.on_hold
    line.booked = snap.booked
    line.delivered = snap.delivered
    line.remaining = snap.remaining
    return snap


def apply_booking(line: OperationsOrderLine, qty: int) -> OperationsQuantitySnapshot:
    qty = int(qty)
    if qty <= 0:
        raise OperationsQuantityError("Book Quantity must be greater than zero.")
    snap = canonical_quantities(line)
    if qty > snap.remaining:
        raise OperationsQuantityError(f"Booked Quantity cannot exceed the current Available to Book Quantity of {snap.remaining:,}.")
    line.booked = snap.booked + qty
    return sync_operations_quantities(line)


def release_booking(line: OperationsOrderLine, qty: int) -> OperationsQuantitySnapshot:
    qty = int(qty)
    snap = canonical_quantities(line)
    if qty <= 0 or qty > snap.booked:
        raise OperationsQuantityError("The booking quantity no longer matches the Operations Booked Quantity. Refresh and try again.")
    line.booked = snap.booked - qty
    return sync_operations_quantities(line)


def deliver_booking(line: OperationsOrderLine, qty: int) -> OperationsQuantitySnapshot:
    qty = int(qty)
    snap = canonical_quantities(line)
    if qty <= 0 or qty > snap.booked:
        raise OperationsQuantityError("The booking quantity no longer matches the Operations Booked Quantity. Refresh and try again.")
    line.booked = snap.booked - qty
    line.delivered = snap.delivered + qty
    return sync_operations_quantities(line)


def quantity_totals(line: OperationsOrderLine) -> dict[str, Decimal]:
    price = Decimal(line.price_w_vat or 0)
    snap = canonical_quantities(line)
    q = Decimal("0.001")
    return {
        "total_price_booked": (price * snap.booked).quantize(q),
        "total_price_delivered": (price * snap.delivered).quantize(q),
        "total_price_remaining": (price * snap.remaining).quantize(q),
    }
