"""Read-only canonical dependency evidence for receipt/inventory correction paths.

These diagnostics NEVER grant reversal eligibility or change stock. No audit
snapshot/name matching is used to join receipt, transfer and reservation lineage.
"""
from sqlalchemy import select, union, func
from SIERRA_HEALTHCARE.app.extensions import db
from .policy import unsupported


def inventory_receipt_ids(event):
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InboundReceiptLine, InboundReceiptBatch
    from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
    if event.module not in {'inventory','warehouse_receipt','warehouse_receipts'} or not event.entity_id:
        return None
    key=int(event.entity_id)
    if event.entity_type=='inventory_receipt':
        return select(InventoryReceipt.id).where(InventoryReceipt.id==key)
    if event.entity_type=='warehouse_receipt':
        wr_ids=select(WarehouseReceipt.id).where(WarehouseReceipt.id==key)
        return union(select(WarehouseReceipt.inventory_receipt_id).where(WarehouseReceipt.id.in_(wr_ids)),
                     select(InventoryReceipt.id).where(InventoryReceipt.warehouse_receipt_id.in_(wr_ids)))
    if event.entity_type not in {'inbound_receipt','inbound_receipt_line','inbound_receipt_batch'}:
        return None
    line_ids=(select(InboundReceiptLine.id).where(InboundReceiptLine.inbound_receipt_id==key)
              if event.entity_type=='inbound_receipt' else select(InboundReceiptLine.id).where(InboundReceiptLine.id==key))
    batches=select(InboundReceiptBatch.id).where(InboundReceiptBatch.id==key) if event.entity_type=='inbound_receipt_batch' else select(InboundReceiptBatch.id).where(InboundReceiptBatch.inbound_receipt_line_id.in_(line_ids))
    direct=select(InboundReceiptBatch.inventory_receipt_id).where(InboundReceiptBatch.id.in_(batches))
    wr_ids=select(InboundReceiptBatch.warehouse_receipt_id).where(InboundReceiptBatch.id.in_(batches))
    if event.entity_type!='inbound_receipt_batch':
        wr_ids=union(wr_ids,select(InboundReceiptLine.warehouse_receipt_id).where(InboundReceiptLine.id.in_(line_ids)))
    return union(direct,select(WarehouseReceipt.inventory_receipt_id).where(WarehouseReceipt.id.in_(wr_ids)),
                 select(InventoryReceipt.id).where(InventoryReceipt.warehouse_receipt_id.in_(wr_ids)))


def correction_assessment(event):
    result=unsupported(event)
    if result.state!='correction_workflow':
        return result
    receipt_ids=inventory_receipt_ids(event)
    if receipt_ids is None:
        return result
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut,TransferOutLine
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import (
        WarehouseStockHolding as H,WarehouseStockHoldingLine as L,WarehouseStockHoldingPosition as P,ACTIVE_STATUSES)
    transfers=list(db.session.execute(select(TransferOut.id,TransferOut.transfer_ref,func.sum(TransferOutLine.quantity).label('quantity'))
        .join(TransferOutLine,TransferOutLine.transfer_out_id==TransferOut.id)
        .where(TransferOutLine.inventory_receipt_id.in_(receipt_ids))
        .group_by(TransferOut.id,TransferOut.transfer_ref).order_by(TransferOut.id.desc()).limit(12)))
    holdings=list(db.session.execute(select(H.id,H.holding_ref,func.sum(P.allocated_qty).label('quantity'))
        .join(L,L.holding_id==H.id).join(P,P.holding_line_id==L.id)
        .where(L.inventory_receipt_id.in_(receipt_ids),P.allocated_qty>0,H.status.in_(ACTIVE_STATUSES))
        .group_by(H.id,H.holding_ref).order_by(H.id.desc()).limit(12)))
    result.dependencies.extend({'transfer_id':str(r.id),'reference':r.transfer_ref,
        'summary':f'{int(r.quantity):,} units have recorded Transfer Out lineage. Review physical delivery/return evidence; this is not proof that all units remain shipped.'} for r in transfers)
    result.dependencies.extend({'holding_id':str(r.id),'reference':r.holding_ref,
        'summary':f'{int(r.quantity):,} units are currently Warehouse Held against this receipt lineage.'} for r in holdings)
    if result.dependencies:
        result.state='blocked'
        result.message='Automatic reversal is blocked: this receipt/stock lineage has recorded transfers or active Warehouse reservations. Review the linked transactions through their existing correction workflows; no cascading undo is permitted.'
    result.effects.append('Read-only dependency evidence only. This is not an exhaustive receipt-reversal plan; Operations commitments, damage, placement and other restrictions still require existing correction review. No stock is restored by this tool.')
    return result
