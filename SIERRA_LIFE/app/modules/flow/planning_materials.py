"""Bounded display projections for each slot's immutable recipe identity.

These are read snapshots only. Production Start always validates exact live
positions again in its own transaction.
"""
from collections import defaultdict
from decimal import Decimal, localcontext
from types import SimpleNamespace

from sqlalchemy import and_, exists, select
from sqlalchemy.orm import joinedload

from ...extensions import db
from ..items.models import Item
from .common import work_scope
from .master_models import BomEntry
from .material_models import RawLot, Requirement
from .models import Work
from .planning_models import Slot, SlotPart
from .production_models import Batch
from .production_order_models import ProductionBooking, ProductionOrder


def slot_materials(slot_ids):
    """Return funded units, exact recipe rows, and explicit order links.

    All earlier unissued slots for the same visible works share each pinned
    requirement budget. Viewing one page cannot claim the same allocation for
    every slot. Explicitly linked modern orders use their saved hard bookings.
    """
    ids = set(slot_ids)
    if not ids:
        return {}, {}, {}
    parts = list(db.session.execute(select(SlotPart, Slot.status, Work)
        .join(Slot, Slot.id == SlotPart.slot_id).join(Work, Work.id == SlotPart.work_id)
        .where(SlotPart.slot_id.in_(ids), work_scope())))
    works = {work.id: work for _, _, work in parts}
    ready = {(part.slot_id, work.id): min(part.qty, work.can_produce) if state == 'PROPOSED' else 0
             for part, state, work in parts}
    details = {}
    if not works:
        return ready, details, {}
    unissued = list(db.session.execute(select(SlotPart, Work.pieces_per_unit)
        .join(Slot, Slot.id == SlotPart.slot_id).join(Work, Work.id == SlotPart.work_id)
        .where(SlotPart.work_id.in_(works), Slot.status.in_(('CONFIRMED', 'RUNNING')),
               ~exists(select(ProductionOrder.id).where(ProductionOrder.slot_id == Slot.id)),
               ~exists(select(Batch.id).where(Batch.slot_id == Slot.id)))
        .order_by(Slot.start_at, Slot.id, SlotPart.id)))
    recipes = {part.bom_id for part, _ in unissued if part.bom_id}
    budgets, requirements = {}, defaultdict(list)
    if recipes:
        for need, rate in db.session.execute(select(Requirement, BomEntry.qty)
            .join(BomEntry, and_(BomEntry.bom_id == Requirement.bom_id,
                                BomEntry.material_id == Requirement.material_id))
            .where(Requirement.work_id.in_(works), Requirement.bom_id.in_(recipes))
            .options(joinedload(Requirement.material).joinedload(Item.uom)).order_by(Requirement.id)):
            budgets[need.id] = Decimal(need.allocated)
            requirements[need.work_id, need.bom_id].append((need, rate))
    with localcontext() as context:
        context.prec = 64
        for part, multiplier in unissued:
            scoped = []
            limits = []
            for need, rate in requirements[part.work_id, part.bom_id]:
                per_unit = Decimal(multiplier) * rate
                required = Decimal(part.qty) * per_unit
                allocated = min(required, budgets[need.id])
                budgets[need.id] -= allocated
                limits.append(int(allocated // per_unit) if per_unit > 0 else 0)
                scoped.append(SimpleNamespace(id=need.id, identity='need-' + str(need.id), material=need.material,
                    required=required, allocated=allocated, shortage=required-allocated, bom_id=part.bom_id))
            key = part.slot_id, part.work_id
            if key in ready:
                ready[key] = min([part.qty] + limits) if limits else 0
                details[key] = scoped

    orders = {order.id: order for order in db.session.scalars(select(ProductionOrder)
        .where(ProductionOrder.slot_id.in_(ids), ProductionOrder.work_id.in_(works),
               ProductionOrder.status == 'PENDING'))}
    if not orders:
        return ready, details, {}
    from . import materials
    from .material_inventory import free_quantity, with_balances
    statement = (select(ProductionBooking, RawLot, materials.Position, materials.Receipt,
                        materials.Location, materials.Warehouse)
        .join(RawLot, RawLot.id == ProductionBooking.lot_id)
        .join(materials.Position, materials.Position.id == RawLot.allocation_id)
        .join(materials.Receipt, materials.Receipt.id == materials.Position.receipt_id)
        .join(materials.Location, materials.Location.id == materials.Position.location_id)
        .join(materials.Warehouse, materials.Warehouse.id == materials.Location.warehouse_id)
        .where(ProductionBooking.order_id.in_(orders)))
    records = list(db.session.execute(with_balances(statement, allocation_ids=select(RawLot.allocation_id)
        .join(ProductionBooking, ProductionBooking.lot_id == RawLot.id).where(ProductionBooking.order_id.in_(orders)))))
    held = materials._balances([lot.id for _, lot, *_ in records])
    booked, expected = defaultdict(Decimal), defaultdict(Decimal)
    for booking, lot, position, receipt, location, warehouse in records:
        expected[booking.order_id, booking.material_id] += booking.qty
        if materials._eligible(lot, position, receipt, location, warehouse) and free_quantity(position) >= held.get(lot.id, 0):
            booked[booking.order_id, booking.material_id] += booking.qty
    entries = defaultdict(list)
    for entry in db.session.scalars(select(BomEntry).where(BomEntry.bom_id.in_({o.bom_id for o in orders.values()}))
            .options(joinedload(BomEntry.material).joinedload(Item.uom)).order_by(BomEntry.id)):
        entries[entry.bom_id].append(entry)
    with localcontext() as context:
        context.prec = 64
        for order in orders.values():
            scoped, limits = [], []
            for entry in entries[order.bom_id]:
                # Booked quantities are the committed snapshot. A later work
                # configuration must never reprice this original requirement.
                required = expected[order.id, entry.material_id]
                allocated = min(required, booked[order.id, entry.material_id])
                limits.append(int(allocated * order.qty // required) if required > 0 else 0)
                scoped.append(SimpleNamespace(id=entry.id, identity='bom-' + str(entry.id), material=entry.material,
                    required=required, allocated=allocated, shortage=required-allocated, bom_id=order.bom_id))
            key = order.slot_id, order.work_id
            ready[key] = min([order.qty] + limits) if limits else 0
            details[key] = scoped
    return ready, details, {o.slot_id: o.id for o in orders.values()}
