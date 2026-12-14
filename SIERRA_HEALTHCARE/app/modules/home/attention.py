"""Counts and destinations derive from the same scoped, relational queue query."""
from datetime import timedelta
from flask import url_for
from sqlalchemy import select,func,literal,union_all,exists
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workflow_actionability import action_required_predicate
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.modules.tasks.models import Task
from SIERRA_HEALTHCARE.app.modules.tasks.assignments import assigned_task_predicate
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest,DELIVERY_REQUEST_PENDING,DELIVERY_REQUEST_PENDING_WAREHOUSE,DELIVERY_REQUEST_AWAITING_RESPONSE,DELIVERY_REQUEST_REVISION
from SIERRA_HEALTHCARE.app.modules.operations.approval_models import SalesOrderApproval
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt,InventoryStockRemoval
from SIERRA_HEALTHCARE.app.modules.home.ui_preferences import read_preferences


def allowed_categories(user):
    can=lambda key:module_permissions(user,key).view
    result=[{'key':'tasks','label':'Open tasks','icon':'tasks','tone':'warning'}]
    def add(key,label,icon='warning',tone='warning'):result.append(dict(key=key,label=label,icon=icon,tone=tone))
    if can('warehouse_delivery_requests'):
        add('delivery_warehouse','Delivery Requests awaiting Warehouse response','delivery')
        add('delivery_revision','Delivery Requests returned for correction','delivery')
    if can('operations_delivery_request'):add('delivery_response','Warehouse replies awaiting your approval','delivery')
    if can('operations_order_tracking'):
        add('sales_approval','Pending Sales Order approvals' if user.is_admin else 'My pending Sales Order approvals','purchase-order')
        from SIERRA_HEALTHCARE.app.modules.notifications.new_pos import eligible_sales_user
        if eligible_sales_user(user):add('new_sales_pos','New Purchase Orders Added','purchase-order','info')
    if can('procurement_purchase_orders') or can('procurement_my_orders'):add('procurement','Procurement requests awaiting action','purchase-order')
    if can('procurement_upcoming_shipments'):add('shipments','Unfinished shipments','shipment','info')
    if can('procurement_upcoming_shipments'):add('shipment_late','Shipments past ETA','shipment','danger')
    if can('warehouse_receipt'):
        add('receiving','Shipments awaiting receiving','receiving')
        add('factory_receiving','Local deliveries awaiting receiving','receiving')
    if module_permissions(user,'pending_allocation').edit:add('allocation','Pending allocations','allocation')
    if can('inventory'):
        add('inventory_flag','Flagged inventory','warning','danger')
        add('inventory_expiry','Inventory expiring within 30 days','warning','danger')
        add('inventory_expired','Expired inventory','warning','danger')
        add('inventory_sfda','Stock awaiting SFDA clearance','warning')
    if can('invoices'):add('invoice_asn','Invoices missing ASN','invoice')
    return result


