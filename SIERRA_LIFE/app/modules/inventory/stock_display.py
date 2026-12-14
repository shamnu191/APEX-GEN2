"""Inventory and manufacturing display the same canonical raw positions."""
from sqlalchemy import and_, case, func, select, type_coerce

from ...core.measures import Measure
from ...core.timezone import business_today
from ..flow.material_models import RawLot
from ..flow.material_inventory import eligible_clause
from ..flow.production_order_models import ProductionOrder, ProductionBooking
from ..locations.models import Location
from ..locations.selection import approved_aisle_clause
from ..warehouses.models import Warehouse
from .models import InventoryReceipt as Receipt, InventoryReceiptLocation as Position, STOCK_ISSUE_ACTIVE
from .sfda import SFDA_CLEARED


def stock_issue_filter(status=STOCK_ISSUE_ACTIVE):
    """Show real flags, preserving the separate finished-product control gate."""
    condition = Receipt.stock_issue_status == status
    if status == 'CLEAR':
        return condition | Receipt.stock_issue_is_control
    if status != STOCK_ISSUE_ACTIVE:
        return condition
    return condition & ~Receipt.stock_issue_is_control


def stock_display(name, *, item_ids=None, receipt_ids=None, include_reservations=True):
    from .balances import inventory_location_balance_subquery
    base = inventory_location_balance_subquery(name + '_physical', item_ids=item_ids,
        receipt_ids=receipt_ids, include_reservations=include_reservations)
    booking = ProductionBooking
    # Restrict actual pending commitments to the selected items or receipts.
    # Planning coverage is provisional. Started orders have already moved stock.
    pending = (select(booking.lot_id, func.sum(booking.qty).label('qty'))
               .join(ProductionOrder, ProductionOrder.id == booking.order_id)
               .where(ProductionOrder.status == 'PENDING'))
    if item_ids is not None:
        pending = pending.where(booking.material_id.in_(item_ids))
    if receipt_ids is not None:
        lots = (select(RawLot.id).join(Position, Position.id == RawLot.allocation_id)
                .where(Position.receipt_id.in_(receipt_ids)))
        pending = pending.where(booking.lot_id.in_(lots))
    pending = pending.group_by(booking.lot_id).subquery()
    raw = RawLot.id.is_not(None)
    expired = Receipt.exp_date < business_today()
    usable = eligible_clause()
    booked = func.coalesce(pending.c.qty, 0)
    other = func.coalesce(base.c.allocated_qty, 0) + func.coalesce(base.c.warehouse_held_qty, 0)
    available = case((usable, func.greatest(0, base.c.remaining_qty - booked - other)), else_=0)
    held = case((usable, 0), else_=base.c.remaining_qty)
    # Sierra Life shows one stock quantity. A pending production booking reduces
    # its raw lot's displayed quantity NOW; Start Production then issues the
    # physical stock and ends the pending booking, so it is never deducted twice.
    # Quarantine and warehouse-placement staging are not physical rack stock.
    physical = (Location.location_kind == 'PHYSICAL') | approved_aisle_clause()
    # This is a physical-stock display, not an availability/Quality decision.
    # Show a raw lot's actual rack balance less still-pending material assignment;
    # the quality/status columns continue to show whether it may be used.
    raw_qty = func.greatest(0, base.c.remaining_qty - booked)
    life_qty = case((raw & physical, raw_qty), (physical, base.c.remaining_qty), else_=0)
    adjusted = dict(available_qty=available, allocated_qty=booked, booking_allocated_qty=booked,
                    warehouse_held_qty=held, held_stock_qty=held)
    columns = [type_coerce(case((raw, adjusted[c.key]), else_=c), Measure()).label(c.key)
               if c.key in adjusted else c for c in base.c]
    raw_status = case((raw & expired, 'EXPIRED'),
        (raw & (Receipt.sfda_status == 'PENDING'), 'REGULATORY_HOLD'),
        (raw & (Receipt.stock_issue_status == STOCK_ISSUE_ACTIVE), 'FLAGGED'),
        (raw & RawLot.inventory_review_reason.is_not(None), 'REVIEW_REQUIRED'),
        (raw & usable, 'AVAILABLE'), else_=RawLot.status)
    return (select(*columns, RawLot.id.label('raw_lot_id'), RawLot.received_on.label('raw_received'),
                   raw_status.label('raw_status'),
                   type_coerce(booked, Measure()).label('raw_booked_qty'),
                   type_coerce(life_qty, Measure()).label('life_qty'))
            .select_from(base)
            .join(Receipt, Receipt.id == base.c.receipt_id)
            .join(Location, Location.id == base.c.location_id)
            .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
            .outerjoin(RawLot, RawLot.allocation_id == base.c.allocation_id)
            .outerjoin(pending, pending.c.lot_id == RawLot.id)
            .subquery(name))
