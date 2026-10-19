"""One-time admin recovery for legacy, physically received MW Warehouse Receipts.

No schema migration, no automatic data changes, and no placeholder lots.
Guardrail: permits only known RCV-000002 through RCV-000013.
"""
from __future__ import annotations

import os
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.core.audit import add_audit_event
from app.core.timezone import utcnow
from app.modules.warehouses.models import Warehouse
from app.modules.locations.models import Location, LOCATION_KIND_UNALLOCATED
from app.modules.shipments.models import WarehouseReceipt, Shipment, SHIPMENT_RECEIVED_WAREHOUSE
from app.modules.inventory.models import (
    INBOUND_AWAITING_ALLOCATION, INBOUND_SOURCE_PURCHASE,
    InboundReceipt, InboundReceiptLine, InboundReceiptBatch,
    InventoryReceipt, InventoryReceiptLocation, StockActivity,
)
from app.modules.inventory.services import (
    InventoryValidationError, create_receipt_in_transaction,
    normalize_receipt_values, record_stock_activity,
    _refresh_inbound_allocation_status,
)

ALLOWED_LEGACY_REFS = frozenset(f"RCV-{i:06d}" for i in range(2, 14))

class LegacyRecoveryError(ValueError):
    pass


def is_enabled():
    return str(os.environ.get('APEX_LEGACY_MW_RECOVERY_ENABLED', '')).strip() == '1'


def mw_unallocated():
    warehouse = db.session.execute(select(Warehouse).where(
        Warehouse.warehouse_code == 'MW', Warehouse.is_active.is_(True)
    )).scalar_one_or_none()
    if warehouse is None:
        raise LegacyRecoveryError('Active MW warehouse not found.')
    unallocated = db.session.execute(select(Location).where(
        Location.warehouse_id == warehouse.id,
        Location.location_kind == LOCATION_KIND_UNALLOCATED,
        Location.is_active.is_(True),
    )).scalar_one_or_none()
    if unallocated is None:
        raise LegacyRecoveryError('MW - Unallocated system location is missing. Stop and contact support.')
    return warehouse, unallocated


def pending_legacy_rows():
    """Read-only rows: identity limited to the 12 observed legacy references."""
    return list(db.session.execute(
        select(WarehouseReceipt).where(
            WarehouseReceipt.receipt_ref.in_(ALLOWED_LEGACY_REFS),
            WarehouseReceipt.accepted_qty > 0,
            WarehouseReceipt.inventory_receipt_id.is_(None),
        ).order_by(WarehouseReceipt.id)
    ).scalars())


