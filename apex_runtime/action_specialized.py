"""Specialized source projections registered into the shared Action Required API."""
from functools import partial
from sqlalchemy import and_, exists, false, func, literal, not_, or_, select
from .action_providers import BOTH, HC, LIFE, columns, confirmation_stages
from .notification_projection import source_id_predicate, source_id_statement

INVOICE_STAGE_ALIASES = {'asn_gr_pending':'gr_pending','waiting_gr':'nupco_gr_pending',
    'rgr_awaiting_gr':'nupco_gr_pending','correction_required':'hospital_upload_rejected'}


def _invoice_register(ctx, service):
    ids=ctx.source_ids('invoice')
    scope=source_id_statement(ids) if ids is not None else None
    # Action stages use the canonical financial workflow. Physical delivery
    # cards and Transfer Out reference lists have independent display queries.
    return select(service._base_register(ctx.user,invoice_ids=scope,
        include_delivery=False,include_transfer_refs=False)).cte('actions_invoice_register').prefix_with('MATERIALIZED')


def invoice(ctx, operation, stage, capability='workflow'):
    service=ctx.module('modules.invoices.operations_services')
    permissions=ctx.cached('invoice_rights',lambda:service.permissions(ctx.user))
    if not permissions['view'] or not permissions.get(capability):return None
    register=ctx.cached('invoice_register',lambda:_invoice_register(ctx,service))
    actual_stage=INVOICE_STAGE_ALIASES.get(stage,stage)
    predicate=and_(register.c.operation_type==operation,register.c.next_action_key==actual_stage)
    if stage=='awaiting_upload' and capability=='gr':
        # Retain this legacy provider identity; the canonical GR provider now
        # owns receipt requests and prevents two copies of the same action.
        predicate=false()
    if operation=='direct_customers' and stage=='payment_pending':
        # Customer POD Next Action and its independent payment queue coexist.
        predicate=and_(register.c.operation_type==operation,service.queue_predicate(register,'payment_pending'))
    return select(*columns(register.c.id,register.c.invoice_number,register.c.next_action_key,register.c.created_at,
        cycle=register.c.workflow_version)).where(predicate)


def invoice_review(ctx):
    s=ctx.module('modules.invoices.operations_services')
    rights=ctx.cached('invoice_rights',lambda:s.permissions(ctx.user))
    if not rights['view'] or not rights['review']:return None
    rows=ctx.cached('invoice_register',lambda:_invoice_register(ctx,s))
    return select(*columns(rows.c.id,rows.c.invoice_number,rows.c.workflow_status,rows.c.created_at,cycle=rows.c.workflow_version)).where(rows.c.workflow_status=='review_required')


def life_invoice(ctx, payment=False):
    if not ctx.permitted('invoices'):return None
    I=ctx.module('modules.invoices.models').Invoice
    visible=ctx.module('modules.invoices.queries').invoice_list_statement(ctx.user,{}).order_by(None).with_only_columns(I.id)
    condition=and_(I.paid.is_(False),I.receipt.is_(True)) if payment else I.receipt.is_(False)
    return select(*columns(I.id,I.invoice_number,literal('Payment pending' if payment else 'Receipt pending'),I.created_at)).where(I.id.in_(visible),I.status=='ACTIVE',condition)


def auto_drafts(ctx):
    if not ctx.permitted('operations_booked_qty'):return None
    D=ctx.module('modules.auto_allocation.models').AutoAllocationDraft
    return select(*columns(D.id,D.draft_ref,D.status,D.updated_at,cycle=D.version,responsible=literal('You'))).where(D.created_by==ctx.user.id,D.status=='DRAFT')


