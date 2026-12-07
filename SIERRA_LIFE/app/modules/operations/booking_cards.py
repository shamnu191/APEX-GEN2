"""Current-page Life Booking display without allocation or return ORM graphs."""
from collections import defaultdict
from types import SimpleNamespace

from sqlalchemy import case, exists, func, select
from sqlalchemy.orm import aliased

from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.inventory.models import InventoryReceipt
from SIERRA_LIFE.app.modules.items.models import Item
from .models import OperationsBatchAllocation as Allocation, OperationsBatchAllocationLine as Position, OperationsBooking
from .stock_lifecycle import lifecycle


class BookingCard:
    def __init__(self, booking, **values):
        self.booking = booking
        self.__dict__.update(values)

    def __getattr__(self, key):
        return getattr(self.booking, key)


def booking_card_rows(bookings):
    ids = [row.id for row in bookings]
    if not ids:
        return []
    # This is the same active-else-historical selection as
    # _booking_batch_summary; no quantity is taken from a display cache.
    active = aliased(Allocation)
    has_active = exists(select(active.id).where(active.operations_booking_id == Allocation.operations_booking_id,
        active.status == 'ACTIVE')).correlate(Allocation)
    selected = select(Allocation.id, Allocation.operations_booking_id.label("booking_id"), Allocation.item_id).where(
        Allocation.operations_booking_id.in_(ids), (Allocation.status == 'ACTIVE') | ~has_active).cte()
    item_counts = dict(db.session.execute(select(selected.c.booking_id,
        func.count(func.distinct(selected.c.item_id))).group_by(selected.c.booking_id)).all())
    batches = defaultdict(list)
    rows = db.session.execute(select(selected.c.booking_id, selected.c.item_id,
        Item.item_name, InventoryReceipt.id.label('inventory_receipt_id'), InventoryReceipt.batch,
        func.sum(Position.allocated_qty).label('qty')).join(Position, Position.allocation_id == selected.c.id)
        .join(InventoryReceipt, InventoryReceipt.id == Position.inventory_receipt_id)
        .join(Item, Item.id == selected.c.item_id)
        .group_by(selected.c.booking_id, selected.c.item_id, Item.item_name, InventoryReceipt.id, InventoryReceipt.batch)
        .order_by(selected.c.booking_id, Item.item_name, InventoryReceipt.batch, InventoryReceipt.id))
    for row in rows:
        value = dict(row._mapping)
        prefix = f'{row.item_name} / ' if item_counts.get(row.booking_id, 0) > 1 and row.item_name else ''
        value['display'] = f'{prefix}{row.batch or "—"} — {int(row.qty or 0):,} pcs'
        batches[row.booking_id].append(value)
    choices = {row.booking_id: SimpleNamespace(id=row.id, status=row.status) for row in db.session.execute(
        select(Allocation.operations_booking_id.label("booking_id"), Allocation.id, Allocation.status).where(Allocation.operations_booking_id.in_(ids))
        .distinct(Allocation.operations_booking_id).order_by(Allocation.operations_booking_id,
            case((Allocation.status == 'ACTIVE', 0), else_=1),
            case((Allocation.status == 'ACTIVE', Allocation.id), else_=-Allocation.id)))}
    returned = set(db.session.scalars(select(OperationsBooking.id).where(OperationsBooking.id.in_(ids),
        OperationsBooking.status == 'DELIVERED', lifecycle.returned_quantity_expression() > 0)))
    labels = {'AWAITING_DELIVERY': 'Pending', 'DELIVERED': 'Delivered', 'RETURNED': 'Returned',
              'PARTIALLY_RETURNED': 'Partially Returned', 'CANCELLED': 'Cancelled'}
    result = []
    for row in bookings:
        status = 'RETURNED' if row.id in returned else row.status
        allocation = choices.get(row.id)
        result.append(BookingCard(row, status=status, effective_status=status,
            status_label=labels.get(status, status.replace('_', ' ').title()),
            report_batch_lines=batches[row.id],
            report_batch_summary='; '.join(value['display'] for value in batches[row.id]) or '—',
            active_batch_allocation=allocation if allocation and allocation.status == 'ACTIVE' else None,
            latest_batch_allocation=allocation))
    return result
