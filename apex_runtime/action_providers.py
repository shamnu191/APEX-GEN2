"""Registration of current business responsibilities, never notification counts.

Every query projects an existing authorized action unit. Destination lists call
filter_statement with the registered entity key before their normal pagination.
A workflow can extend this catalog with register(ActionProvider(...)); direct
module filters and bounded committed-source reconciliation reuse its predicate.
Global bell/reminder requests never build or execute these source queries.
"""
from functools import partial
from sqlalchemy import and_, case, exists, false, func, literal, or_, select
from .action_registry import ActionProvider

BOTH = ('healthcare', 'life')
HC = ('healthcare',)
LIFE = ('life',)


def columns(identifier, reference, status, stamp, *, navigation=None, cycle=None, responsible=None, **extra):
    return [identifier.label('id'), (identifier if navigation is None else navigation).label('navigation_id'),
        reference.label('reference'), status.label('status'),
        (literal('Authorized team') if responsible is None else responsible).label('responsible'),
        (literal(1) if cycle is None else cycle).label('cycle'), stamp.label('stamp'),
        *(value.label(key) for key, value in extra.items())]


def tasks(ctx, review=False):
    m = ctx.module('modules.tasks.models'); Task=m.Task
    if review:
        predicate = and_(Task.created_by_user_id == ctx.user.id, Task.status == 'RESOLVED')
    else:
        predicate = and_(ctx.module('modules.tasks.assignments').assigned_task_predicate(ctx.user.id),
            Task.status.in_(('OPEN', 'IN_PROGRESS')))
    return select(*columns(Task.id, Task.task_ref, Task.status, Task.updated_at,
        cycle=Task.assignment_version, responsible=literal('You'))).where(predicate)


def drq_predicate(ctx, group):
    if ctx.workspace == 'healthcare':
        return ctx.module('modules.delivery_requests.attention').actionable_predicate(ctx.user, group)
    m = ctx.module('modules.delivery_requests.models'); D=m.DeliveryRequest; O=m.DeliveryRequestOffer
    a = ctx.module('modules.delivery_requests.approval_services'); A=ctx.module('modules.delivery_requests.approval_models').DeliveryRequestApproval
    B=ctx.module('modules.operations.models').OperationsBookingHeader
    current=exists(select(O.id).where(O.delivery_request_id==D.id,literal(True))).correlate(D)
    unbooked=~exists(select(B.id).where(B.source_delivery_request_id==D.id)).correlate(D)
    scope=a.full_request_scope_predicate(ctx.user)
    if group=='sales':
        if not ctx.permitted('operations_delivery_request','view'):return false()
        reply=exists(select(O.id).where(O.delivery_request_id==D.id,
            O.status=='AWAITING_RESPONSE',or_(O.expires_at.is_(None),O.expires_at>ctx.module('core.timezone').utcnow()))).correlate(D)
        if not ctx.permitted('operations_delivery_request'):reply=false()
        returned=and_(D.status=='RETURNED_FOR_EDIT',~current,unbooked,
            exists(select(A.id).where(A.delivery_request_id==D.id,A.status=='RETURNED')).correlate(D))
        if not ctx.permitted('operations_order_tracking','view') or not any(ctx.permitted(k) for k in ('operations_delivery_request','operations_order_tracking')):returned=false()
        return and_(scope,D.requested_by_user_id==ctx.user.id,or_(and_(D.status==m.DELIVERY_REQUEST_AWAITING_RESPONSE,reply),returned))
    if group=='approval':
        permissions=a.approval_permissions(ctx.user)
        if not permissions['view'] or not any(permissions[k] for k in ('approve','reject','return_for_edit')):return false()
        return and_(scope,~current,unbooked,D.status=='PENDING_DELIVERY_APPROVAL',exists(select(A.id).where(A.delivery_request_id==D.id,A.status=='PENDING')).correlate(D))
    if not ctx.permitted('warehouse_delivery_requests') or ctx.module('modules.operations.sales_scope').scope_for_user(ctx.user).restricted:return false()
    revision=exists(select(O.id).where(O.delivery_request_id==D.id,O.status=='CHANGES_REQUESTED')).correlate(D)
    return and_(scope,unbooked,a.warehouse_approved_predicate(),or_(and_(D.status.in_(('PENDING','PENDING_WAREHOUSE_REVIEW')),~current),and_(D.status=='AWAITING_WAREHOUSE_REVISION',revision)))