def recover_one(*, receipt_ref: str, lots: list[dict], operator_note: str, actor_id: int):
    """Reconstruct each verified lot for ONE receipt, all or nothing.

    Fail closed on inconsistent/ambiguous lineage. No receipt or shipment is
    replaced, no receiving quantities are changed, and retry cannot duplicate.
    """
    ref = str(receipt_ref or '').strip().upper()
    if ref not in ALLOWED_LEGACY_REFS:
        raise LegacyRecoveryError('Receipt is not in the approved 12-record recovery scope.')
    note = str(operator_note or '').strip()
    if len(note) < 15 or len(note) > 1000:
        raise LegacyRecoveryError('Provide a verification note (15-1000 characters) identifying the physical source of batch details.')
    try:
        wr = db.session.execute(select(WarehouseReceipt).where(
            WarehouseReceipt.receipt_ref == ref
        ).with_for_update()).scalar_one_or_none()
        if wr is None or int(wr.accepted_qty or 0) <= 0:
            raise LegacyRecoveryError('Receipt does not qualify for recovery.')
        if wr.inventory_receipt_id is not None or wr.batch is not None or wr.mfg_date is not None or wr.exp_date is not None:
            raise LegacyRecoveryError('This receipt already has lot/Inventory data; it cannot be recovered again.')
        if wr.shipment_line_id is None or wr.shipment_line is None:
            raise LegacyRecoveryError('Canonical shipment line is missing.')
        if wr.shipment_line_batch_id is not None:
            raise LegacyRecoveryError('Receipt already has a shipment Batch identity; manual review is required.')
        shipment = db.session.execute(select(Shipment).where(
            Shipment.id == wr.shipment_id
        ).with_for_update()).scalar_one_or_none()
        if shipment is None or shipment.status != SHIPMENT_RECEIVED_WAREHOUSE:
            raise LegacyRecoveryError('Shipment is not in the expected Received in Warehouse status.')
        if wr.shipment_line.item_id is None or int(wr.purchase_order_id) != int(wr.shipment_line.purchase_order_id):
            raise LegacyRecoveryError('Shipment/PO/Item lineage does not reconcile.')
        if int(wr.dispatch_id) != int(shipment.dispatch_id):
            raise LegacyRecoveryError('Shipment Dispatch linkage does not reconcile.')

        lines = list(db.session.execute(select(InboundReceiptLine).where(
            InboundReceiptLine.warehouse_receipt_id == wr.id
        ).with_for_update()).scalars())
        if len(lines) != 1:
            raise LegacyRecoveryError('Expected exactly one Inbound Receipt Line linked to this Warehouse Receipt.')
        line = lines[0]
        inbound = db.session.execute(select(InboundReceipt).where(
            InboundReceipt.id == line.inbound_receipt_id
        ).with_for_update()).scalar_one()
        if inbound.source_type != INBOUND_SOURCE_PURCHASE or inbound.shipment_id != shipment.id:
            raise LegacyRecoveryError('Inbound source/Shipment mismatch.')
        if inbound.status != INBOUND_AWAITING_ALLOCATION:
            raise LegacyRecoveryError('Inbound receipt status changed; manual review required.')
        if line.item_id != wr.shipment_line.item_id or line.shipment_line_id != wr.shipment_line_id:
            raise LegacyRecoveryError('Inbound Item/Shipment Line mismatch.')
        if int(line.good_qty or 0) != int(wr.accepted_qty) or int(line.received_qty or 0) != int(wr.received_qty):
            raise LegacyRecoveryError('Inbound/Receiving quantities disagree; no stock was created.')
        if db.session.execute(select(InboundReceiptBatch.id).where(
            (InboundReceiptBatch.inbound_receipt_line_id == line.id) |
            (InboundReceiptBatch.warehouse_receipt_id == wr.id)
        ).limit(1)).first():
            raise LegacyRecoveryError('Inbound Batch already exists. Stop to avoid duplicate stock.')
        if db.session.execute(select(InventoryReceipt.id).where(
            (InventoryReceipt.warehouse_receipt_id == wr.id) |
            ((InventoryReceipt.shipment_id == wr.shipment_id) &
             (InventoryReceipt.item_id == line.item_id) &
             InventoryReceipt.warehouse_receipt_id.is_(None))
        ).limit(1)).first():
            raise LegacyRecoveryError('Inventory already references this receipt, or orphan Inventory exists for the same Shipment/Item. Requires manual reconciliation.')
        if db.session.execute(select(StockActivity.id).where(
            StockActivity.warehouse_receipt_id == wr.id
        ).limit(1)).first():
            raise LegacyRecoveryError('Existing stock movement refers to this Warehouse Receipt. Stop for review.')

        warehouse, unallocated = mw_unallocated()
        qty = int(wr.accepted_qty)
        if not isinstance(lots, list) or not 1 <= len(lots) <= 25:
            raise LegacyRecoveryError('Add between 1 and 25 verified physical batches for this receipt.')
        normalized_lots = []
        seen_batch = set()
        total_qty = 0
        for idx, raw in enumerate(lots, start=1):
            if not isinstance(raw, dict):
                raise LegacyRecoveryError(f'Batch row {idx} is invalid.')
            raw_qty = str(raw.get('quantity') or '').strip()
            if not raw_qty.isascii() or not raw_qty.isdigit() or int(raw_qty) <= 0:
                raise LegacyRecoveryError(f'Batch row {idx}: positive whole-number quantity is required.')
            lot_qty = int(raw_qty)
            try:
                values = normalize_receipt_values(
                    batch=raw.get('batch'), received_qty=lot_qty,
                    mfg_date=raw.get('mfg_date'), exp_date=raw.get('exp_date'),
                )
            except InventoryValidationError as exc:
                raise LegacyRecoveryError(f'Batch row {idx}: {exc}') from exc
            key = values['batch'].strip().casefold()
            if key in seen_batch:
                raise LegacyRecoveryError(f'Batch row {idx}: duplicate Batch Number within the same receipt.')
            seen_batch.add(key)
            normalized_lots.append(values)
            total_qty += lot_qty
            if total_qty > qty:
                raise LegacyRecoveryError(f'Batch Qty total exceeds Good Qty {qty:,}. No stock created.')
        if total_qty != qty:
            raise LegacyRecoveryError(f'Batch Qty total {total_qty:,} must equal original Good Qty {qty:,}. No stock created.')

        # Each lot produces its own InventoryReceipt at MW - Unallocated,
        # while ALL lots retain the original exact Warehouse Receipt BIGINT lineage.
        # Legacy WarehouseReceipt.inventory_receipt_id is a scalar compatibility
        # pointer only; individual lot links are authoritative for multi-batch.
        created = []
        for idx, values in enumerate(normalized_lots, start=1):
            lot_qty = int(values['received_qty'])
            lot = InboundReceiptBatch(
                inbound_receipt_line_id=line.id,
                warehouse_receipt_id=wr.id,
                batch=values['batch'], quantity=lot_qty,
                mfg_date=values['mfg_date'], exp_date=values['exp_date'],
                inventory_receipt_id=None,
                created_at=utcnow(), updated_at=utcnow(),
            )
            db.session.add(lot)
            db.session.flush()
            inventory, _ = create_receipt_in_transaction(
                actor_id=actor_id,
                item_id=line.item_id,
                allocations=[{'location_id':unallocated.id,'quantity':lot_qty}],
                batch=values['batch'], received_qty=lot_qty,
                mfg_date=values['mfg_date'], exp_date=values['exp_date'],
                purchase_order_id=wr.purchase_order_id,
                shipment_id=wr.shipment_id,
                dispatch_id=wr.dispatch_id,
                require_active_item=False,
                sfda_status=wr.sfda_status,
            )
            inventory.warehouse_receipt_id = wr.id
            lot.inventory_receipt_id = inventory.id
            db.session.flush()
            activity = record_stock_activity(
                receipt=inventory, activity_type='WAREHOUSE_RECEIPT',
                reason=f'Admin verified legacy lot {idx}/{len(normalized_lots)} for {wr.receipt_ref}', actor_id=actor_id,
                old_quantity=0, new_quantity=lot_qty, quantity_in=lot_qty,
                to_location_id=unallocated.id,
                metadata={
                    'legacy_mw_recovery':True,'warehouse_receipt_id':wr.id,
                    'warehouse_receipt_ref':wr.receipt_ref,'inbound_receipt_id':inbound.id,
                    'inbound_receipt_ref':inbound.receipt_ref,'inbound_batch_id':lot.id,
                    'warehouse_id':warehouse.id,'location_kind':'UNALLOCATED',
                    'batch':lot.batch,'quantity':lot_qty,'operator_note':note,
                    'batch_position':idx,'batch_count':len(normalized_lots),
                },
            )
            created.append((lot, inventory, activity))

        # Set legacy scalar compatibility pointer to the first lot. Do NOT
        # invent a receipt-wide batch name for a multiple-batch receipt.
        wr.inventory_receipt_id = created[0][1].id
        if len(created) == 1:
            wr.batch, wr.mfg_date, wr.exp_date = (
                normalized_lots[0]['batch'], normalized_lots[0]['mfg_date'], normalized_lots[0]['exp_date']
            )
        # For multiple batches these scalar fields remain NULL deliberately.

        _refresh_inbound_allocation_status(inbound)
        add_audit_event(
            module='warehouse_receipt', action='legacy_missing_batches_completed',
            summary=f'Verified and recovered {qty:,} Good units across {len(created)} batches for {wr.receipt_ref} into MW - Unallocated.',
            entity_type='warehouse_receipt', entity_id=wr.id,
            reference=wr.receipt_ref, actor_id=actor_id,
            metadata={
                'warehouse_receipt_id':wr.id,'inbound_line_id':line.id,
                'unallocated_location_id':unallocated.id,'quantity':qty,
                'operator_note':note,
                'batches':[{
                    'inbound_batch_id':lot.id,'inventory_receipt_id':inv.id,
                    'inventory_ref':inv.inventory_ref,'batch':lot.batch,
                    'quantity':int(lot.quantity),'mfg_date':str(lot.mfg_date),
                    'exp_date':str(lot.exp_date),'activity_id':act.id,
                } for lot, inv, act in created],
            },
        )
        db.session.flush()
        # Atomic postcondition: each lot is properly linked, and positions
        # sum to EXACTLY the historical Good Qty, without creating any surplus.
        actual_qty = 0
        for lot, inventory, _activity in created:
            positions = list(db.session.execute(select(InventoryReceiptLocation).where(
                InventoryReceiptLocation.receipt_id == inventory.id
            )).scalars())
            if len(positions) != 1 or positions[0].location_id != unallocated.id or int(positions[0].quantity) != int(lot.quantity):
                raise LegacyRecoveryError('Batch Inventory position post-check failed. Transaction rolled back.')
            if lot.inventory_receipt_id != inventory.id or lot.warehouse_receipt_id != wr.id or inventory.warehouse_receipt_id != wr.id:
                raise LegacyRecoveryError('Batch Inventory lineage post-check failed. Transaction rolled back.')
            actual_qty += int(lot.quantity)
        if actual_qty != qty or wr.inventory_receipt_id != created[0][1].id:
            raise LegacyRecoveryError('Recovered total / receipt linkage mismatch. Transaction rolled back.')
        db.session.commit()
        return {
            'receipt_ref':ref,'quantity':qty,'batch_count':len(created),
            'inventory_refs':[inv.inventory_ref for _,inv,_ in created],
        }

    except IntegrityError as exc:
        db.session.rollback()
        raise LegacyRecoveryError('Database integrity check blocked recovery. Nothing committed.') from exc
    except Exception:
        db.session.rollback()
        raise