def asn(ctx, kind):
    capability={'review':'asn_status','approve':'asn_status','allocate':'asn_allocate','deliver':'asn_deliver'}[kind]
    if not ctx.permitted('operations_asn','view') or not ctx.permitted(capability):return None
    if kind=='deliver' and (not ctx.permitted('operations_booked_qty') or not ctx.module('modules.warehouse_stock_holdings.services').exact_transfer_allowed(ctx.user)):return None
    A=ctx.module('modules.asn_booking.models').ASNBooking
    o=ctx.module('modules.operations.models'); B=o.OperationsBooking; H=o.OperationsBookingHeader; L=o.OperationsOrderLine
    scope=ctx.module('modules.asn_booking.access').line_visibility_predicate(ctx.user)
    source=select(B.booking_header_id).join(L,L.id==B.operations_entry_id)
    if scope is not None:source=source.where(scope)
    condition=A.status=={'review':'Review','approve':'New','allocate':'Approved','deliver':'Approved'}[kind]
    if kind in ('review','approve') and scope is not None:
        condition=and_(condition,~exists(select(B.id).join(L,L.id==B.operations_entry_id).where(B.booking_header_id==A.id,not_(scope))).correlate(A))
    if kind in ('allocate','deliver'):
        def totals():
            booking_ids=select(B.id).where(source_id_predicate(B.booking_header_id,ctx.source_ids('asn'))) if ctx.source_ids('asn') else None
            positions=ctx.module('modules.inventory.booked_positions').booking_positions_statement(booking_ids=booking_ids).subquery('actions_asn_positions')
            return select(positions.c.booking_id,func.sum(positions.c.quantity).label('quantity')).group_by(positions.c.booking_id).cte('actions_asn_allocations')
        allocated=ctx.cached('asn_allocated',totals)
        line=select(B.id).join(L,L.id==B.operations_entry_id).outerjoin(allocated,allocated.c.booking_id==B.id).where(B.booking_header_id==A.id,B.status=='AWAITING_DELIVERY',B.booked_qty>0)
        if scope is not None:line=line.where(scope)
        line=line.where(func.coalesce(allocated.c.quantity,0)<B.booked_qty if kind=='allocate' else func.coalesce(allocated.c.quantity,0)==B.booked_qty)
        condition=and_(condition,exists(line).correlate(A))
    return select(*columns(A.id,A.asn_number,A.status,H.updated_at)).join(H,H.id==A.id).where(A.id.in_(source),condition)


def booking_delivery(ctx):
    if not ctx.permitted('operations_booked_qty') or not ctx.permitted('transfer_out'):return None
    m=ctx.module('modules.operations.models'); B=m.OperationsBooking
    eligible=ctx.module('modules.operations.booking_queries').booking_list_statement(user=ctx.user).order_by(None).with_only_columns(B.id)
    conditions=[B.id.in_(eligible),B.status=='AWAITING_DELIVERY',B.fulfillment_owner_booking_id.is_(None)]
    if ctx.workspace=='healthcare':
        A=ctx.module('modules.asn_booking.models').ASNBooking
        conditions.append(~exists(select(A.id).where(A.id==B.booking_header_id)).correlate(B))
        # Accepted DRQs have their own single delivery responsibility. Legacy
        # bookings retain their existing delivery form and identity.
        H=m.OperationsBookingHeader
        conditions.append(~exists(select(H.id).where(H.id==B.booking_header_id,H.source_delivery_request_id.is_not(None))).correlate(B))
    return select(*columns(B.id,B.booking_ref,literal('Awaiting delivery'),B.updated_at)).where(*conditions)


def drq_delivery(ctx):
    if not ctx.permitted('warehouse_delivery_requests') or not ctx.permitted('transfer_out'):return None
    if ctx.module('modules.operations.sales_scope').scope_for_user(ctx.user).restricted:return None
    m=ctx.module('modules.delivery_requests.models'); D=m.DeliveryRequest; O=m.DeliveryRequestOffer
    o=ctx.module('modules.operations.models'); H=o.OperationsBookingHeader; B=o.OperationsBooking
    a=ctx.module('modules.delivery_requests.approval_services')
    booking=select(B.id).join(H,H.id==B.booking_header_id).where(H.source_delivery_request_id==D.id)
    accepted=exists(select(O.id).where(O.delivery_request_id==D.id,O.workflow_cycle==D.workflow_cycle,O.status.in_(('ACCEPTED','CONVERTED_TO_BOOKING')))).correlate(D)
    return select(*columns(D.id,D.request_ref,literal('Awaiting delivery'),D.updated_at,cycle=D.workflow_cycle)).where(
        a.full_request_scope_predicate(ctx.user),a.warehouse_approved_predicate(),D.status=='ACCEPTED',accepted,
        exists(booking.where(B.status=='AWAITING_DELIVERY')).correlate(D),
        ~exists(booking.where(~B.status.in_(('AWAITING_DELIVERY','DELIVERED')))).correlate(D))