def drq(ctx, group):
    D=ctx.module('modules.delivery_requests.models').DeliveryRequest
    # Returning an empty authorized query is harmless; permission loss can never
    # fall back to a broader unfiltered queue.
    allowed={'sales':ctx.permitted('operations_delivery_request','view'),
        'approval':ctx.module('modules.delivery_requests.approval_services').approval_permissions(ctx.user)['view'],
        'asn':ctx.workspace=='healthcare' and ctx.permitted('operations_asn_requests'),
        'warehouse':ctx.permitted('warehouse_delivery_requests')}
    if not allowed[group]:return None
    return select(*columns(D.id,D.request_ref,D.status,D.updated_at,cycle=getattr(D,'workflow_cycle',literal(1)),
        responsible=literal('You' if group=='sales' else 'Authorized approver' if group=='approval' else 'ASN coordinator' if group=='asn' else 'Warehouse'))).where(drq_predicate(ctx,group))


def confirmation_stages(ctx):
    canonical=ctx.module('modules.procurement.confirmation_queries')
    if ctx.workspace=='healthcare':
        return canonical.confirmation_stage_lines_statement(ctx.source_ids('po'))
    rows=canonical.confirmation_lines_statement(ctx.source_ids('po')).subquery('action_life_answers')
    m=ctx.module('modules.factory.proposal_models'); H=m.FactoryQuantityProposal; L=m.FactoryQuantityProposalLine
    proposals=select(L.purchase_order_line_id.label('line_id'),H.status).join(H,H.id==L.proposal_id).where(L.is_current.is_(True)).subquery('action_life_proposals')
    active=rows.c.ordered>0
    buyer=and_(active,func.coalesce(proposals.c.status=='PENDING',False))
    revision=and_(active,func.coalesce(proposals.c.status.in_(('REJECTED','CHANGES_REQUESTED')),False))
    unresolved=and_(active,or_(~rows.c.responded,buyer,revision))
    code=case((~active,'INACTIVE'),(buyer,'AWAITING_REQUESTER_APPROVAL'),(revision,'REVISION_REQUIRED'),
        (~rows.c.responded,'WAITING'),(rows.c.confirmed==0,'UNABLE_TO_SUPPLY'),(rows.c.shortfall>0,'SHORTFALL'),else_='CONFIRMED')
    return select(rows,unresolved.label('unresolved'),code.label('stage_status')).outerjoin(proposals,proposals.c.line_id==rows.c.line_id)


