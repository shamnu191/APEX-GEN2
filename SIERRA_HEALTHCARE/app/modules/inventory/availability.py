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


def available_by_item_statement(item_ids=None, *, item_id_query=None, exclude_offer_id=None):
    # Exactly the same expiry/SFDA/flag/reservation and source eligibility rules
    # as the canonical Transfer Out / Delivery Request stock picker. Includes
    # usable UNALLOCATED positions, never inbound procurement or pending receipts.
    from SIERRA_HEALTHCARE.app.modules.transfer_out.queries import _active_source_statement
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
    if item_ids is not None:
        item_ids = sorted({int(i) for i in item_ids if i is not None})
    scoped_items=item_ids if item_ids is not None else item_id_query
    base = _active_source_statement(today=business_today(), exclude_offer_id=exclude_offer_id,item_ids=scoped_items)
    if item_ids is not None:
        base = base.where(InventoryReceipt.item_id.in_(item_ids))
    if item_id_query is not None:
        base=base.where(InventoryReceipt.item_id.in_(item_id_query))
    source = base.subquery('eligible_order_stock')
    stmt = select(source.c.item_id, func.sum(source.c.available_qty).label('available_qty')).group_by(source.c.item_id)
    if item_ids is not None:
        stmt = stmt.where(source.c.item_id.in_(sorted({int(i) for i in item_ids if i is not None})))
    return stmt


def attach_stock_availability(lines):
    from sqlalchemy import inspect
    from sqlalchemy.orm.attributes import set_committed_value
    rows = list(lines)
    ids = {row.item_id for row in rows if row.item_id is not None}
    quantities = {int(r.item_id): int(r.available_qty) for r in db.session.execute(available_by_item_statement(ids))} if ids else {}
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