def inventory_issue(ctx, sfda=False):
    if not ctx.permitted('inventory'):return None
    I=ctx.module('modules.inventory.models').InventoryReceipt
    balances=ctx.cached('inventory_action_balances', lambda: getattr(ctx.module('modules.inventory.balances'), 'operational_receipt_balance_subquery' if ctx.workspace=='healthcare' else 'inventory_receipt_balance_subquery')('ar_inv'))
    condition=I.sfda_status=='PENDING' if sfda else I.stock_issue_status=='ACTIVE'
    if ctx.workspace=='life' and not sfda:
        condition=ctx.module('modules.inventory.stock_display').stock_issue_filter()
    return select(*columns(I.id,I.inventory_ref,literal('SFDA pending' if sfda else 'Stock issue active'),I.updated_at)).join(balances,balances.c.receipt_id==I.id).where(balances.c.stock_removed.is_(False),balances.c.remaining_qty>0,condition)


def expired(ctx):
    if not ctx.permitted('inventory_expired_stock','view') or not ctx.permitted('inventory_expired_clearance'):return None
    I=ctx.module('modules.inventory.models').InventoryReceipt
    rows=ctx.module('modules.expired_stock.queries').lots({'status':'pending'}).order_by(None).subquery('actions_expired')
    return select(*columns(rows.c.id,rows.c.inventory_ref,literal('Pending clearance'),I.updated_at)).join(I,I.id==rows.c.id)


def factory(ctx, kind):
    permission='factory_confirmed_orders' if kind=='revise' else 'factory_order_requests'
    if not ctx.permitted(permission):return None
    m=ctx.module('modules.procurement.models'); P=m.PurchaseOrder; L=m.PurchaseOrderLine
    F=ctx.module('modules.factory.lifecycle_models').FactoryOrderRequest
    routing=ctx.module('modules.factory.routing')
    eligible=routing.factory_lines_statement(ctx.user).with_only_columns(L.id)
    # These legacy action links open a whole-parent decision/detail page. Its
    # full live production-line scope must also govern counts and reminders.
    parent_scope=routing.factory_parent_conditions(ctx.user)
    stages=ctx.cached('factory_stages',lambda:confirmation_stages(ctx).cte('actions_factory_stages'))
    dept=ctx.module('modules.factory.department_models'); D=dept.FactoryLineDepartment; G=dept.FactoryDepartmentAccess
    grant=exists(select(G.id).where(G.user_id==ctx.user.id,G.department_code==D.department_code,G.is_active.is_(True))).correlate(D)
    authorized=select(D.purchase_order_line_id).where(literal(True) if ctx.user.is_admin else grant)
    current=and_(P.document_version==P.issued_version,func.coalesce(F.document_version,P.issued_version)==P.issued_version,P.status.notin_(('CANCELLED','CANCELLATION_REQUESTED')))
    review=func.coalesce(F.review_status,'NEW')
    if kind=='accept':
        # A parent decision requires every issued line's department authority.
        outside=exists(select(L.id).where(L.purchase_order_id==P.id,L.added_version<=P.issued_version,~L.id.in_(authorized))).correlate(P)
        return select(*columns(P.id,P.po_ref,review,P.updated_at,cycle=P.issued_version)).outerjoin(F,F.purchase_order_id==P.id).where(
            current,*parent_scope,P.id.in_(select(L.purchase_order_id).where(L.id.in_(eligible))),review.in_(('NEW','RECONFIRMATION')),
            literal(True) if ctx.user.is_admin else ~outside,
            or_(review=='RECONFIRMATION',exists(select(stages.c.line_id).where(stages.c.po_id==P.id,stages.c.ordered>0,stages.c.unresolved.is_(True))).correlate(P)))
    condition=and_(stages.c.stage_status.in_(('WAITING','REVISION_REQUIRED')),stages.c.responded.is_(False))
    if kind=='revise':
        condition=and_(stages.c.stage_status=='REVISION_REQUIRED',stages.c.responded.is_(True))
        if not ctx.permitted('factory_order_requests','view'):
            # The existing confirmed-detail route allows a Confirmed-only user
            # when every active parent line has its original response. Mixed
            # parents use Order Requests view plus the separate revision grant.
            pending=ctx.module('modules.factory.proposals').pending_proposal_exists(P.id)
            unanswered=exists(select(stages.c.line_id).where(stages.c.po_id==P.id,stages.c.ordered>0,stages.c.responded.is_(False))).correlate(P)
            condition=and_(condition,~pending,~unanswered)
    return select(*columns(L.id,P.po_ref,stages.c.stage_status,P.updated_at,navigation=P.id,cycle=P.issued_version,
        responsible=D.department_code,parent_id=P.id)).join(P,P.id==L.purchase_order_id).join(stages,stages.c.line_id==L.id).join(D,D.purchase_order_line_id==L.id).outerjoin(F,F.purchase_order_id==P.id).where(
            current,*parent_scope,L.id.in_(eligible),L.id.in_(authorized),review=='ACCEPTED',stages.c.ordered>0,
            condition)