def procurement(ctx, kind):
    m=ctx.module('modules.procurement.models'); P=m.PurchaseOrder; L=m.PurchaseOrderLine
    q=ctx.module('modules.procurement.queries')
    if kind=='issue':
        if not any(ctx.permitted(k) for k in ('procurement_pending_orders','procurement_purchase_orders')):return None
    elif kind in ('proposal','correction'):
        if not any(ctx.permitted(k) for k in ('procurement_my_orders','procurement_create_po','procurement_purchase_orders')):return None
    else:
        keys={'cancellation':('procurement_open_orders',), 'shortfall':('procurement_shortfall_orders',),
              'confirmation':('procurement_pending_orders','procurement_purchase_orders'), 'etd':('procurement_open_orders',)}[kind]
        if not any(ctx.permitted(key) for key in keys):return None
    if kind=='proposal':
        F=ctx.module('modules.factory.proposal_models').FactoryQuantityProposal
        return select(*columns(F.id,P.po_ref,F.status,F.updated_at,navigation=F.id,cycle=F.document_version,
            responsible=literal('You'),parent_id=P.id)).join(P,P.id==F.purchase_order_id).where(
            P.requester_id==ctx.user.id,F.status=='PENDING',P.status!='CANCELLED')
    if kind=='correction':
        F=ctx.module('modules.factory.lifecycle_models').FactoryOrderRequest
        return select(*columns(P.id,P.po_ref,F.review_status,F.updated_at,cycle=P.document_version,responsible=literal('You'))).join(F,F.purchase_order_id==P.id).where(
            P.requester_id==ctx.user.id,P.status!='CANCELLED',F.review_status=='EDIT_REQUESTED')
    if kind=='issue':
        return select(*columns(P.id,P.po_ref,P.status,P.updated_at,cycle=P.document_version,responsible=literal('You'))).where(
            P.requester_id==ctx.user.id,P.status.in_(('DRAFT','EMAIL_FAILED')),P.issued_version==0)
    if kind=='cancellation':
        C=m.PurchaseOrderCancellationRequest
        return select(*columns(C.id,C.request_ref,C.status,C.created_at,navigation=C.id,parent_id=C.purchase_order_id)).where(C.status=='PENDING')
    if kind=='shortfall':
        S=m.PurchaseOrderShortfall
        eligible=q.purchase_order_shortfalls_statement(status='OPEN').order_by(None).with_only_columns(S.id)
        return select(*columns(S.id,S.shortfall_ref,S.status,S.updated_at,navigation=S.id,parent_id=S.purchase_order_id)).where(S.id.in_(eligible))
    if kind=='confirmation':
        stage=ctx.cached('confirmation_stages',lambda:confirmation_stages(ctx).cte('actions_confirmation_stages'))
        return select(*columns(P.id,P.po_ref,literal('Supplier confirmation pending'),P.updated_at,cycle=P.document_version)).where(
            ~P.status.in_(('CANCELLED','CANCELLATION_REQUESTED','DRAFT','EMAIL_FAILED')),~q._pending_cancellation_exists(),
            exists(select(stage.c.line_id).join(L,L.id==stage.c.line_id).where(stage.c.po_id==P.id,
                stage.c.stage_status.in_(('WAITING','REVISION_REQUIRED')),L.procurement_route=='INTERNATIONAL')))
    if kind=='etd':
        progress=ctx.cached('open_progress',lambda:ctx.module('modules.procurement.open_progress').progress_lines_statement(ctx.source_ids('po'), cte_prefix='actions_progress_').cte('actions_open_progress'))
        return select(*columns(P.id,P.po_ref,literal('ETD Review'),P.updated_at,cycle=P.document_version)).where(
            ~P.status.in_(('CANCELLED','CLOSED')),exists(select(progress.c.line_id).where(progress.c.po_id==P.id,progress.c.review.is_(True))))


def ready_stage(ctx):
    if not ctx.permitted('procurement_ready_to_ship','view') or not ctx.permitted('procurement_ready_stage') or not ctx.permitted('procurement_open_orders'):
        return None
    P=ctx.module('modules.procurement.models').PurchaseOrder
    ready=ctx.module('modules.procurement.ready_queries')
    capacity=ctx.cached('procurement_stage_capacity',lambda:ready.authoritative_line_values(po_ids=ctx.source_ids('po')).cte('actions_procurement_stage_capacity'))
    line_model=ctx.module('modules.procurement.models').PurchaseOrderLine
    line_scope=select(line_model.id).where(line_model.purchase_order_id.in_(ctx.source_ids('po'))) if ctx.source_ids('po') else None
    reserved=ctx.cached('procurement_stage_reserved',lambda:ready.raw_ready_by_po_line(line_scope))
    pending=select(capacity.c.po_id).outerjoin(reserved,reserved.c.line_id==capacity.c.line_id).where(
        capacity.c.workflow=='INTERNATIONAL',capacity.c.eligible.is_(True),
        capacity.c.remaining_capacity>func.coalesce(reserved.c.raw_ready_qty,0))
    # The existing Add Ready Quantities form operates within one parent order.
    return select(*columns(P.id,P.po_ref,literal('Ready to stage'),P.updated_at,cycle=P.issued_version)).where(P.id.in_(pending)).distinct(P.id)


def ready_pending(ctx, rows, review=False):
    return rows.raw_ready_qty>rows.active_ready_qty if review else and_(rows.active_ready_qty>0,rows.can_dispatch.is_(True))


