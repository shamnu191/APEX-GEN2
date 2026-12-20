"""Quality-released factory stock awaiting physical warehouse placement.

The FG receipt remains the sole stock owner. The inbound line is a work queue,
not another receipt. Quality release and warehouse placement share the factory
transaction lock and preserve the quarantined/released quantity boundary.
"""
import hashlib
import json
from uuid import UUID

from flask import abort
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload

from ...core.audit import add_audit_event
from ...core.references import reserve_serial_references
from ...core.security import module_permissions
from ...core.timezone import utcnow
from ...extensions import db
from ..inventory.models import (InboundReceipt, InboundReceiptLine, InboundReceiptBatch,
                                InventoryReceiptLocation, StockActivity)
from ..locations.models import Location
from .models import Work
from .production_models import Batch, BatchAllocation


def protected_pending_location(quarantine_location):
    """No destination Warehouse is selected until the placement step."""
    from ..locations.services import ensure_unallocated_location
    location = ensure_unallocated_location(warehouse_id=quarantine_location.warehouse_id,
                                           actor_id=current_user.id, lock=True)
    if (not location.is_active or not location.is_system or location.location_kind != 'UNALLOCATED'):
        raise ValueError('The protected Pending Allocation position needs administrator review.')
    return location



def queue_release(batch, receipt, cumulative_released, *, existing_only=False):
    """Upsert one immutable batch/receipt lineage; later releases reopen the queue."""
    reference = 'FGR-' + str(batch.id)
    inbound = db.session.scalar(select(InboundReceipt).where(InboundReceipt.receipt_ref == reference)
                                .options(selectinload(InboundReceipt.lines).selectinload(InboundReceiptLine.batches))
                                .with_for_update(of=InboundReceipt))
    if inbound is None:
        if existing_only:
            return None
        inbound = InboundReceipt(receipt_ref=reference, source_type='FACTORY',
                                 status='AWAITING_ALLOCATION', created_by=current_user.id)
        line = InboundReceiptLine(item_id=batch.item_id, received_qty=cumulative_released,
                                  good_qty=cumulative_released, damage_qty=0, missing_qty=0)
        line.batches = [InboundReceiptBatch(batch=batch.batch_number, quantity=cumulative_released,
            mfg_date=batch.mfg_date, exp_date=batch.exp_date, inventory_receipt_id=receipt.id)]
        inbound.lines = [line]
        db.session.add(inbound)
    else:
        if (inbound.source_type != 'FACTORY' or len(inbound.lines) != 1 or
                len(inbound.lines[0].batches) != 1):
            raise ValueError('Factory Pending Allocation lineage requires review.')
        line = inbound.lines[0]
        lot = line.batches[0]
        if (line.item_id != batch.item_id or lot.inventory_receipt_id != receipt.id or
                lot.batch != batch.batch_number or lot.mfg_date != batch.mfg_date or lot.exp_date != batch.exp_date):
            raise ValueError('Factory Pending Allocation batch identity requires review.')
        line.received_qty = line.good_qty = lot.quantity = cumulative_released
    position = batch.released_position
    pending = (int(position.quantity or 0) if position and position.location.location_kind == 'UNALLOCATED' else 0)
    inbound.status = ('ALLOCATED' if pending == 0 else
                      'AWAITING_ALLOCATION' if pending == cumulative_released else 'PARTIALLY_ALLOCATED')
    db.session.flush()
    return inbound.lines[0]


def placement_scope(uid=None):
    from .production import visible_batches
    return visible_batches('shipping', uid)


