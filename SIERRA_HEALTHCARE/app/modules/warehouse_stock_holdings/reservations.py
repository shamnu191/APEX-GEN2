"""Minimal adapter for the existing physical-position reservation mover.

Callers already hold canonical Inventory position locks. No receipt, movement,
quantity posting or Holding consumption is performed here.
"""
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from .models import ACTIVE_STATUSES, WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line, WarehouseStockHoldingPosition as Position


def locked_positions(allocation_ids):
    ids = tuple(sorted({int(value) for value in allocation_ids}))
    if not ids:
        return []
    # Include zero destination rows so merging reuses its unique FK identity;
    # historical action rows continue to refer to the original position.
    return list(db.session.scalars(select(Position)
        .join(Line, Line.id == Position.holding_line_id)
        .join(Holding, Holding.id == Line.holding_id)
        .where(Holding.status.in_(ACTIVE_STATUSES), Holding.reservation_mode != 'BOOKED', Position.inventory_allocation_id.in_(ids))
        .order_by(Position.inventory_allocation_id, Position.id)
        .with_for_update(of=Position).execution_options(populate_existing=True)))