def ready(ctx, review=False):
    if not ctx.permitted('procurement_ready_to_ship','view'):return None
    required='procurement_ready_release' if review else 'procurement_ready_dispatch'
    if not ctx.permitted(required):return None
    service=ctx.module('modules.procurement.ready_service')
    lines=ctx.module('modules.procurement.models').PurchaseOrderLine
    scope=select(lines.id).where(lines.purchase_order_id.in_(ctx.source_ids('po'))) if ctx.source_ids('po') else None
    rows=ctx.cached('ready_entries',lambda:service.list_statement(ctx.user,status='ALL',po_line_ids=scope).order_by(None).cte('actions_ready_entries'))
    if review and not ctx.permitted('procurement_open_orders'):return None
    return select(*columns(rows.c.ready_line_id,rows.c.ready_ref,literal('Review Required' if review else 'Ready to dispatch'),rows.c.staged_at,
        navigation=rows.c.ready_line_id,cycle=rows.c.document_version,parent_id=rows.c.po_id)).where(ready_pending(ctx,rows.c,review))


def shipments(ctx):
    if not ctx.permitted('procurement_upcoming_shipments'):return None
    m=ctx.module('modules.shipments.models'); S=m.Shipment
    D=ctx.module('modules.procurement.models').PurchaseOrderDispatch
    today=ctx.module('core.timezone').business_today()
    # A newly dispatched consignment needs movement confirmation; an in-transit
    # consignment is actionable when due, not on every ordinary transit day.
    condition=or_(S.status=='DISPATCHED',S.status=='ARRIVED_AT_PORT',
        and_(S.status=='IN_TRANSIT',S.expected_arrival_date<=today))
    return select(*columns(S.id,S.shipment_ref,S.status,S.updated_at)).join(D,D.id==S.dispatch_id).where(S.is_active.is_(True),D.is_active.is_(True),condition)


def receiving(ctx):
    if not ctx.permitted('warehouse_receipt'):return None
    m=ctx.module('modules.shipments.models'); S=m.Shipment; R=m.WarehouseReceipt
    D=ctx.module('modules.procurement.models').PurchaseOrderDispatch
    totals=select(R.shipment_id,func.sum(R.received_qty).label('received')).group_by(R.shipment_id).subquery('actions_received')
    statement = select(*columns(S.id,S.shipment_ref,literal('Awaiting receipt'),S.updated_at)).join(D,D.id==S.dispatch_id).outerjoin(totals,totals.c.shipment_id==S.id).where(
        S.is_active.is_(True),D.is_active.is_(True),S.status.in_(('CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')),
        func.coalesce(totals.c.received,0)<S.shipped_qty)
    if ctx.workspace == 'life':
        statement = statement.where(S.arrival_workspace == 'life')
    return statement


def incoming_receiving(ctx):
    if not ctx.permitted('warehouse_receipt'):return None
    H = ctx.module('modules.warehouse_receipts.intercompany_models').IncomingShipment
    return select(*columns(H.id,H.source_reference,
        case((H.arrival_date.is_(None),'Awaiting arrival'),else_='Awaiting receipt'),
        H.updated_at,cycle=H.route_version)).where(H.status=='ACTIVE',
        or_(and_(H.physical_status=='CLEARED_FROM_PORT',H.verification['ready'].as_boolean().is_(True)),
            H.physical_status=='ARRIVED_AT_WAREHOUSE'))


def allocation(ctx):
    if not ctx.permitted('pending_allocation'):return None
    m=ctx.module('modules.inventory.models'); L=m.InboundReceiptLine; R=m.InboundReceipt
    kwargs={'uid':ctx.user.id} if ctx.workspace=='life' else {}
    eligible=ctx.module('modules.inventory.queries').pending_allocation_lines_statement(**kwargs).order_by(None).with_only_columns(L.id)
    return select(*columns(L.id,R.receipt_ref,literal('Pending allocation'),L.updated_at)).join(R,R.id==L.inbound_receipt_id).where(L.id.in_(eligible))


def sales_approval(ctx):
    if not ctx.user.is_admin or not ctx.permitted('operations_order_tracking','view'):return None
    M=ctx.module('modules.operations.approval_models').SalesOrderApproval
    eligible=ctx.module('modules.operations.approval_services').approval_statement(ctx.user).order_by(None).with_only_columns(M.id)
    return select(*columns(M.id,M.request_ref,M.status,M.created_at,cycle=M.version)).where(M.id.in_(eligible),M.status=='PENDING')