def queue_statement(user,key,*,inventory_receipts_with_stock=None):
    if key not in {c['key'] for c in allowed_categories(user)}:raise PermissionError('This attention category is not authorized.')
    if key=='new_sales_pos':
        from SIERRA_HEALTHCARE.app.modules.notifications.new_pos import new_po_visible_predicate, process_pending_new_pos
        from SIERRA_HEALTHCARE.app.modules.notifications.models import Notification
        process_pending_new_pos()
        return select(Notification.id.label('id'),Notification.reference.label('reference'),Notification.title.label('description')).where(new_po_visible_predicate(user))
    if key=='tasks':return select(Task.id.label('id'),Task.task_ref.label('reference'),Task.title.label('description')).where(assigned_task_predicate(user.id),action_required_predicate('tasks',Task.status))
    if key.startswith('delivery_'):
        if key=='delivery_response':
            from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import operations_delivery_request_statement
            return operations_delivery_request_statement(user=user,status=DELIVERY_REQUEST_AWAITING_RESPONSE).with_only_columns(
                DeliveryRequest.id.label('id'),DeliveryRequest.request_ref.label('reference'),DeliveryRequest.status.label('description')
            ).where(DeliveryRequest.requested_by_user_id==user.id).order_by(None)
        states={'delivery_warehouse':(DELIVERY_REQUEST_PENDING,DELIVERY_REQUEST_PENDING_WAREHOUSE),'delivery_revision':(DELIVERY_REQUEST_REVISION,),'delivery_response':(DELIVERY_REQUEST_AWAITING_RESPONSE,)}
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import delivery_request_statement
        stmt=delivery_request_statement(user=user).with_only_columns(DeliveryRequest.id.label('id'),DeliveryRequest.request_ref.label('reference'),DeliveryRequest.status.label('description')).where(DeliveryRequest.status.in_(states[key])).order_by(None)
        return stmt
    if key=='sales_approval':
        stmt=select(SalesOrderApproval.id.label('id'),SalesOrderApproval.request_ref.label('reference'),SalesOrderApproval.po_number.label('description')).where(SalesOrderApproval.status=='PENDING')
        if not user.is_admin:stmt=stmt.where(SalesOrderApproval.requester_id==user.id)
        return stmt
    if key=='procurement':
        stmt=select(PurchaseOrder.id.label('id'),PurchaseOrder.po_ref.label('reference'),PurchaseOrder.status.label('description')).where(action_required_predicate('purchase_orders',PurchaseOrder.status))
        if not module_permissions(user,'procurement_purchase_orders').view:
            from SIERRA_HEALTHCARE.app.modules.delivery_requests.access import order_request_owner_ids
            stmt=stmt.where(PurchaseOrder.requester_id.in_(order_request_owner_ids(user)))
        return stmt
    if key in {'shipments','shipment_late','receiving'}:
        if key=='receiving':
            from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.queries import warehouse_receipt_queue_statement
            return warehouse_receipt_queue_statement(status='ACTION_REQUIRED').with_only_columns(
                Shipment.id.label('id'),Shipment.shipment_ref.label('reference'),Shipment.status.label('description')
            ).order_by(None)
        stmt=select(Shipment.id.label('id'),Shipment.shipment_ref.label('reference'),Shipment.status.label('description')).where(Shipment.is_active.is_(True))
        if key=='shipment_late':return stmt.where(Shipment.status=='IN_TRANSIT',Shipment.expected_arrival_date<business_today())
        return stmt.where(action_required_predicate('shipments',Shipment.status))
    if key=='allocation':
        from SIERRA_HEALTHCARE.app.modules.inventory.queries import pending_allocation_lines_statement
        from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt,InboundReceiptLine
        from SIERRA_HEALTHCARE.app.modules.items.models import Item
        return pending_allocation_lines_statement().with_only_columns(InboundReceiptLine.id.label('id'),InboundReceipt.receipt_ref.label('reference'),Item.item_name.label('description')).order_by(None)
    if key.startswith('inventory_'):
        from SIERRA_HEALTHCARE.app.modules.inventory.queries import inventory_list_statement
        filters = {'flag_status':'ACTIVE'} if key=='inventory_flag' else {'sfda_status':'PENDING'} if key=='inventory_sfda' else {}
        stmt = inventory_list_statement(**filters).with_only_columns(InventoryReceipt.id.label('id'),InventoryReceipt.display_reference.label('reference'),InventoryReceipt.batch.label('description')).order_by(None)
        if key=='inventory_expiry': return stmt.where(InventoryReceipt.exp_date>=business_today(),InventoryReceipt.exp_date<=business_today()+timedelta(days=30))
        if key=='inventory_expired': return stmt.where(InventoryReceipt.exp_date<business_today())
        return stmt
    if key=='factory_receiving':
        from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.local_factory import incoming_dispatch_statement
        queue=incoming_dispatch_statement().order_by(None).subquery()
        return select(queue.c.dispatch_line_id.label('id'),queue.c.dispatch_ref.label('reference'),queue.c.item_name.label('description'))
    if key=='invoice_asn':
        from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice
        from SIERRA_HEALTHCARE.app.modules.invoices.queries import invoice_list_statement
        return invoice_list_statement(user, {'status':'ACTIVE','missing':'asn'}).with_only_columns(Invoice.id.label('id'),Invoice.invoice_number.label('reference'),literal('ASN required').label('description')).order_by(None)
    raise ValueError('Unknown attention category.')