def factory_line_references(lines, *, unit_labels=None):
    """Resolve authorized placement rows in one page-bounded identity lookup."""
    owner = {(lot.inventory_receipt_id, line.item_id): line.id
             for line in lines if line.receipt.source_type == 'FACTORY'
             for lot in line.batches if lot.inventory_receipt_id}
    if not owner:
        return {}
    from .bridge import SourceLine
    rows = db.session.execute(
        select(InventoryReceiptLocation.receipt_id, Batch.item_id, Work.item_line_reference, SourceLine.uom)
        .select_from(Batch)
        .join(InventoryReceiptLocation, InventoryReceiptLocation.id == Batch.inventory_position_id)
        .join(BatchAllocation, BatchAllocation.batch_id == Batch.id)
        .join(Work, Work.id == BatchAllocation.work_id)
        .outerjoin(SourceLine, (SourceLine.po_line_id == Work.po_line_id) &
                   (SourceLine.item_id == Batch.item_id) & (SourceLine.po_id == Work.po_id) &
                   SourceLine.verified & ~SourceLine.conflict)
        .where(InventoryReceiptLocation.receipt_id.in_([key[0] for key in owner]),
               Batch.managed_quarantine, Batch.released_position_id.is_not(None), placement_scope())
        .order_by(BatchAllocation.id))
    refs = {}
    units = {}
    for receipt_id, item_id, reference, unit in rows:
        line_id = owner.get((receipt_id, item_id))
        if line_id and reference:
            refs.setdefault(line_id, {})[reference] = None
        if line_id and unit:
            units.setdefault(line_id, set()).add('H87' if unit == 'PCS' else unit)
    from .direct_models import DirectOutput
    outputs = db.session.execute(select(InventoryReceiptLocation.receipt_id,Batch.item_id,DirectOutput.order_id)
        .select_from(Batch).join(InventoryReceiptLocation,InventoryReceiptLocation.id == Batch.inventory_position_id)
        .join(DirectOutput,DirectOutput.batch_id == Batch.id)
        .where(InventoryReceiptLocation.receipt_id.in_([key[0] for key in owner]),Batch.managed_quarantine,
               Batch.released_position_id.is_not(None),placement_scope()))
    for receipt_id,item_id,order_id in outputs:
        line_id = owner.get((receipt_id,item_id))
        if line_id:
            refs.setdefault(line_id,{})['PRD-D'+str(order_id)+' · Direct Production'] = None
    if unit_labels is not None:
        unit_labels.update({key: next(iter(values)) for key, values in units.items() if len(values) == 1})
    return {key: tuple(values) for key, values in refs.items()}


def factory_line_batch(line, *, lock=False):
    """Resolve through canonical inventory IDs, never through an editable label."""
    # Placement has independent module rights. The complete batch must meet
    # the same customer and supplier limits as the Warehouse register.
    if not module_permissions(current_user, 'pending_allocation').view:
        abort(403)
    lots = list(line.batches)
    if line.receipt.source_type != 'FACTORY' or len(lots) != 1 or not lots[0].inventory_receipt_id:
        raise ValueError('Factory Pending Allocation lineage requires review.')
    stmt = (select(Batch).join(InventoryReceiptLocation,
             InventoryReceiptLocation.id == Batch.inventory_position_id)
            .where(InventoryReceiptLocation.receipt_id == lots[0].inventory_receipt_id,
                   Batch.managed_quarantine, Batch.released_position_id.is_not(None), placement_scope())
            .options(selectinload(Batch.allocations), selectinload(Batch.checks),
                     joinedload(Batch.item), joinedload(Batch.location).joinedload(Location.warehouse),
                     joinedload(Batch.released_position).joinedload(InventoryReceiptLocation.location)
                         .joinedload(Location.warehouse)))
    if lock:
        stmt = stmt.with_for_update(of=Batch).execution_options(populate_existing=True)
    batch = db.session.scalar(stmt)
    if not batch:
        abort(404)
    lot = lots[0]
    if (line.receipt.receipt_ref != 'FGR-' + str(batch.id) or line.item_id != batch.item_id or
            lot.batch != batch.batch_number or lot.mfg_date != batch.mfg_date or lot.exp_date != batch.exp_date or
            int(line.good_qty) != batch.released_qty or int(lot.quantity) != batch.released_qty):
        raise ValueError('Factory Pending Allocation quantities or batch identity require review.')
    return batch, lot


