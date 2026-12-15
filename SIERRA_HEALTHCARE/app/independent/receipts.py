"""The customer's physical receipt is acknowledgement data, not Factory stock."""
from sqlalchemy import select,literal
from .models import LifeReceiptAcknowledgement as Ack


def lineage(*,line_ids=None,po_ids=None,trace=False):
    stmt=select(Ack.id.label('receipt_id'),Ack.purchase_order_id.label('po_id'),
        Ack.purchase_order_line_id.label('line_id'),Ack.source_shipment_id.label('shipment_id'),
        Ack.accounted,Ack.received,Ack.good,Ack.damage)
    if line_ids is not None:stmt=stmt.where(Ack.purchase_order_line_id.in_(line_ids))
    if po_ids is not None:stmt=stmt.where(Ack.purchase_order_id.in_(po_ids))
    if trace: stmt=stmt.add_columns(Ack.dispatch_id, Ack.dispatch_line_id, Ack.occurred_at)
    return stmt


def source_acknowledgements(conn,po_id):
    from SIERRA_HEALTHCARE.app.modules.procurement.receiving_balance import receipt_lineage_statement
    from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
    source=receipt_lineage_statement(po_ids=(po_id,), trace=True).subquery()
    stmt=select(source,WarehouseReceipt.receipt_ref.label('receipt_reference'),WarehouseReceipt.batch.label('batch_number'),WarehouseReceipt.mfg_date,WarehouseReceipt.exp_date).join(WarehouseReceipt,WarehouseReceipt.id==source.c.receipt_id).order_by(source.c.receipt_id)
    return [dict(row) for row in conn.execute(stmt).mappings()]


def apply_acknowledgements(session,po_id,rows,resolve,source_instance,origin_lookup):
    from datetime import datetime
    from sqlalchemy import delete
    existing={r.source_receipt_id:r for r in session.scalars(select(Ack).where(Ack.purchase_order_id==po_id).with_for_update())}
    seen=[]
    for row in rows:
        external=int(row['receipt_id']); seen.append(external)
        def mapped(name,value):
            if value is None:return None
            origin,key=origin_lookup.get((name,int(value)),(source_instance,int(value)))
            return resolve((origin,name,key))
        values={'purchase_order_id':po_id,'purchase_order_line_id':mapped('purchase_order_lines',row['line_id']),
            'dispatch_id':mapped('purchase_order_dispatches',row['dispatch_id']),
            'dispatch_line_id':mapped('purchase_order_dispatch_lines',row['dispatch_line_id']),
            'source_shipment_id':row['shipment_id'],'accounted':int(row['accounted']),'received':int(row['received']),
            'good':int(row['good']),'damage':int(row['damage']),'occurred_at':datetime.fromisoformat(row['occurred_at'])}
        record=existing.get(external)
        if record:
            for key,value in values.items():setattr(record,key,value)
        else:session.add(Ack(source_receipt_id=external,**values))
    # Projection removals reflect an authorized source reversal, never a stock write.
    for external,record in existing.items():
        if external not in seen:session.delete(record)