def local_receiving(ctx):
    if not ctx.permitted('warehouse_receipt'):return None
    P=ctx.module('modules.procurement.models').PurchaseOrder
    values=ctx.module('modules.warehouse_receipts.local_factory').local_receiving_capacity_statement(po_ids=ctx.source_ids('po')).subquery('actions_local_receipts')
    return select(*columns(P.id,P.po_ref,literal('Awaiting local receipt'),P.updated_at,cycle=P.issued_version)).where(
        P.id.in_(select(values.c.po_id).where(values.c.remaining>0)))


def sales_changes(ctx):
    service=ctx.module('modules.operations.line_change_services')
    if not service.can_review(ctx.user) or not ctx.permitted('operations_order_tracking','view'):return None
    C=ctx.module('modules.operations.approval_models').SalesOrderLineChange
    m=ctx.module('modules.operations.models');L=m.OperationsOrderLine;P=m.OperationsOrder
    visible=ctx.module('modules.operations.queries').operations_line_statement({},user=ctx.user).order_by(None).with_only_columns(L.id)
    return select(*columns(C.id,P.external_po_number,C.status,C.created_at,navigation=L.id,cycle=C.version,parent_id=L.id)).join(L,L.id==C.operations_order_line_id).join(P,P.id==L.operations_order_id).where(
        C.status=='PENDING',C.requester_id!=ctx.user.id,L.is_active.is_(True),L.id.in_(visible))


def access_requests(ctx):
    if not ctx.user.is_admin:return None
    U=ctx.module('core.models').User
    R=ctx.module('modules.email_connections.models').PasswordResetRequest
    # One user action resolves all outstanding reset requests for that account.
    pending=select(R.user_id,func.max(R.requested_at).label('at')).where(R.status=='PENDING').group_by(R.user_id).subquery('actions_access_requests')
    return select(*columns(U.id,U.username,literal('Password reset requested'),pending.c.at,responsible=literal('Administrator'))).join(pending,pending.c.user_id==U.id).where(U.id!=ctx.user.id,U.is_admin.is_(False),U.access_status!='REMOVED')