def quarantine(ctx):
    if not ctx.permitted('flow_quality'):
        return None
    ops=ctx.module('modules.flow.production')
    B=ops.Batch
    return select(*columns(B.id,B.batch_number,literal('Quarantine'),B.quarantine_at)).where(
        ~B.is_run,B.status=='COMPLETED',B.produced_qty>B.released_qty+B.rejected_qty,
        ops.visible_batches('quality',uid=ctx.user.id))


def dispatch_requests(ctx):
    if not (ctx.permitted('flow_dispatch_requests','view') and ctx.permitted('flow_shipping')):
        return None
    d=ctx.module('modules.flow.delivery')
    R=d.FactoryDeliveryRequest
    legal=select(d.Work.id).where(d.work_scope(ctx.user.id)).correlate(None)
    stmt,remaining=d._request_statement(legal)
    return stmt.with_only_columns(*columns(R.id,R.source_reference,literal('Pending dispatch'),R.created_at)).where(
        R.state=='ACCEPTED',remaining>0)


def sample_approval(ctx):
    service = ctx.module('modules.damage_samples.services')
    R = service.Record
    return select(*columns(R.id, R.reference, R.status, R.created_at)).where(
        R.status == 'PENDING', service.review_scope(ctx.user))


def stock_adjustment(ctx):
    A=ctx.module('modules.stock_adjustment.models').Adjustment
    review=ctx.module('modules.stock_adjustment.services').review_scope(ctx.user)
    return select(*columns(A.id,A.reference,A.status,A.created_at)).where(A.status=='PENDING',review)