def record_url(user,key,record_id):
    if key=='new_sales_pos':return url_for('notifications.new_purchase_orders')
    if key=='factory_receiving':
        from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderDispatchLine
        row=db.session.get(PurchaseOrderDispatchLine,record_id)
        return url_for('local_factory_receiving.local_order_details',po_id=row.purchase_order_id,dispatch_line_id=record_id)
    if key=='tasks':return url_for('tasks.task_details',task_id=record_id)
    if key=='delivery_response':return url_for('delivery_requests.operations_request_details',request_id=record_id,_anchor='warehouse-response')
    if key=='delivery_revision' and module_permissions(user,'warehouse_delivery_requests').edit:return url_for('delivery_requests.prepare_offer',request_id=record_id)
    if key.startswith('delivery_'):return url_for('delivery_requests.request_details',request_id=record_id)
    if key=='sales_approval':return url_for('operations.approval_details',request_id=record_id)
    if key=='procurement':return url_for('procurement.purchase_orders' if module_permissions(user,'procurement_purchase_orders').view else 'procurement.my_orders',open=record_id)
    if key=='receiving' or (key=='shipment_late' and not module_permissions(user,'procurement_upcoming_shipments').view):return url_for('warehouse_receipts.list_receipts',open_shipment=record_id)
    if key in {'shipments','shipment_late'}:return url_for('shipments.upcoming_shipments',open=record_id)
    if key=='allocation':return url_for('inventory.allocate_pending_line',line_id=record_id)
    if key.startswith('inventory_'):return url_for('inventory.list_inventory',open_inventory=record_id)
    if key=='invoice_asn':return url_for('invoices.invoice_details',invoice_id=record_id)
    raise ValueError('Unknown attention destination.')


def attention_payload(user):
    categories=allowed_categories(user);lookup={r['key']:r for r in categories}
    settings=read_preferences(user).get('attention') or {'categories':list(lookup),'limit':10}
    settings={**settings,'categories':[k for k in settings['categories'] if k in lookup]}
    keys=settings['categories'][:settings['limit']]
    aggregates=[]
    shared_stock=None
    if any(key.startswith('inventory_') for key in keys):
        from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery
        balance=operational_location_balance_subquery('attention_shared_stock')
        shared_stock=select(balance.c.receipt_id).where(balance.c.remaining_qty>0).distinct().cte('attention_receipts_with_stock').prefix_with('MATERIALIZED',dialect='postgresql')
    for key in keys:
        queue=queue_statement(user,key,inventory_receipts_with_stock=shared_stock).subquery()
        aggregates.append(select(literal(key).label('key'),func.count().label('count'),func.min(queue.c.id).label('only_id')).select_from(queue))
    counts={r.key:r for r in db.session.execute(union_all(*aggregates))} if aggregates else {}
    rows=[]
    for key in keys:
        count=int(counts[key].count);url=None
        if key=='new_sales_pos' and count:url=url_for('notifications.new_purchase_orders')
        elif count==1:url=record_url(user,key,counts[key].only_id)
        elif count>1:url=url_for('home.attention_queue',category=key)
        detail='No records require action.' if not count else 'Open the exact record.' if count==1 else 'Open matching records.'
        if key=='new_sales_pos' and count:detail=f'{count} new PO' + (' is' if count==1 else 's are') + ' available for review.'
        rows.append({**lookup[key],'count':count,'target_url':url,'detail':detail})
    return {'kind':'attention','items':rows,'categories':categories,'settings':settings}