def register_specialized(add):
    add('warehouse.local_receive','warehouse','Warehouse','Receive local Factory goods',local_receiving,'local_factory_receiving.local_orders','local_factory_receiving.local_order_details','po_id',{'local_receiving_order':'id'},permission=('warehouse_receipt',),params={'status':'waiting'})
    add('sales.changes','operations','Sales Orders','Review proposed line changes',sales_changes,'operations.order_tracking',argument='open_line',targets={'operations_line':'parent_id'},permission=('operations_order_tracking',))
    add('admin.access_requests','admin','User Management','Review password reset requests',access_requests,'admin.users','admin.user_details','user_id',{'managed_user':'id'},workspaces=HC,permission=('admin',))
    add('auto_allocation.drafts','operations','Auto Allocation','Review / complete your drafts',auto_drafts,'auto_allocation.drafts','auto_allocation.draft_view','draft_id',{'auto_allocation_draft':'id'},workspaces=HC,permission=('operations_booked_qty',))
    for kind,label in [('approve','Approve new ASNs'),('allocate','Allocate approved ASNs'),('review','Resolve ASN Review'),('deliver','Complete allocated ASN deliveries')]:
        add('asn.'+kind,'operations','ASN Booking',label,partial(asn,kind=kind),'asn_booking.index','asn_booking.detail','asn_id',{'asn':'id'},workspaces=HC,permission=('operations_asn','asn_'+('status' if kind in ('review','approve') else kind)))
    add('bookings.delivery','operations','Booked Qty','Complete pending deliveries',booking_delivery,'operations.booked_qty','operations.booking_delivery','booking_id',{'booking':'id'},permission=('operations_booked_qty','transfer_out'))
    add('delivery_requests.delivery','delivery_requests','Delivery Requests','Complete accepted deliveries',drq_delivery,'delivery_requests.list_requests','operations.request_delivery','request_id',{'delivery_request':'id'},workspaces=HC,permission=('warehouse_delivery_requests','transfer_out'))
    add('inventory.sfda','inventory','Inventory','Record SFDA clearance',partial(inventory_issue,sfda=True),'inventory.list_inventory','inventory.list_inventory','open_inventory',{'inventory_receipt':'id'},permission=('inventory',),params={'sfda_status':'PENDING'})
    add('inventory.issue','inventory','Inventory','Resolve active stock issues',inventory_issue,'inventory.list_inventory','inventory.list_inventory','open_inventory',{'inventory_receipt':'id'},permission=('inventory',),params={'flag_status':'ACTIVE'})
    add('inventory.expired','inventory','Expired Stock','Clear expired warehouse stock',expired,'expired_stock.index','expired_stock.details','receipt_id',{'inventory_receipt':'id'},workspaces=HC,permission=('inventory_expired_stock','inventory_expired_clearance'),params={'status':'pending'})
    add('factory.accept','factory','Factory Orders','Accept / review new Factory orders',partial(factory,kind='accept'),'factory.order_requests','factory.order_details','po_id',{'factory_order':'id'},workspaces=LIFE,permission=('factory_order_requests',),domain='factory')
    add('factory.confirm','factory','Factory Orders','Confirm your department lines',partial(factory,kind='confirm'),'factory.order_requests','factory.order_details','po_id',{'factory_order':'parent_id','factory_line':'id'},workspaces=LIFE,permission=('factory_order_requests',),unit='lines',domain='factory')
    add('factory.revise','factory','Factory Orders','Revise your department responses',partial(factory,kind='revise'),'factory.confirmed_orders','factory.order_details','po_id',{'factory_order':'parent_id','factory_line':'id'},workspaces=LIFE,permission=('factory_confirmed_orders',),unit='lines',domain='factory',record_params={'mode':'revision'})
    add('invoices.receipt','invoices','Invoices','Record invoice receipts',life_invoice,'invoices.list_invoices','invoices.invoice_details','invoice_id',{'invoice':'id'},workspaces=LIFE,permission=('invoices',),params={'receipt':'no'})
    add('invoices.payment','invoices','Invoices','Record outstanding payments',partial(life_invoice,payment=True),'invoices.list_invoices','invoices.invoice_details','invoice_id',{'invoice':'id'},workspaces=LIFE,permission=('invoices',),params={'paid':'no'})
    # The eight existing internal Invoice views remain the destinations. Their
    # canonical reference-derived stage, never a guessed missing-field rule,
    # owns eligibility and completion for each independent permitted action.
    operations=(('bags_tender','Bags Tender','asn'),('direct_purchase','Direct Purchase','asn'),('formula_tender','Formula Tender','asn'),
        ('celiac_tender','Celiac Tender','rgr'),('low_protein_tender','Low Protein Tender','rgr'),('gluten_free_tender','Gluten Free Tender','rgr'),
        ('marketplace','Marketplace','marketplace'),('hospital_po','Hospital PO','hospital'))
    stages={
        'asn': [('asn_gr_pending','Record separate GR receipt','gr'),('reference_missing','Record ASN references','workflow'),('waiting_gr','Record NUPCO GR','workflow'),('ready_invoice_upload','Record invoice submission','workflow')],
        'rgr': [('gr_pending','Record GR receipt','gr'),('proforma_missing','Record Proforma','workflow'),('ready_rgr','Record RGR','workflow'),('rgr_awaiting_gr','Record NUPCO GR','workflow'),('ready_invoice_upload','Record invoice submission','workflow')],
        'marketplace': [('gr_pending','Record GR receipt','gr'),('ready_marketplace','Submit / join Marketplace','workflow'),('marketplace_submitted','Approve Marketplace / record NUPCO GR','workflow'),('ready_invoice_upload','Record final invoice submission','workflow'),('submission_limit','Review submission capacity','workflow')],
        'hospital': [('awaiting_upload','Record Hospital GR receipt','gr'),('awaiting_upload','Record Hospital upload','workflow'),('gr_pending','Record Hospital GR receipt','gr'),('awaiting_hospital_approval','Record Hospital approval','workflow'),('correction_required','Correct rejected submission','workflow')],
    }
    stages['asn'] += [('missing_delivery_date','Record ASN Delivery Date','workflow'),('asn_rejected','Correct rejected ASN','workflow')]
    stages['rgr'] += [('proforma_rejected','Correct rejected Proforma ASN','workflow'),('rgr_awaiting_approval','Approve RGR / record NUPCO GR','workflow'),('rgr_rejected','Correct rejected RGR','workflow')]
    stages['marketplace'] += [('marketplace_rejected','Correct rejected Marketplace reference','workflow'),('nupco_gr_pending','Record NUPCO GR','workflow')]
    for family in ('asn','rgr','marketplace'):
        stages[family] += [('nupco_gr_rejected','Correct rejected NUPCO GR','workflow'),('invoice_upload_rejected','Correct rejected invoice submission','workflow')]
    for operation,label,family in operations:
        for stage,action,capability in stages[family]+[('payment_pending','Record payment','payment'),('partially_paid','Record remaining payment','payment')]:
            identifier='invoices.'+operation+'.'+stage+('.gr' if stage=='awaiting_upload' and capability=='gr' else '')
            add(identifier,'invoices',label,action,partial(invoice,operation=operation,stage=stage,capability=capability),'invoices.'+operation,
                argument='selected',targets={'invoice':'id'},workspaces=HC,permission=('invoices','invoices_'+capability),params={'next_action':INVOICE_STAGE_ALIASES.get(stage,stage)})
    mixed_stages={}
    for choices in stages.values():
        for stage,action,capability in choices:
            if stage=='awaiting_upload' and capability=='gr':continue
            mixed_stages.setdefault(INVOICE_STAGE_ALIASES.get(stage,stage),(action,capability))
    mixed_stages.update(payment_pending=('Record payment','payment'),partially_paid=('Record remaining payment','payment'))
    for stage,(action,capability) in mixed_stages.items():
        add('invoices.mixed.'+stage,'invoices','Invoices · Multiple',action,
            partial(invoice,operation='mixed',stage=stage,capability=capability),'invoices.list_invoices',
            argument='selected',targets={'invoice':'id'},workspaces=HC,permission=('invoices','invoices_'+capability),
            params={'operation_type':'mixed','next_action':stage})
    add('invoices.direct_customers.pod_pending','invoices','Direct Customers','Record customer POD',
        partial(invoice,operation='direct_customers',stage='pod_pending',capability='gr'),'invoices.direct_customers',
        argument='selected',targets={'invoice':'id'},workspaces=HC,permission=('invoices','invoices_gr'),params={'next_action':'pod_pending'})
    add('invoices.direct_customers.payment_pending','invoices','Direct Customers','Record outstanding customer payment',
        partial(invoice,operation='direct_customers',stage='payment_pending',capability='payment'),'invoices.direct_customers',
        argument='selected',targets={'invoice':'id'},workspaces=HC,permission=('invoices','invoices_payment'),params={'payment_status':'UNPAID'})
    add('invoices.review','invoices','Invoices','Review conflicting invoice information',invoice_review,'invoices.list_invoices',argument='selected',targets={'invoice':'id'},workspaces=HC,permission=('invoices','invoices_workflow'),params={'workflow_status':'review_required'})