def register_defaults(register):
    def add(identifier, module_id, module, action, query, endpoint, record_endpoint=None, argument='open', targets=None, workspaces=BOTH, permission=(), params=None, unit='records', record_params=None, domain='business', destination_predicates=None):
        register(ActionProvider(identifier,workspaces,module_id,module,action,module_id,tuple(permission),query,endpoint,
            record_endpoint or endpoint,argument,targets or {},params or {},record_params or {},unit,domain=domain,destination_predicates=destination_predicates or {}))
    add('flow.quarantine','warehouse','Quarantine','Review quarantined stock',
        quarantine,'flow.quality',argument='batch_id',targets={'flow_batch':'id'},
        permission=('flow_quality',),workspaces=LIFE,domain='factory')
    add('flow.dispatch_request','warehouse','Warehouse','Fulfill Dispatch Requests',
        dispatch_requests,'flow.dispatch_requests',argument='selected',targets={'flow_delivery_request':'id'},
        permission=('flow_dispatch_requests','flow_shipping'),workspaces=LIFE,domain='factory')
    import os
    if os.getenv('APEX_ROLLOUT_STAGE','').strip().lower()!='bridge':
        add('damage_samples.approval','inventory','Inventory','Approve sample requests',
            sample_approval,'damage_samples.index','damage_samples.detail','record_id',
            {'damage_samples':'id'},workspaces=HC,permission=('damage_samples',))
        add('stock_adjustment.approval','inventory','Inventory','Approve stock adjustments',
            stock_adjustment,'stock_adjustment.index','stock_adjustment.detail','adjustment_id',
            {'stock_adjustment':'id'},permission=('stock_adjustment',))
    add('tasks.assigned','tasks','Tasks','Complete assigned tasks',tasks,'tasks.list_tasks','tasks.task_details','task_id',{'task':'id'},params={'tab':'mine'})
    add('tasks.review','tasks','Tasks','Review resolved tasks',partial(tasks,review=True),'tasks.list_tasks','tasks.task_details','task_id',{'task':'id'},params={'tab':'created'})
    add('delivery_requests.asn','delivery_requests','ASN Booking Request','Respond to ASN requests',partial(drq,group='asn'),'delivery_requests.asn_coordinator','delivery_requests.asn_coordinator','request_id',{'delivery_request':'id'},workspaces=HC,permission=('operations_asn_requests',))
    for group,label,endpoint,detail in (
        ('sales','Reply to Warehouse / revise returned requests','delivery_requests.operations_requests','delivery_requests.operations_request_details'),
        ('approval','Approve Delivery Requests','delivery_requests.approval_list','delivery_requests.approval_details'),
        ('warehouse','Review / prepare Warehouse response','delivery_requests.list_requests','delivery_requests.request_details')):
        add('delivery_requests.'+group,'delivery_requests','Delivery Requests',label,partial(drq,group=group),endpoint,detail,'request_id',{'delivery_request':'id'},workspaces=HC,permission=('operations_delivery_request' if group=='sales' else 'delivery_request_approval' if group=='approval' else 'warehouse_delivery_requests',))
    for kind,label,endpoint,detail,arg,targets in (
        ('confirmation','Record Supplier confirmations',('procurement.pending_orders','procurement.purchase_orders'),None,'open',{'purchase_order':'id'}),
        ('proposal','Review Factory quantity proposals',('procurement.my_orders','procurement.purchase_orders','procurement.pending_orders','procurement.open_orders'),'factory_proposals.proposal_details','proposal_id',{'purchase_order':'parent_id'}),
        ('correction','Correct Factory Purchase Orders',('procurement.my_orders','procurement.purchase_orders'),'procurement_returned.editor','po_id',{'purchase_order':'id'}),
        ('issue','Issue saved Purchase Orders',('procurement.purchase_orders','procurement.pending_orders','procurement.my_orders'),None,'open',{'purchase_order':'id'}),
        ('cancellation','Review cancellation requests',('procurement.purchase_orders','procurement.open_orders'),'procurement.review_cancellation_page','request_id',{'purchase_order':'parent_id'}),
        ('shortfall','Resolve Supplier shortfalls','procurement.shortfall_orders',None,'open_shortfall',{'shortfall':'id','purchase_order':'parent_id'}),
        ('etd','Review overdue ETDs','procurement.open_orders',None,'open',{'purchase_order':'id'})):
        add('procurement.'+kind,'procurement','Procurement',label,partial(procurement,kind=kind),endpoint,detail,arg,targets,permission=('procurement',))
    add('ready.stage','procurement','Ready to Ship','Stage confirmed Supplier quantities',ready_stage,'procurement.open_orders','ready_to_ship.stage_page','po_id',{'purchase_order':'id'},permission=('procurement_ready_to_ship','procurement_ready_stage','procurement_open_orders'),unit='orders')
    add('ready.dispatch','procurement','Ready to Ship','Dispatch staged Ready entries',ready,'ready_to_ship.list_ready','ready_to_ship.ready_entry','ready_line_id',{'ready_line':'id','purchase_order':'parent_id'},permission=('procurement_ready_dispatch',),unit='entries',destination_predicates={'ready_line':ready_pending})
    add('ready.review','procurement','Ready to Ship','Review changed Ready entries',partial(ready,review=True),'ready_to_ship.list_ready','ready_to_ship.ready_entry','ready_line_id',{'ready_line':'id','purchase_order':'parent_id'},permission=('procurement_ready_release',),params={'status':'REVIEW_REQUIRED'},unit='entries',destination_predicates={'ready_line':partial(ready_pending,review=True)})
    add('shipments.confirm','shipments','Shipments','Confirm shipment movement / clearance',shipments,'shipments.upcoming_shipments',argument='open',targets={'shipment':'id'},permission=('procurement_upcoming_shipments',))
    add('warehouse.receive','warehouse','Warehouse','Receive arriving shipments',receiving,'warehouse_receipts.list_receipts',argument='open_shipment',targets={'shipment':'id'},permission=('warehouse_receipt',))
    add('warehouse.incoming_life','warehouse','Warehouse','Receive Sierra Life shipments',incoming_receiving,
        'warehouse_receipts.list_receipts','warehouse_receipts.list_receipts','open_incoming',
        {'incoming_shipment':'id'},workspaces=HC,permission=('warehouse_receipt',))
    add('inventory.allocate','inventory','Inventory','Allocate received stock',allocation,'inventory.pending_allocation','inventory.allocate_pending_line','line_id',{'inbound_receipt_line':'id'},permission=('pending_allocation',),unit='lines')
    add('sales.approval','operations','Sales Orders','Review submitted Sales Orders',sales_approval,'operations.sales_approvals','operations.approval_details','request_id',{'sales_approval':'id'},permission=('operations_order_tracking',))
    from .action_specialized import register_specialized
    register_specialized(add)
    from .action_factory import register_factory
    register_factory(add)
