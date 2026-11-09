"""Destination-side integration guards and ordinary authorized notifications."""
from sqlalchemy import select,func
from .database import target


def validate_received_commitments(session,po_id,envelope):
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderLine,SupplierResponse,SupplierResponseLine,PurchaseOrderDispatch
    from SIERRA_HEALTHCARE.app.modules.procurement.receiving_balance import commitment_totals_by_po_line
    from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
    ids=select(PurchaseOrderLine.id).where(PurchaseOrderLine.purchase_order_id==po_id)
    commitments=commitment_totals_by_po_line(ids,po_ids=(po_id,))
    invalid=session.execute(select(SupplierResponseLine.purchase_order_line_id).join(SupplierResponse).join(
        commitments,commitments.c.line_id==SupplierResponseLine.purchase_order_line_id).where(
        SupplierResponse.purchase_order_id==po_id,SupplierResponseLine.response_recorded.is_(True),
        SupplierResponseLine.approved_qty < commitments.c.committed).limit(1)).first()
    if invalid:raise ValueError('Factory confirmation is below authoritative Healthcare dispatch/receipt commitments. Reconcile the event; no partial changes were applied.')
    invalid_void=session.scalar(select(WarehouseReceipt.id).join(PurchaseOrderDispatch,PurchaseOrderDispatch.id==WarehouseReceipt.dispatch_id).where(
        PurchaseOrderDispatch.purchase_order_id==po_id,PurchaseOrderDispatch.is_active.is_(False)).limit(1))
    if invalid_void:raise ValueError('Healthcare has received this dispatch. A stale Factory cancellation cannot reverse it.')


def synchronize_healthcare_shortfalls(session,po,envelope,resolved):
    from SIERRA_HEALTHCARE.app.modules.factory.accepted_response import locked_response_state,sync_factory_shortfalls
    from SIERRA_HEALTHCARE.app.modules.procurement.models import SupplierResponseLine
    from SIERRA_HEALTHCARE.app.core.timezone import utcnow
    changed=[resolved[(r['origin'],r['table'],int(r['external_id']))] for r in envelope['records']
             if r['table']=='supplier_response_lines' and r['changed']]
    if not changed:return
    state=locked_response_state(po)
    proposed={}
    for row in session.scalars(select(SupplierResponseLine).where(SupplierResponseLine.id.in_(changed))):
        if not row.response_recorded:continue
        sf=state['shortfalls'].get(row.purchase_order_line_id)
        if sf and sf.status=='REORDERED' and sf.confirmed_qty!=row.approved_qty:
            raise ValueError('Healthcare already reordered this shortfall. The Factory revision requires Procurement reconciliation.')
        proposed[row.purchase_order_line_id]={'quantity':int(row.approved_qty)}
    sync_factory_shortfalls(po=po,state=state,proposed=proposed,now=utcnow())


def notify_destination(session,po,envelope,resolved):
    if envelope.get('transition'):return  # preserve history without flooding everyone with old alerts
    from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_event,emit_permission_event
    from SIERRA_HEALTHCARE.app.modules.factory.routing import factory_recipient_ids
    rows=[r for r in envelope['records'] if r['changed']]
    if target()=='life':
        from SIERRA_HEALTHCARE.app.modules.factory.services import notify_factory_issue
        if any(r['table'] in ('purchase_order_lines','factory_purchase_order_documents') for r in rows):
            # Local actor IDs and local PO references go into local notifications.
            notify_factory_issue(po,po.updated_by or po.created_by,int(po.issued_version),[r.id for r in po.lines])
        if any(r['table']=='factory_quantity_decisions' for r in rows):
            emit_event(event_code='FACTORY_QUANTITY_REQUESTER_DECISION',user_ids=factory_recipient_ids(po.supplier_id,permission_keys=('factory_order_requests','factory_confirmed_orders')),
                message=f'{po.po_ref}: Healthcare requester decision received.',source_type='PURCHASE_ORDER',source_id=po.id,
                target_action='FACTORY_ORDER',event_key='intercompany:'+envelope['event_id'],reference=po.po_ref)
        return
    from SIERRA_HEALTHCARE.app.modules.factory.lifecycle_models import FactoryOrderAction
    from SIERRA_HEALTHCARE.app.modules.factory.lifecycle import _notify_procurement
    from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_models import SupplierConfirmationEvent
    from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_service import _queue_notifications
    from SIERRA_HEALTHCARE.app.modules.factory.proposal_models import FactoryQuantityProposal
    for row in rows:
        key=(row['origin'],row['table'],int(row['external_id']));local=resolved.get(key)
        if row['table']=='factory_order_actions' and local:
            action=session.get(FactoryOrderAction,local)
            if action.action in ('ACCEPT','REJECT','SEND_FOR_EDIT'):_notify_procurement(po,action,action.actor_id)
        elif row['table']=='supplier_confirmation_events' and local:
            event=session.get(SupplierConfirmationEvent,local);_queue_notifications(po,event,event.actor_id)
        elif row['table']=='factory_quantity_proposals' and local:
            proposal=session.get(FactoryQuantityProposal,local)
            if proposal.status=='PENDING':
                emit_event(event_code='FACTORY_QUANTITY_APPROVAL_REQUIRED',user_ids=(po.requester_id,),
                    message=f'{po.po_ref}: Factory quantity differences need your decision.',source_type='PURCHASE_ORDER',source_id=po.id,
                    target_action='PROCUREMENT_MY_ORDER',event_key=f'intercompany-proposal:{local}',reference=po.po_ref,
                    permission_key='procurement_my_orders')
        elif row['table']=='purchase_order_dispatches' and local:
            from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderDispatch
            dispatch=session.get(PurchaseOrderDispatch,local)
            if dispatch.is_active:
                emit_permission_event(event_code='FACTORY_LOCAL_DISPATCHED',permission_key='warehouse_receipt',capability='edit',
                    message=f'{po.po_ref}: Factory dispatch {dispatch.dispatch_ref} is awaiting physical receipt.',source_type='PURCHASE_ORDER',source_id=po.id,
                    target_action='LOCAL_FACTORY_RECEIPT',event_key=f'intercompany-dispatch:{local}',reference=dispatch.dispatch_ref)
