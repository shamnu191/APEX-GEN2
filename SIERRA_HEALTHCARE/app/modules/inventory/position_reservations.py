"""Canonical reservation-link maintenance for *physical* Inventory location moves.

A Booking or DR Hold is not a physical deduction. When the exact source stock
position moves, update/split its active reservation children within the SAME
SQLAlchemy transaction as the InventoryReceiptLocation change. Parent bookings
and offers, quantities, reference IDs, and their historical records remain.

All queries batch by source/destination allocation BIGINT IDs; no per-reservation
SQL query is issued. Caller holds the Inventory lot/location locks and owns commit.
"""
from __future__ import annotations

from sqlalchemy import select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBatchAllocation, OperationsBatchAllocationLine
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine,
    OFFER_ACTIVE_ALLOCATION_STATUSES, active_offer_stock_predicate,
)


class PositionReservationError(ValueError):
    """Physical stock/reservation state must be reconciled before moving."""


def locked_active_position_reservations(allocation_ids) -> tuple[list, list]:
    """Lock active Booking + Hold position links with one query per model.

    Joins enforce the same ACTIVE parent states used by canonical Inventory
    availability (the parent source of truth), without inventing statuses.
    """
    ids = tuple(sorted({int(value) for value in allocation_ids}))
    if not ids:
        return [], []
    booked = list(db.session.execute(
        select(OperationsBatchAllocationLine)
        .join(OperationsBatchAllocation, OperationsBatchAllocation.id == OperationsBatchAllocationLine.allocation_id)
        .where(
            OperationsBatchAllocation.status == "ACTIVE",
            OperationsBatchAllocationLine.inventory_allocation_id.in_(ids),
        )
        .order_by(OperationsBatchAllocationLine.inventory_allocation_id, OperationsBatchAllocationLine.id)
        .with_for_update(of=OperationsBatchAllocationLine)
    ).scalars())
    held = list(db.session.execute(
        select(DeliveryRequestOfferAllocationLine)
        .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == DeliveryRequestOfferAllocationLine.offer_line_id)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .where(
            active_offer_stock_predicate(),
            DeliveryRequestOfferAllocationLine.inventory_allocation_id.in_(ids),
        )
        .order_by(DeliveryRequestOfferAllocationLine.inventory_allocation_id, DeliveryRequestOfferAllocationLine.id)
        .with_for_update(of=DeliveryRequestOfferAllocationLine)
    ).scalars())
    return booked, held


def _active_lines(source_id: int, destination_id: int | None = None):
    # Existing full-position relocation also uses the same batched lock reader.
    return locked_active_position_reservations(
        [source_id] if destination_id is None else [source_id, destination_id]
    )


def _positive(value) -> int:
    return int(value or 0)


def move_active_position_reservations(
    *, source: InventoryReceiptLocation, destination: InventoryReceiptLocation,
    move_qty: int, source_on_hand: int,
    locked_rows: tuple[list, list] | None = None,
) -> dict[str, int]:
    """Move/split active position commitments within an ongoing physical move.

    Stock quantity is changed separately by the caller. Reserving the moved
    position first (to the extent of move capacity) ensures that the residual
    source commitments always fit inside the remaining physical source stock.
    All active Booking/Hold quantities before == after, including merges.
    """
    qty, on_hand = int(move_qty), int(source_on_hand)
    if qty <= 0 or on_hand < qty or int(source.id) == int(destination.id):
        raise PositionReservationError("Physical movement quantity or stock position is invalid.")
    if int(source.receipt_id) != int(destination.receipt_id):
        raise PositionReservationError("Reservations cannot be moved between different Inventory receipts.")
    booked, held = locked_rows if locked_rows is not None else _active_lines(int(source.id), int(destination.id))
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.reservations import locked_positions
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHoldingPosition
    warehouse_held = locked_positions([int(source.id), int(destination.id)])
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.direct_models import locked_positions as direct_positions, DirectAllocationPosition
    direct = direct_positions([int(source.id), int(destination.id)])
    families = (
        (direct, DirectAllocationPosition, "line_id", "direct"),
        (booked, OperationsBatchAllocationLine, "allocation_id", "booked"),
        (held, DeliveryRequestOfferAllocationLine, "offer_line_id", "on_hold"),
        (warehouse_held, WarehouseStockHoldingPosition, "holding_line_id", "warehouse_held"),
    )
    source_total = sum(_positive(row.allocated_qty) for rows, _, _, _ in families
                       for row in rows if int(row.inventory_allocation_id) == int(source.id))
    if source_total > on_hand:
        raise PositionReservationError(
            "Active stock reservations exceed physical source On Hand; movement stopped to protect commitments."
        )
    capacity = qty
    moved = {"booked": 0, "on_hold": 0, "warehouse_held": 0, "direct": 0}
    for rows, model, key, label in families:
        dest_by_parent = {
            int(getattr(row, key)): row
            for row in rows if int(row.inventory_allocation_id) == int(destination.id)
        }
        for line in rows:
            if int(line.inventory_allocation_id) != int(source.id) or capacity <= 0:
                continue
            original = _positive(line.allocated_qty)
            if original == 0 and label in {"warehouse_held", "direct"}:
                continue  # Keep zero positions for durable release history / safe merges.
            if original <= 0:
                raise PositionReservationError("A linked stock reservation has an invalid quantity.")
            transferring = min(capacity, original)
            other = dest_by_parent.get(int(getattr(line, key)))
            if transferring == original and other is None:
                # Preserve this active child identity whenever a merge is not needed.
                line.inventory_allocation_id = int(destination.id)
                line.location_id = int(destination.location_id)
                dest_by_parent[int(getattr(line, key))] = line
            else:
                if transferring == original:
                    # DB unique(parent, inventory_allocation_id) requires merge.
                    if label in {"warehouse_held", "direct"}:
                        line.allocated_qty = 0  # Action history has a RESTRICT FK to this position.
                    else:
                        db.session.delete(line)
                else:
                    line.allocated_qty = original - transferring
                if other is not None:
                    other.allocated_qty = _positive(other.allocated_qty) + transferring
                else:
                    new_line = model(
                        **{key: int(getattr(line, key))},
                        inventory_receipt_id=int(source.receipt_id),
                        inventory_allocation_id=int(destination.id),
                        location_id=int(destination.location_id),
                        allocated_qty=transferring,
                    )
                    db.session.add(new_line)
                    dest_by_parent[int(getattr(line, key))] = new_line
            moved[label] += transferring
            capacity -= transferring
    # After shifting at most move_qty worth of commitments, remaining active
    # source reservations cannot exceed remaining physical source stock.
    if source_total - sum(moved.values()) > on_hand - qty:
        raise PositionReservationError("Reservation split cannot fit the remaining physical source On Hand.")
    db.session.flush()
    return moved


def relabel_active_position_reservations(*, source: InventoryReceiptLocation, destination_location_id: int) -> dict[str, int]:
    """Full-position relocation: keep exact stock allocation FK, change active Location FK.

    Historic released/consumed commitment rows retain their historical Location.
    The caller changes source.location_id in the same transaction.
    """
    booked, held = _active_lines(int(source.id))
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.reservations import locked_positions
    warehouse_held = [p for p in locked_positions([int(source.id)]) if int(p.allocated_qty) > 0]
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.direct_models import locked_positions as direct_positions
    direct = direct_positions([int(source.id)])
    for row in [*booked, *held, *warehouse_held, *direct]:
        row.location_id = int(destination_location_id)
    db.session.flush()
    return {"booked": sum(_positive(row.allocated_qty) for row in booked),
            "on_hold": sum(_positive(row.allocated_qty) for row in held)}
