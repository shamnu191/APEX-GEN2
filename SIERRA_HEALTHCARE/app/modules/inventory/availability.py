"""Read-only shared stock coverage. Viewing orders never reserves inventory."""
from dataclasses import dataclass
from sqlalchemy import func, select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today

@dataclass(frozen=True)
class StockCoverage:
    available: int
    ordered: int
    status: str
    label: str
    tone: str


def stock_coverage(available, ordered_quantity, *, stock_required=True) -> StockCoverage:
    """Status-only coverage of the canonical open requirement; no reservation."""
    available = max(0, int(available or 0))
    ordered = int(ordered_quantity or 0) if stock_required else 0
    if ordered <= 0:
        key, label, tone = 'FULFILLED', 'Fulfilled / No Open Requirement', 'neutral'
    elif available >= ordered:
        key, label, tone = 'FULL', 'Available', 'success'
    elif available * 4 >= ordered:
        key, label, tone = 'PARTIAL', 'Partially Available', 'warning'
    elif available > 0:
        key, label, tone = 'INSUFFICIENT', 'Insufficient Stock', 'warning'
    else:
        key, label, tone = 'NONE', 'Stock Unavailable', 'neutral'
    return StockCoverage(available, ordered, key, label, tone)


def available_by_item_statement(item_ids=None, *, item_id_query=None, exclude_offer_id=None, user=None, access_criteria=None):
    """One projected balance per requested ID, never one per PO/receipt pair."""
    from apex_runtime.sql_cte import materialized_cte
    from ..transfer_out.queries import _active_source_statement
    from ..items.stock_match import pairs, receipt_compatible
    from ..items.models import Item
    from .models import InventoryReceipt
    from .product_scope import item_scope, mapping, warehouse_scope

    if access_criteria is None:
        access_criteria = (warehouse_scope(user), item_scope(user))
    scope = item_id_query
    if item_ids is not None:
        scope = sorted({int(i) for i in item_ids if i is not None})
        if item_id_query is not None:
            scope = select(Item.id).where(Item.id.in_(scope), Item.id.in_(item_id_query))
    if scope is not None:
        links = materialized_cte(pairs(scope).cte())
        source_ids = select(links.c.source_id)
    else:
        # Global filters and sorts aggregate by group, avoiding a Cartesian
        # expansion of every alias for high-cardinality catalogues.
        links = mapping()
        source_ids = None
    base = _active_source_statement(today=business_today(),
        exclude_offer_id=exclude_offer_id, item_ids=source_ids).where(
            *access_criteria, receipt_compatible(InventoryReceipt, Item))
    source = base.with_only_columns(base.selected_columns.item_id,
        base.selected_columns.available_qty, maintain_column_froms=True).subquery()
    physical = (select(source.c.item_id,func.sum(source.c.available_qty).label('available_qty'))
        .group_by(source.c.item_id).subquery())
    if scope is not None:
        return (select(links.c.item_id,func.sum(physical.c.available_qty).label('available_qty'))
            .select_from(links).join(physical,physical.c.item_id==links.c.source_id)
            .group_by(links.c.item_id))
    totals = (select(links.c.pool_id,func.sum(physical.c.available_qty).label('available_qty'))
        .select_from(links).join(physical, physical.c.item_id==links.c.item_id)
        .group_by(links.c.pool_id).subquery())
    return select(links.c.item_id, totals.c.available_qty).join_from(
        links, totals, links.c.pool_id == totals.c.pool_id)


def attach_stock_availability(lines, *, access_criteria=None):
    from sqlalchemy import inspect
    from sqlalchemy.orm.attributes import set_committed_value
    rows = list(lines)
    ids = {row.item_id for row in rows if row.item_id is not None}
    quantities = {int(r.item_id): int(r.available_qty) for r in db.session.execute(available_by_item_statement(ids, access_criteria=access_criteria))} if ids else {}
    for row in rows:
        quantity = quantities.get(row.item_id, 0)
        state = inspect(row, raiseerr=False)
        if state is not None and "stock_availability_qty" in state.mapper.attrs:
            # This is a read-only query expression, not a business write.
            # Ordinary assignment marks the line dirty; the next autoflush
            # then expires the other hydrated Invoice/Booking/Hold totals.
            set_committed_value(row, "stock_availability_qty", quantity)
        else:
            row.stock_availability_qty = quantity
        from SIERRA_HEALTHCARE.app.modules.operations.columns import line_value
        row.stock_coverage = line_stock_coverage(row, line_value(row, 'remaining'))
    return rows


def line_stock_coverage(line, remaining):
    if line.is_cancelled:
        return StockCoverage(int(getattr(line, "stock_availability_qty", 0) or 0), int(remaining or 0), "CANCELLED", "Cancelled", "neutral")
    if line.order.is_closed:
        return StockCoverage(int(getattr(line, "stock_availability_qty", 0) or 0), int(remaining or 0), "CLOSED", "Closed", "neutral")
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import is_delivery_cost_operations_line
    required = bool(line.item_id and line.line_type == 'NORMAL' and not is_delivery_cost_operations_line(line))
    return stock_coverage(getattr(line, 'stock_availability_qty', 0), remaining, stock_required=required)
