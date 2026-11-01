"""Read-only shared stock coverage. Viewing orders never reserves inventory."""
from dataclasses import dataclass
from sqlalchemy import func, select
from app.extensions import db
from app.core.timezone import business_today

@dataclass(frozen=True)
class StockCoverage:
    available: int
    ordered: int
    status: str
    label: str
    tone: str


def stock_coverage(available, ordered_quantity) -> StockCoverage:
    """Sales PO stock coverage, independent of remaining/fulfillment quantity.

    This display-only comparison neither distributes nor reserves shared stock.
    Quantities are canonical BIGINT values; integer multiplication keeps the
    exact 25% boundary without rounding. Zero/unknown orders never qualify.
    """
    available = max(0, int(available or 0))
    ordered = int(ordered_quantity or 0)
    if ordered <= 0:
        key, label, tone = 'NONE', '—', 'neutral'
    elif available >= ordered:
        key, label, tone = 'FULL', 'Available', 'success'
    elif available * 4 >= ordered:
        key, label, tone = 'PARTIAL', 'Partially Available', 'warning'
    else:
        key, label, tone = 'NONE', '—', 'neutral'
    return StockCoverage(available, ordered, key, label, tone)


def available_by_item_statement(item_ids=None, *, item_id_query=None):
    # Exactly the same expiry/SFDA/flag/reservation and source eligibility rules
    # as the canonical Transfer Out / Delivery Request stock picker. Includes
    # usable UNALLOCATED positions, never inbound procurement or pending receipts.
    from app.modules.transfer_out.queries import _active_source_statement
    from app.modules.inventory.models import InventoryReceipt
    base = _active_source_statement(today=business_today())
    if item_ids is not None:
        item_ids = sorted({int(i) for i in item_ids if i is not None})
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
        row.stock_coverage = stock_coverage(row.stock_availability_qty, getattr(row, 'quantity', None))
    return rows
