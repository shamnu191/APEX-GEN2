"""Resolve a transient committed Delivery Request hint under live permissions."""
from sqlalchemy import select, or_, exists

from .action_registry import Context
from .notification_projection import projection


def delivery_alert(user,workspace,kind,key):
    ctx=Context(user,workspace)
    if not ctx.active():
        return None
    if kind=='l' and workspace=='life':
        if not ctx.permitted('flow_dispatch_requests','view') or not ctx.permitted('flow_shipping'):
            return None
        d=ctx.module('modules.flow.delivery')
        R=d.FactoryDeliveryRequest
        with projection('life',user,{'life_dr':(key,)}):
            with ctx.module('independent.ownership').factory_projection_query():
                legal=select(d.Work.id).where(d.work_scope(user.id)).correlate(None)
                stmt,remaining=d._request_statement(legal)
                result=ctx.execute(stmt.where(R.id==key),'factory').first()
                if not result:
                    return None
                row,left=result
                status=('Cancelled' if row.state=='CANCELLED' else 'Rejected' if row.state=='REJECTED'
                        else 'Dispatch completed' if not left else 'Partially dispatched' if left<row.qty
                        else 'New Dispatch Request')
                return {'reference':row.source_reference or '#'+str(row.id),'status':status}
    if workspace!='healthcare':
        return None
    if kind=='c':
        d=ctx.module('modules.procurement.factory_delivery')
        row=ctx.db.session.get(d.FactoryDeliveryRequest,key)
        if not row or row.actor_id!=user.id:
            return None
        po=ctx.db.session.get(ctx.module('modules.procurement.models').PurchaseOrder,row.po_id)
        if not po or not (d.can_decide_factory_proposal(user,po) and d.can_access_order_request(user,po)):
            return None
        status=('Cancelled' if row.state=='CANCELLED' else 'Rejected' if row.state=='REJECTED'
            else 'Dispatch completed' if row.fulfilled_qty==row.qty else 'Partially dispatched'
            if row.fulfilled_qty else row.state.replace('_',' ').capitalize())
        return {'reference':'#'+str(row.id),'status':status}
    if kind!='d':
        return None
    m=ctx.module('modules.delivery_requests.models')
    a=ctx.module('modules.delivery_requests.approval_services')
    ops=ctx.module('modules.operations.models')
    D,O=m.DeliveryRequest,m.DeliveryRequestOffer
    N=ctx.module('modules.notifications.models').Notification
    permitted=[]
    # Original intake has only one alert recipient group. An owner or prior
    # responder sees a pending direct handoff only through the live ASN action.
    ordinary=or_(D.status!='PENDING_ASN_BOOKING',D.approval_required.is_(True),
                 ~D.asn_task.has(source='REQUEST'))
    if ctx.permitted('operations_delivery_request','view'):
        permitted.append(ordinary & (D.requested_by_user_id==user.id))
    if ctx.permitted('warehouse_delivery_requests','view') and not ctx.module(
            'modules.operations.sales_scope').scope_for_user(user).restricted:
        latest=select(O.created_by_user_id).where(O.delivery_request_id==D.id,
            O.workflow_cycle==D.workflow_cycle).order_by(O.id.desc()).limit(1).correlate(D).scalar_subquery()
        permitted.append(ordinary & (latest==user.id))
    # The projected responsibility narrows the candidate set. Recheck its
    # action predicate as a deferred queue or a grant may have changed meanwhile.
    from .notification_state import _catalog
    providers=ctx.db.session.scalars(select(N.action_provider).where(
        N.action_provider.in_(('delivery_requests.approval','delivery_requests.sales',
            'delivery_requests.warehouse','delivery_requests.delivery','delivery_requests.asn')),
        N.recipient_user_id==user.id,N.action_pending.is_(True),N.action_parent_id==key))
    for provider_id in providers:
        query=ctx.query(_catalog(workspace)[provider_id])
        if query is not None:
            permitted.append(D.id.in_(query.with_only_columns(query.selected_columns.id).order_by(None).correlate(None)))
    if not permitted:
        return None
    row=ctx.db.session.execute(select(D.request_ref,D.status,D.workflow_cycle,D.updated_at).where(
        D.id==key,a.full_request_scope_predicate(user),or_(*permitted))).one_or_none()
    if row is None:
        return None
    status={'PENDING_ASN_BOOKING':'Pending ASN Booking','ASN_EDIT_REQUIRED':'Edit Required — Direct Delivery',
        'ASN_RESPONDED':'ASN response received','ASN_DIRECT_SENT':'Direct delivery requested','ASN_DECLINED':'ASN request rejected',
        'PENDING_DELIVERY_APPROVAL':'Submitted for approval','PENDING_WAREHOUSE_REVIEW':'Awaiting warehouse review',
        'RETURNED_FOR_EDIT':'Returned for editing','AWAITING_REQUESTER_RESPONSE':'Warehouse responded',
        'AWAITING_WAREHOUSE_REVISION':'Changes requested','ACCEPTED':'Approved'}.get(
            row.status,row.status.replace('_',' ').capitalize())
    if row.status=='ACCEPTED':
        B,H,A=ops.OperationsBooking,ops.OperationsBookingHeader,ops.OperationsBatchAllocation
        bookings=ctx.db.session.execute(select(B.status,exists(select(A.id).where(
            A.operations_booking_id==B.id,A.status=='ACTIVE')).correlate(B)).join(
                H,H.id==B.booking_header_id).where(H.source_delivery_request_id==key,
                    B.source_workflow_cycle==row.workflow_cycle)).all()
        states={v[0] for v in bookings}
        if states=={'DELIVERED'}:
            status='Delivery completed'
        elif 'DELIVERED' in states:
            status='Partially delivered'
        elif states=={'CANCELLED'}:
            status='Cancelled'
        elif 'RETURNED' in states:
            status='Returned'
        elif any(active for _,active in bookings):
            status='Allocated for delivery'
    return {'reference':row.request_ref,'status':status,'_version':(row.workflow_cycle, row.updated_at.isoformat())}

