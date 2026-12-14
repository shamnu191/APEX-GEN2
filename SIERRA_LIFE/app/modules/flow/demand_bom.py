"""Versioned manufacturing demand, separate from committed production recipes.

Work.bom_id describes its uncommitted remainder. Production orders, historical
slot parts and batch allocations retain their own permanent BOM identities.
The caller owns the Life transaction and the existing manufacturing lock.
"""
from collections import defaultdict

from sqlalchemy import and_, exists, func, or_, select

from ...extensions import db
from .common import audit
from .master_models import Bom, BomEntry
from .models import Change, Work
from .planning_models import Slot, SlotPart
from .production_models import Batch, BatchAllocation
from .production_order_models import ProductionOrder


OPEN = ('SETUP', 'PENDING', 'PROPOSED', 'CONFIRMED')


def quantities(works, *, proposed=None, include_review=False):
    """Return uncommitted finished quantities and pinned, unissued old slots.

    Subtract finished-unit commitments before converting a remainder through a
    recipe. Subtracting old booked kilograms from a new recipe is incorrect.
    Work.produced already includes completed output net of Quality rejection.
    """
    if not works:
        return ({}, {}, {}, {}) if include_review else ({}, {}, {})
    ids = set(works)
    if proposed is None:
        proposed = dict(db.session.execute(select(Change.work_id, Change.proposed_qty)
            .where(Change.work_id.in_(ids), Change.status == 'PENDING')).all())
    modern = dict(db.session.execute(select(ProductionOrder.work_id,
        func.sum(ProductionOrder.qty - ProductionOrder.produced_qty - ProductionOrder.loss_qty))
        .where(ProductionOrder.work_id.in_(ids), ProductionOrder.status.in_(('PENDING', 'RUNNING')))
        .group_by(ProductionOrder.work_id)).all())
    running = dict(db.session.execute(select(BatchAllocation.work_id,
        func.sum(BatchAllocation.planned_qty - BatchAllocation.produced_qty))
        .join(Batch, Batch.id == BatchAllocation.batch_id)
        .where(BatchAllocation.work_id.in_(ids), Batch.production_order_id.is_(None),
               Batch.status.in_(('RUNNING', 'PAUSED')))
        .group_by(BatchAllocation.work_id)).all())
    slots = {(wid, bid): int(qty) for wid, bid, qty in db.session.execute(
        select(SlotPart.work_id, SlotPart.bom_id, func.sum(SlotPart.qty))
        .join(Slot, Slot.id == SlotPart.slot_id)
        .where(SlotPart.work_id.in_(ids), Slot.status.in_(('CONFIRMED', 'RUNNING')),
            ~exists(select(ProductionOrder.id).where(ProductionOrder.slot_id == Slot.id)),
            ~exists(select(Batch.id).where(Batch.slot_id == Slot.id)))
        .group_by(SlotPart.work_id, SlotPart.bom_id))}
    planned = defaultdict(int)
    for (wid, _), qty in slots.items():
        planned[wid] += qty
    targets = {wid: int(w.confirmed or proposed.get(wid, w.ordered)) for wid, w in works.items()}
    uncommitted = {wid: targets[wid] - int(w.produced) - int(modern.get(wid, 0))
        - int(running.get(wid, 0)) - planned[wid] for wid, w in works.items()}
    remaining = {wid: max(0, quantity) for wid, quantity in uncommitted.items()}
    review = {wid: -quantity for wid, quantity in uncommitted.items() if quantity < 0}
    return (remaining, slots, targets, review) if include_review else (remaining, slots, targets)


def refresh_uncommitted_boms(*, work_ids=None, material_ids=None, item_ids=None,
                           reason='Latest approved recipe applied to uncommitted demand'):
    """Pin only the remainder; never rewrite production orders or old snapshots.

    Returned material IDs include both sides of changed recipes, so withdrawn
    supplier drafts and newly added ingredients are reconciled together.
    Explicit work IDs also include their complete current requirement scope.
    """
    work_ids, material_ids, item_ids = set(work_ids or ()), set(material_ids or ()), set(item_ids or ())
    if not (work_ids or material_ids or item_ids):
        return dict(work_ids=set(), changed=set(), material_ids=set())
    filters = []
    if work_ids:
        filters.append(Work.id.in_(work_ids))
    if item_ids:
        filters.append(Work.item_id.in_(item_ids))
    if material_ids:
        from .material_models import Requirement
        recipe_ids = select(BomEntry.bom_id).where(BomEntry.material_id.in_(material_ids))
        current_items = select(Bom.item_id).where(Bom.status == 'APPROVED', Bom.id.in_(recipe_ids))
        filters.extend((Work.bom_id.in_(recipe_ids), Work.item_id.in_(current_items),
            Work.id.in_(select(Requirement.work_id).where(Requirement.material_id.in_(material_ids),
                                                       Requirement.required > 0))))
    works = {w.id: w for w in db.session.scalars(select(Work).where(
        Work.status.in_(OPEN), or_(*filters)).order_by(Work.id).with_for_update(of=Work))}
    if not works:
        return dict(work_ids=set(), changed=set(), material_ids=set())
    latest = {b.item_id: b for b in db.session.scalars(select(Bom).where(
        Bom.item_id.in_({w.item_id for w in works.values()}), Bom.status == 'APPROVED',
        Bom.approved_at.is_not(None), exists(select(BomEntry.id).where(BomEntry.bom_id == Bom.id))))}
    remaining, slots, _ = quantities(works)
    changed, recipes = set(), set()
    for w in works.values():
        if w.id in work_ids or w.item_id in item_ids:
            recipes.add(w.bom_id)
        active = latest.get(w.item_id)
        if not active or not remaining[w.id] or w.bom_id == active.id:
            continue
        previous = w.bom_id
        recipes.update((previous, active.id))
        w.bom = active
        w.bom_id = active.id
        changed.add(w.id)
        audit('Uncommitted BOM updated', w, {'bom_id': str(previous) if previous else None},
            {'bom_id': str(active.id), 'uncommitted_qty': str(remaining[w.id])}, reason,
            work_id=w.id, line_id=w.line_id)
    # A historical confirmed slot remains a separate requirement version.
    recipes.update(bid for (wid, bid) in slots if wid in work_ids or works[wid].item_id in item_ids)
    recipes.discard(None)
    affected = set(db.session.scalars(select(BomEntry.material_id).where(BomEntry.bom_id.in_(recipes)))) if recipes else set()
    if work_ids or item_ids:
        from .material_models import Requirement
        selected = {w.id for w in works.values() if w.id in work_ids or w.item_id in item_ids}
        affected.update(db.session.scalars(select(Requirement.material_id).where(Requirement.work_id.in_(selected))))
    db.session.flush()
    return dict(work_ids=set(works), changed=changed, material_ids=affected)