def allocate_factory_line(line, *, actor_id, rows, placement_token, free_locations_only=False):
    """Place any positive subset, across locations, with once-only replay tokens."""
    from . import production as ops
    from ..inventory.services import InventoryValidationError, normalize_allocations
    if not module_permissions(current_user, 'pending_allocation').edit:
        abort(403)
    batch, lot = factory_line_batch(line, lock=True)
    try:
        token = str(UUID(str(placement_token)))
    except (TypeError, ValueError, AttributeError):
        raise InventoryValidationError('Refresh Pending Allocation before confirming placement.') from None
    if len(rows) != 1 or not isinstance(rows[0], dict) or str(rows[0].get('batch_id')) != str(lot.id):
        raise InventoryValidationError('Place only this released factory Batch; its identity cannot be changed.')
    allocations = rows[0].get('allocations')
    if not isinstance(allocations, list) or not allocations or len(allocations) > 100:
        raise InventoryValidationError('Select between 1 and 100 physical Location allocations.')
    canonical = []
    for row in allocations:
        if not isinstance(row, dict):
            raise InventoryValidationError('Invalid Location allocation.')
        canonical.append((ops._whole(row.get('location_id'), minimum=1),
                          ops._whole(row.get('quantity'), minimum=1)))
    if len({r[0] for r in canonical}) != len(canonical):
        raise InventoryValidationError('Use each destination Location once.')
    digest = hashlib.sha256(json.dumps(sorted(canonical), separators=(',', ':')).encode()).hexdigest()
    prior = db.session.scalar(select(StockActivity).where(
        StockActivity.activity_type == 'FG_PLACEMENT',
        StockActivity.inventory_receipt_id == lot.inventory_receipt_id,
        StockActivity.activity_metadata['placement_token'].astext == token).limit(1))
    if prior:
        if prior.activity_metadata.get('digest') != digest or str(prior.performed_by) != str(actor_id):
            raise InventoryValidationError('This placement token was already used for a different request. Refresh.')
        line._placement_already_processed = True
        return []
    ops._clear(batch)
    positions = ops._positions([batch])
    source, receipt = positions[batch.released_position_id]
    if source.location.location_kind != 'UNALLOCATED':
        raise InventoryValidationError('This batch has no stock awaiting physical allocation.')
    amount = sum(qty for _, qty in canonical)
    if amount > int(source.quantity):
        raise InventoryValidationError(f'Only {int(source.quantity):,} released units remain in Pending Allocation.')
    normalized = normalize_allocations([{'location_id': loc, 'quantity': qty} for loc, qty in canonical],
                                       received_qty=amount)
    dest_ids = sorted(a.location.id for a in normalized)
    # Lock selected locations before free-location revalidation or position creation.
    list(db.session.scalars(select(Location).where(Location.id.in_(dest_ids)).order_by(Location.id).with_for_update()))
    for allocation in normalized:
        ops._release_destination(allocation.location.id)
    if free_locations_only:
        from ..inventory.balances import inventory_location_balance_subquery
        balances = inventory_location_balance_subquery('factory_placement_free_check')
        occupied = db.session.scalar(select(balances.c.location_id).where(
            balances.c.location_id.in_(dest_ids), balances.c.remaining_qty > 0).limit(1))
        if occupied:
            raise InventoryValidationError('A selected Free Location became occupied. Refresh the Location selector.')
    dests = {p.location_id: p for p in db.session.scalars(select(InventoryReceiptLocation).where(
        InventoryReceiptLocation.receipt_id == receipt.id, InventoryReceiptLocation.location_id.in_(dest_ids))
        .order_by(InventoryReceiptLocation.id).with_for_update())}
    refs = iter(reserve_serial_references('STA', len(normalized)))
    for allocation in normalized:
        target = dests.get(allocation.location.id)
        if target is None:
            target = InventoryReceiptLocation(receipt_id=receipt.id, location_id=allocation.location.id,
                                                location=allocation.location, quantity=0)
            db.session.add(target)
            dests[allocation.location.id] = target
        target.quantity += allocation.quantity
        target.updated_at = utcnow()
        db.session.add(StockActivity(activity_ref=next(refs), inventory_receipt_id=receipt.id,
            item_id=batch.item_id, activity_type='FG_PLACEMENT', source_reference=receipt.inventory_ref,
            reason='Quality-released stock physically allocated', performed_by=actor_id,
            old_quantity=allocation.quantity, new_quantity=allocation.quantity,
            from_location_id=source.location_id, to_location_id=allocation.location.id,
            activity_metadata={'batch_id': str(batch.id), 'inbound_line_id': str(line.id),
                'quantity': allocation.quantity, 'placement_token': token, 'digest': digest}))
    source.quantity -= amount
    source.updated_at = utcnow()
    batch.revision += 1
    line.receipt.status = 'ALLOCATED' if source.quantity == 0 else 'PARTIALLY_ALLOCATED'
    add_audit_event(module='inventory', action='factory_pending_allocation_completed',
        summary=f'{amount:,} released units of {batch.batch_number} placed into warehouse locations.',
        entity_type='inbound_receipt_line', entity_id=line.id, reference=line.receipt.receipt_ref,
        metadata={'batch_id': str(batch.id), 'inventory_receipt_id': str(receipt.id),
                  'pending_qty': int(source.quantity), 'placements': canonical}, actor_id=actor_id)
    db.session.flush()
    ops._positions([batch])
    if batch.direct_output:
        return [receipt]
    # Physical placement changes customer-deliverable quantity without changing
    # Work or producing another receipt. Publish this exact local lineage in the
    # same transaction so Healthcare can request the newly placed balance.
    from ...independent.ownership import controlled_material_projection
    from .bridge import publish
    from .models import Work
    with controlled_material_projection():
        po_ids=db.session.scalars(select(Work.po_id).where(
            Work.id.in_([part.work_id for part in batch.allocations])).distinct())
        for po_id in po_ids:
            publish(po_id,immediate=True)
    return [receipt]
