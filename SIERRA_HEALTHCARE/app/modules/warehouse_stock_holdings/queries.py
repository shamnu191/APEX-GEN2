"""Pre-aggregated Holding balances. Never join raw reservation ledgers together."""
from sqlalchemy import case, func, select
from SIERRA_HEALTHCARE.app.extensions import db
from .models import (
    ACTIVE_STATUSES, WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line,
    WarehouseStockHoldingPosition as Position, WarehouseHoldingAction as Action,
    WarehouseHoldingActionLine as ActionLine,
)


def warehouse_held_by_allocation_subquery(name="warehouse_held_by_allocation"):
    # Reads only the recovered 0090 tables. This is the one canonical quantity
    # deducted by Inventory; release history is NOT subtracted again.
    return (select(Position.inventory_allocation_id.label("allocation_id"),
                   func.sum(Position.allocated_qty).label("warehouse_held_qty"))
            .join(Line, Line.id == Position.holding_line_id)
            .join(Holding, Holding.id == Line.holding_id)
            .where(Holding.status.in_(ACTIVE_STATUSES), Position.allocated_qty > 0)
            .group_by(Position.inventory_allocation_id).subquery(name))


def line_balances_subquery(name="whh_line_balances", holding_id=None):
    events = (select(ActionLine.holding_line_id.label("line_id"),
                     func.sum(case((Action.kind == "RELEASE", ActionLine.quantity), else_=0)).label("released"),
                     func.sum(case((Action.kind == "CANCEL", ActionLine.quantity), else_=0)).label("cancelled"))
              .join(Action, Action.id == ActionLine.action_id))
    if holding_id is not None:
        events = events.where(Action.holding_id == int(holding_id))
    events = events.group_by(ActionLine.holding_line_id).subquery(f"{name}_events")
    positions = select(Position.holding_line_id.label("line_id"), func.sum(Position.allocated_qty).label("qty"))
    if holding_id is not None:
        positions = positions.join(Line, Line.id == Position.holding_line_id).where(Line.holding_id == int(holding_id))
    positions = positions.group_by(Position.holding_line_id).subquery(f"{name}_positions")
    released = func.coalesce(events.c.released, 0)
    recorded_cancelled = func.coalesce(events.c.cancelled, 0)
    # Original Version A cancellations predate normalized action history. Explain
    # that historic remainder without updating/backfilling any business row.
    cancelled = case(((Holding.status == "CANCELLED") & (recorded_cancelled == 0),
                      Line.held_qty - Line.transferred_qty - released), else_=recorded_cancelled)
    remaining = case((Holding.status.in_(ACTIVE_STATUSES), func.coalesce(positions.c.qty, 0)), else_=0)
    stmt = (select(Line.id.label("line_id"), Line.holding_id, Line.item_id,
                   Line.held_qty.label("original"), Line.transferred_qty.label("transferred"),
                   released.label("released"), cancelled.label("cancelled"), remaining.label("remaining"),
                   ((Holding.status == "CANCELLED") & (recorded_cancelled == 0)).label("legacy_cancellation"))
            .join(Holding, Holding.id == Line.holding_id)
            .outerjoin(events, events.c.line_id == Line.id)
            .outerjoin(positions, positions.c.line_id == Line.id))
    if holding_id is not None:
        stmt = stmt.where(Line.holding_id == int(holding_id))
    return stmt.subquery(name)


def holding_totals_subquery(name="whh_totals"):
    lines = line_balances_subquery(f"{name}_lines")
    totals = (select(lines.c.holding_id,
                     func.count(func.distinct(lines.c.item_id)).label("total_items"),
                     *[func.sum(lines.c[k]).label(k) for k in ("original", "released", "transferred", "cancelled", "remaining")])
              .group_by(lines.c.holding_id).subquery(f"{name}_quantities"))
    c = totals.c
    status = case(
        ((c.remaining > 0) & (c.released > 0) & (c.transferred > 0), "PARTIALLY COMPLETED"),
        ((c.remaining > 0) & (c.released > 0), "PARTIALLY RELEASED"),
        ((c.remaining > 0) & (c.transferred > 0), "PARTIALLY TRANSFERRED"),
        (c.remaining > 0, "ACTIVE"), (c.cancelled > 0, "CANCELLED"),
        (c.transferred == c.original, "TRANSFERRED OUT"),
        (c.released == c.original, "RELEASED"), else_="COMPLETED",
    )
    return select(*c, status.label("effective_status")).subquery(name)


def current_line_balances(holding_id):
    sub = line_balances_subquery(holding_id=holding_id)
    return {int(r["line_id"]): dict(r) for r in db.session.execute(select(*sub.c)).mappings()}
