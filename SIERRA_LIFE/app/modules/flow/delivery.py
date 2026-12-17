"""Signed customer delivery requests and shipment commitment checks."""
from datetime import date, datetime
from flask import abort, current_app, jsonify, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select,func,exists,case
from sqlalchemy.orm import joinedload
from ...extensions import db
from ...core.timezone import utcnow,business_today
from ...independent.models import LifeIdentity
from ...federation.transport import remote_call
from . import bp
from .models import Work,TeamAccess
from .production_models import Batch,BatchAllocation
from .shipping_models import Load,LoadLine
from .common import require,audit,can,page,tr,warehouse_work_scope as work_scope

class FactoryDeliveryRequest(db.Model):
    __tablename__='flow_delivery_request'
    id=db.Column(db.BigInteger,db.Identity(),primary_key=True)
    source_id=db.Column(db.BigInteger,nullable=False,unique=True)
    work_id=db.Column(db.BigInteger,db.ForeignKey('flow_work.id'),nullable=False,index=True)
    qty=db.Column(db.BigInteger,nullable=False)
    warehouse_id=db.Column(db.BigInteger)
    source_instance=db.Column(db.String(36))
    source_po_id=db.Column(db.BigInteger)
    source_line_id=db.Column(db.BigInteger)
    source_item_id=db.Column(db.BigInteger)
    source_actor_id=db.Column(db.BigInteger)
    source_version=db.Column(db.BigInteger)
    source_event_id=db.Column(db.String(36))
    source_reference=db.Column(db.String(64))
    source_po_reference=db.Column(db.String(160))
    source_line_number=db.Column(db.String(32))
    source_requested_at=db.Column(db.DateTime(timezone=True))
    recovery_checked=db.Column(db.Boolean,nullable=False,default=True,server_default=db.false())
    recovery_note=db.Column(db.String(300))
    projection_pending=db.Column(db.Boolean,nullable=False,default=True,server_default=db.true())
    batch_id=db.Column(db.BigInteger,db.ForeignKey('flow_batch.id'))
    destination=db.Column(db.String(255),nullable=False)
    desired=db.Column(db.Date,nullable=False)
    reason=db.Column(db.String(500))
    state=db.Column(db.String(12),nullable=False)
    response=db.Column(db.String(500))
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)
    __table_args__=(db.CheckConstraint("qty>0 AND state IN ('ACCEPTED','REJECTED','CANCELLED')"),
        db.Index('ix_flow_delivery_request_queue','work_id','state','created_at','id'),
        db.Index('ix_flow_delivery_request_publish','work_id','id',postgresql_where=db.text('projection_pending')),
        db.Index('ix_flow_delivery_request_recovery','id',postgresql_where=db.text('NOT recovery_checked')))


class DeliveryFulfillment(db.Model):
    """Attribution of actual dispatched units, never another stock reservation."""
    __tablename__ = 'flow_delivery_fulfillment'
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    request_id = db.Column(db.BigInteger, db.ForeignKey('flow_delivery_request.id'), nullable=False)
    dispatch_line_id = db.Column(db.BigInteger, db.ForeignKey('purchase_order_dispatch_lines.id'), nullable=False)
    load_pick_id = db.Column(db.BigInteger, db.ForeignKey('flow_load_pick.id'), nullable=False)
    qty = db.Column(db.BigInteger, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    reversed_at = db.Column(db.DateTime(timezone=True))
    reversal_reason = db.Column(db.String(500))
    __table_args__ = (
        db.UniqueConstraint('request_id', 'dispatch_line_id', 'load_pick_id', name='uq_flow_delivery_fulfillment'),
        db.CheckConstraint('qty > 0', name='ck_flow_delivery_fulfillment_positive'),
        db.Index('ix_flow_delivery_fulfillment_request', 'request_id', 'id'),
        db.Index('ix_flow_delivery_fulfillment_line', 'dispatch_line_id', 'id'),
        db.Index('ix_flow_delivery_fulfillment_pick', 'load_pick_id', 'id'),
    )


def _fulfilled(request_ids=None, work_ids=None):
    from ..procurement.models import PurchaseOrderDispatch as Dispatch, PurchaseOrderDispatchLine as Line
    stmt = (select(DeliveryFulfillment.request_id.label('id'), func.sum(DeliveryFulfillment.qty).label('qty'))
        .join(Line, Line.id == DeliveryFulfillment.dispatch_line_id)
        .join(Dispatch, Dispatch.id == Line.dispatch_id)
        .where(Dispatch.is_active.is_(True), DeliveryFulfillment.reversed_at.is_(None)))
    if request_ids is not None:
        stmt = stmt.where(DeliveryFulfillment.request_id.in_(request_ids))
    if work_ids is not None:
        stmt = stmt.join(FactoryDeliveryRequest, FactoryDeliveryRequest.id == DeliveryFulfillment.request_id).where(
            FactoryDeliveryRequest.work_id.in_(work_ids))
    return stmt.group_by(DeliveryFulfillment.request_id)


def used(ids):
    return {key: int(qty) for key, qty in db.session.execute(_fulfilled(request_ids=ids))} if ids else {}


def _request_statement(work_ids=None):
    fulfilled = _fulfilled(work_ids=work_ids).subquery()
    done = func.coalesce(fulfilled.c.qty, 0)
    remaining = func.greatest(0, FactoryDeliveryRequest.qty - done)
    stmt = select(FactoryDeliveryRequest, remaining).outerjoin(fulfilled, fulfilled.c.id == FactoryDeliveryRequest.id)
    if work_ids is not None:
        stmt = stmt.where(FactoryDeliveryRequest.work_id.in_(work_ids))
    return stmt, remaining


def requests(work_ids, history=False, limit=None, preferred_id=None):
    if not work_ids:
        return []
    stmt, remaining = _request_statement(work_ids)
    outstanding = db.and_(FactoryDeliveryRequest.state == 'ACCEPTED',
        FactoryDeliveryRequest.recovery_note.is_(None), remaining > 0)
    if history:
        recent = select(FactoryDeliveryRequest.id, func.row_number().over(
            partition_by=FactoryDeliveryRequest.work_id, order_by=FactoryDeliveryRequest.id.desc()).label('n')).where(
                FactoryDeliveryRequest.work_id.in_(work_ids)).subquery()
        stmt = stmt.where(db.or_(outstanding, FactoryDeliveryRequest.id.in_(select(recent.c.id).where(recent.c.n <= 10)),
            FactoryDeliveryRequest.id.in_(tuple(db.session.info.get('flow_delivery_changed', ())))))
    else:
        stmt = stmt.where(outstanding)
    if preferred_id:
        stmt = stmt.order_by(case((FactoryDeliveryRequest.id == preferred_id, 0), else_=1))
    stmt = stmt.order_by(FactoryDeliveryRequest.created_at, FactoryDeliveryRequest.id)
    if limit is not None:
        stmt = stmt.limit(max(1, min(100, limit)))
    return [(r, int(left)) for r, left in db.session.execute(stmt)]


def fulfill_dispatch(load, po, dispatch_lines, *, session=None):
    """FIFO by request creation/ID, then permanent pick ID, within the PO lock.

    Exact Work/PO line, verified customer and optional Batch ID must match.
    A pick unit may fulfill at most one request. An explicit request confirmation
    credits that exact request. General Ready dispatch remains FIFO across
    otherwise eligible outstanding requests; neither path reserves extra stock.
    Existing links make repeated calls and lost acknowledgements harmless.
    """
    store=db.session() if session is None else session
    from ...independent.return_orders import customer_order
    from .shipping_models import LoadPick
    origin = customer_order(store.connection(), po.id)
    if origin is None or not load.dispatch_id or not load.dispatch.is_active:
        return 0
    work_ids = sorted(dispatch_lines)
    statement = select(FactoryDeliveryRequest).where(
        FactoryDeliveryRequest.work_id.in_(work_ids), FactoryDeliveryRequest.state == 'ACCEPTED',
        FactoryDeliveryRequest.recovery_note.is_(None),
        FactoryDeliveryRequest.source_instance == origin[0],
        func.coalesce(FactoryDeliveryRequest.source_requested_at,
                      FactoryDeliveryRequest.created_at) <= load.dispatch.created_at)
    if load.delivery_request_id:
        statement = statement.where(FactoryDeliveryRequest.id == load.delivery_request_id)
    pending = list(store.scalars(statement.order_by(
        func.coalesce(FactoryDeliveryRequest.source_requested_at,
                      FactoryDeliveryRequest.created_at), FactoryDeliveryRequest.id).with_for_update()))
    if not pending:
        return 0
    fulfilled = dict(store.execute(_fulfilled(request_ids=[r.id for r in pending])).all())
    picks = {p.id: (line.work_id, p) for line in load.lines for p in line.picks}
    assigned = dict(store.execute(select(DeliveryFulfillment.load_pick_id, func.sum(DeliveryFulfillment.qty))
        .where(DeliveryFulfillment.load_pick_id.in_(picks), DeliveryFulfillment.reversed_at.is_(None))
        .group_by(DeliveryFulfillment.load_pick_id)).all())
    batch_ids = dict(store.execute(select(BatchAllocation.id, BatchAllocation.batch_id).where(
        BatchAllocation.id.in_([p.allocation_id for _, p in picks.values()]))).all())
    created = 0
    for row in pending:
        remaining = max(0, row.qty - fulfilled.get(row.id, 0))
        for pick_id, (work_id, pick) in sorted(picks.items()):
            if not remaining:
                break
            if work_id != row.work_id or (row.batch_id and row.batch_id != batch_ids[pick.allocation_id]):
                continue
            qty = min(remaining, max(0, pick.current_qty - int(assigned.get(pick_id, 0))))
            if not qty:
                continue
            link = DeliveryFulfillment(request_id=row.id, dispatch_line_id=dispatch_lines[work_id].id,
                load_pick_id=pick_id, qty=qty)
            store.add(link)
            remaining -= qty
            assigned[pick_id] = int(assigned.get(pick_id, 0)) + qty
            created += 1
            row.projection_pending = True
            store.info.setdefault('flow_delivery_changed', set()).add(row.id)
            if session is None:
                audit('Delivery request fulfilled by dispatch', row,
                    after={'dispatch_line_id': str(link.dispatch_line_id), 'load_pick_id': str(pick_id), 'qty': str(qty)},
                    work_id=work_id)
            else:
                from ...core.models import AuditEvent
                store.add(AuditEvent(module='FactoryFlow',action='dispatch_request_history_attributed',
                    entity_type='flow_delivery_request',entity_id=row.id,reference=po.po_ref,
                    summary='An existing actual dispatch was attributed to its prior authenticated request.',
                    event_metadata={'dispatch_line_id':str(link.dispatch_line_id),'load_pick_id':str(pick_id),
                        'qty':str(qty),'source_id':str(row.source_id)}))
    store.flush()
    return created


def backfill_dispatched_request(row,po,*,session=None,limit=50):
    """Credit prior actual shipments to a request whose signed arrival was late.

    Match permanent PO/line/Item/pick identities and original source creation
    time. Only uncredited dispatched units participate; no reservation or stock
    movement is made. A bounded continuation uses the existing recovery queue.
    """
    if row.state!='ACCEPTED' or row.recovery_note or row.source_requested_at is None:
        return 0
    store=db.session() if session is None else session
    from .shipping_models import LoadPick
    from .shipping_positions import pick_remaining_expression
    from ..procurement.models import PurchaseOrderDispatch as Dispatch,PurchaseOrderDispatchLine as Line
    from sqlalchemy.orm import selectinload
    done=int(dict(store.execute(_fulfilled(request_ids=[row.id])).all()).get(row.id,0))
    if done>=row.qty:return 0
    work=store.get(Work,row.work_id)
    credited=select(func.coalesce(func.sum(DeliveryFulfillment.qty),0)).where(
        DeliveryFulfillment.load_pick_id==LoadPick.id,DeliveryFulfillment.reversed_at.is_(None))
    candidate=select(LoadPick.id).join(LoadLine,LoadLine.id==LoadPick.load_line_id).join(
        BatchAllocation,BatchAllocation.id==LoadPick.allocation_id).where(
        LoadLine.load_id==Load.id,LoadLine.work_id==row.work_id,
        pick_remaining_expression()>credited.correlate(LoadPick).scalar_subquery())
    if row.batch_id:candidate=candidate.where(BatchAllocation.batch_id==row.batch_id)
    statement=select(Load).join(Dispatch,Dispatch.id==Load.dispatch_id).where(
        Dispatch.is_active,Dispatch.purchase_order_id==po.id,
        Dispatch.created_at>=row.source_requested_at,
        db.or_(Load.delivery_request_id.is_(None),Load.delivery_request_id==row.id),
        exists(select(Line.id).where(Line.dispatch_id==Load.dispatch_id,
            Line.purchase_order_id==po.id,Line.purchase_order_line_id==work.po_line_id,
            Line.item_id==work.item_id).correlate(Load)),
        exists(candidate.correlate(Load))).order_by(Dispatch.created_at,Load.id)
    loads=list(store.scalars(statement.limit(max(1,min(100,limit))+1).options(
        selectinload(Load.dispatch),selectinload(Load.lines).selectinload(LoadLine.picks))))
    lines={line.dispatch_id:line for line in store.scalars(select(Line).where(
        Line.dispatch_id.in_([load.dispatch_id for load in loads]),
        Line.purchase_order_line_id==work.po_line_id,Line.item_id==work.item_id))} if loads else {}
    created=0
    for load in loads[:max(1,min(100,limit))]:
        line=lines.get(load.dispatch_id)
        if line is not None:
            created+=fulfill_dispatch(load,po,{row.work_id:line},session=session)
    outstanding=row.qty-int(dict(store.execute(_fulfilled(request_ids=[row.id])).all()).get(row.id,0))
    if len(loads)>limit and outstanding>0:
        row.recovery_checked=False
    return created


def request_status(row, remaining):
    if row.recovery_note:
        return tr('Review Required', 'مراجعة مطلوبة')
    if row.state == 'CANCELLED':
        return tr('Cancelled', 'ملغى')
    if row.state == 'REJECTED':
        return tr('Rejected', 'مرفوض')
    if remaining <= 0:
        return tr('Dispatched', 'مرسل')
    if remaining < row.qty:
        return tr('Partially Dispatched', 'مرسل جزئيًا')
    return tr('Pending', 'قيد الانتظار')


@bp.get('/dispatch-requests')
def dispatch_requests():
    require('dispatch_requests')
    from ..procurement.models import PurchaseOrder, PurchaseOrderLine
    from ..items.models import Item
    legal = select(Work.id).where(work_scope()).correlate(None)
    stmt, remaining = _request_statement(legal)
    stmt = (stmt.join(Work, Work.id == FactoryDeliveryRequest.work_id)
        .join(PurchaseOrder, PurchaseOrder.id == Work.po_id).join(Item, Item.id == Work.item_id))
    q = request.args.get('q', '').strip()[:120]
    state = request.args.get('status', 'pending')
    if state == 'pending':
        stmt = stmt.where(db.or_(db.and_(FactoryDeliveryRequest.state == 'ACCEPTED', remaining > 0),
            FactoryDeliveryRequest.recovery_note.is_not(None)))
    elif state == 'dispatched':
        stmt = stmt.where(FactoryDeliveryRequest.state == 'ACCEPTED', remaining == 0)
    elif state == 'cancelled':
        stmt = stmt.where(FactoryDeliveryRequest.state.in_(('REJECTED', 'CANCELLED')))
    elif state != 'all':
        abort(400)
    if q:
        stmt = stmt.where(db.or_(Work.item_line_reference.icontains(q,autoescape=True), PurchaseOrder.po_ref.icontains(q, autoescape=True),
            Item.item_code.icontains(q, autoescape=True), Item.item_name.icontains(q, autoescape=True),
            FactoryDeliveryRequest.source_reference.icontains(q,autoescape=True),
            FactoryDeliveryRequest.source_po_reference.icontains(q,autoescape=True)))
    selected = request.args.get('selected', type=int)
    ordering = ([case((FactoryDeliveryRequest.id == selected, 0), else_=1)] if selected else [])
    ordering += [FactoryDeliveryRequest.created_at, FactoryDeliveryRequest.id]
    # Paginate IDs first; retain two-column result without SQLAlchemy paginate's
    # scalar coercion, then retrieve only the requested, authorized rows.
    paging = page(stmt.with_only_columns(FactoryDeliveryRequest.id).order_by(*ordering))
    ids = paging.items
    values = list(db.session.execute(stmt.where(FactoryDeliveryRequest.id.in_(ids)).order_by(*ordering))) if ids else []
    works = {w.id: w for w in db.session.scalars(select(Work).where(Work.id.in_([r.work_id for r, _ in values]))
        .options(joinedload(Work.po), joinedload(Work.po_line), joinedload(Work.item)))} if values else {}
    # A request remains visible without eligible stock. Never disclose a
    # mixed customer's lot simply because the request names that lot.
    from .production import visible_batches
    lot_ids = {r.batch_id for r, _ in values if r.batch_id}
    batches = {b.id: b for b in db.session.scalars(select(Batch).where(
        Batch.id.in_(lot_ids), visible_batches('dispatch_requests')))} if lot_ids else {}
    # Compute eligible stock once for the requested page. A zero balance never
    # removes a request; no reservation or dispatch is created by this view.
    from .dispatch_selection import source_statement
    availability={}
    sales_refs={}
    if values:
        from ..factory.dispatch import dispatch_line_payloads_many
        from ..operations.models import OperationsOrder,OperationsOrderLine
        authority=dispatch_line_payloads_many({work.po_id for work in works.values()},
            {work.po_line_id for work in works.values()})
        sales_refs={wid:(ref,external,line) for wid,ref,external,line in db.session.execute(
            select(Work.id,OperationsOrder.operations_ref,OperationsOrder.external_po_number,
                OperationsOrderLine.line_number).join(OperationsOrderLine,
                    OperationsOrderLine.id==Work.sales_line_id).join(OperationsOrder,
                    OperationsOrder.id==OperationsOrderLine.operations_order_id)
                .where(Work.id.in_(works)))}
        source=source_statement(work_ids=list(works))
        pools=list(db.session.execute(select(source.c.work_id,source.c.batch_id,
            func.sum(source.c.available)).group_by(source.c.work_id,source.c.batch_id)))
        total={}
        by_batch={}
        for work_id,batch_id,qty in pools:
            by_batch[work_id,batch_id]=int(qty)
            total[work_id]=total.get(work_id,0)+int(qty)
        for row,left in values:
            amount=by_batch.get((row.work_id,row.batch_id),0) if row.batch_id else total.get(row.work_id,0)
            work=works[row.work_id];canonical=authority.get(work.po_line_id)
            capacity=max(0,min(work.ordered,work.confirmed,int(canonical['permitted_confirmed_qty']))
                -int(canonical['committed_qty'])) if canonical else 0
            availability[row.id]=min(int(left),amount,capacity) if row.state=='ACCEPTED' and not row.recovery_note else 0
    return render_template('flow/dispatch_requests.html', title=tr('Dispatch Request', 'طلب الإرسال'),
        rows=paging, values=values, works=works, batches=batches, status=state, q=q,
        availability=availability,sales_refs=sales_refs,
        request_status=request_status, can_ship=can('shipping',edit=True),
        selected_request_id=str(selected) if selected in ids else None)


def available(work_id):
    from .shipping import available_by_work
    return available_by_work([work_id]).get(work_id,0)


def incoming(po,body,peer,event_id,*,customer_po=None,version=None,trusted_recovery=False,authority=None):
    from .bridge import SourceLine
    actor=db.session.scalar(select(LifeIdentity.healthcare_identity_id).where(LifeIdentity.user_id==po.requester_id))
    if not trusted_recovery and authority is None and (not actor or str(actor)!=body.get('actor')):
        raise ValueError('Delivery request needs the authorized customer identity.')
    if authority is not None:
        body=dict(body)
        for field,value in authority['source'].items():
            if body.get(field) is not None and str(body[field])!=str(value):
                raise ValueError('The original request differs from its authenticated creation metadata.')
            body[field]=value
    if any(isinstance(body.get(k),bool) or not str(body.get(k,'')).isdigit()
           for k in ('request_id','line_id','qty','actor')):
        raise ValueError('Invalid delivery quantity or identity.')
    source_id=int(body['request_id']);line=int(body['line_id']);qty=int(body['qty'])
    warehouse=int(body['warehouse_id']) if body.get('warehouse_id') else None
    batch_id=int(body['batch_id']) if body.get('batch_id') else None
    if not all(0<v<2**63 for v in (source_id,line,qty)) or (warehouse is not None and not 0<warehouse<2**63) or (batch_id is not None and not 0<batch_id<2**63):
        raise ValueError('Invalid delivery quantity or identity.')
    value=db.session.execute(select(Work,SourceLine).join(SourceLine,SourceLine.po_line_id==Work.po_line_id).where(
        Work.po_id==po.id,SourceLine.source_instance==peer,SourceLine.source_line_id==line,
        SourceLine.item_id==Work.item_id,SourceLine.po_id==po.id).with_for_update(of=Work)).one_or_none()
    if value is None:raise ValueError('Unknown source PO line.')
    work,source=value
    if body.get('item_id') is not None and (isinstance(body['item_id'],bool)
            or str(body['item_id'])!=str(source.source_item_id)):
        raise ValueError('Delivery request item differs from its authenticated source PO line.')
    desired=date.fromisoformat(body['desired']);destination=str(body['destination']).strip();reason=str(body.get('reason','')).strip()
    if not destination or len(destination)>255 or len(reason)>500:raise ValueError('Invalid destination.')
    if batch_id and not db.session.scalar(select(BatchAllocation.id).where(BatchAllocation.work_id == work.id, BatchAllocation.batch_id == batch_id)):
        raise ValueError('Requested batch does not belong to the verified PO line.')
    old=db.session.scalar(select(FactoryDeliveryRequest).where(
        FactoryDeliveryRequest.source_id==source_id).with_for_update())
    if old:
        if (old.source_instance!=peer or old.work_id!=work.id or old.qty!=qty or
                old.warehouse_id!=warehouse or old.batch_id!=batch_id or old.desired!=desired or
                old.destination!=destination or (old.reason or '')!=reason or
                (old.source_line_id is not None and old.source_line_id!=line) or
                (old.source_item_id is not None and old.source_item_id!=source.source_item_id)):
            raise ValueError('A changed delivery request cannot reuse its original source identity.')
        old.projection_pending=True
        return old
    reference=str(body.get('request_reference') or '#'+str(source_id)).strip()
    po_reference=str(body.get('po_reference') or po.life_customer_order.customer_order_reference).strip()
    line_number=str(body.get('line_number') or work.po_line.line_number).strip()
    if not reference or len(reference)>64 or not po_reference or len(po_reference)>160 or len(line_number)>32:
        raise ValueError('Invalid delivery source reference.')
    requested_at=None
    if body.get('requested_at'):
        requested_at=datetime.fromisoformat(body['requested_at'])
        if requested_at.tzinfo is None:
            raise ValueError('Delivery request creation time must include its timezone.')
    # A delivery request is a reminder, not a stock hold. Final dispatch alone
    # validates and consumes live released stock. A delayed date or shortage
    # cannot reject or hide demand already authorized by the source customer.
    cancelled=work.status in ('CANCELLED','REJECTED') or po.status=='CANCELLED' or (
        authority is not None and authority['source_state']=='CANCELLED')
    rejected=authority is not None and authority['source_state']=='REJECTED'
    row=FactoryDeliveryRequest(source_id=source_id,source_instance=peer,batch_id=batch_id,work_id=work.id,qty=qty,warehouse_id=warehouse,destination=destination,
        desired=desired,reason=reason,state='CANCELLED' if cancelled else 'REJECTED' if rejected else 'ACCEPTED',
        response='The corresponding order was cancelled or rejected.' if cancelled else None,
        source_po_id=customer_po,source_line_id=line,source_item_id=source.source_item_id,
        source_actor_id=int(body['actor']),source_version=version,source_event_id=event_id,
        source_reference=reference,source_po_reference=po_reference,source_line_number=line_number,
        source_requested_at=requested_at,recovery_checked=True,
        recovery_note='The authenticated source request was rejected; review its original status.' if rejected and not cancelled else None)
    db.session.add(row);db.session.flush()
    audit('Customer delivery requested',row,after={'qty':str(qty),'warehouse':str(warehouse),'state':row.state,
        'source_po_id':str(customer_po),'source_line_id':str(line),'source_item_id':str(source.source_item_id),
        'event_id':event_id},work_id=work.id)
    if row.state=='ACCEPTED':
        backfill_dispatched_request(row,po)
    from ..notifications.services import emit_event
    users=notification_recipients(po,work)
    if not cancelled and not rejected and users:
        emit_event(event_code='FACTORY_DISPATCH_REQUESTED',user_ids=users,title='Healthcare requested dispatch',
            message=f'{po.po_ref} · {qty} · {destination}',source_type='FACTORY_DISPATCH_REQUEST',source_id=row.id,
            target_action='FACTORY_DISPATCH_REQUEST',event_key='delivery:'+event_id,permission_key='flow_dispatch_requests')
    return row



def notification_recipients(po,work):
    from ...core.models import User
    from apex_runtime.submodule_access import activity_user_condition, filter_life_recipients
    from ...core.security import administrator_user_condition
    eligible = list(db.session.scalars(select(User.id).where(User.is_active,
        db.or_(administrator_user_condition(),activity_user_condition('life','flow_dispatch_requests','view',user_id_column=User.id,include_legacy=False)),
        exists(select(Work.id).where(Work.id==work.id,work_scope(User.id)).correlate(User)))))
    return filter_life_recipients(eligible,('flow_dispatch_requests',),capability='view')


def destination(warehouse_id):
    identity=db.session.scalar(select(LifeIdentity.healthcare_identity_id).where(LifeIdentity.user_id==current_user.id))
    data=remote_call('factory/destinations',{'actor':str(identity),'id':str(warehouse_id)})
    if len(data['rows'])!=1:raise ValueError('Choose an active Healthcare destination.')
    return data['rows'][0]


@bp.get('/shipping/destinations')
def delivery_destinations():
    require('shipping')
    identity=db.session.scalar(select(LifeIdentity.healthcare_identity_id).where(LifeIdentity.user_id==current_user.id))
    return jsonify(remote_call('factory/destinations',{'actor':str(identity),'q':request.args.get('q','')[:120]}))


def validate_stage(work_ids, totals, request_id, warehouse_id=None, selections=None):
    """An optional request selects the canonical dispatch view; it reserves nothing."""
    if not request_id:
        return None
    row = db.session.scalar(select(FactoryDeliveryRequest).where(
        FactoryDeliveryRequest.id == int(request_id), FactoryDeliveryRequest.work_id.in_(work_ids),
        FactoryDeliveryRequest.state == 'ACCEPTED',FactoryDeliveryRequest.recovery_note.is_(None)).with_for_update())
    if row is None or set(work_ids) != {row.work_id}:
        raise ValueError('The delivery request does not belong to the selected PO line.')
    if row.batch_id and selections:
        selected = set(db.session.scalars(select(BatchAllocation.batch_id).where(BatchAllocation.id.in_(selections))))
        if selected != {row.batch_id}:
            raise ValueError('Select the batch specified in the delivery request, or use Direct delivery.')
    outstanding = max(0,row.qty-used([row.id]).get(row.id,0))
    if sum(totals.values()) > outstanding:
        raise ValueError('The dispatch quantity exceeds the remaining Dispatch Request quantity.')
    return row


def projection(work_ids):
    result={wid:[] for wid in work_ids}
    for row,left in requests(work_ids,history=True):
        result[row.work_id].append(dict(id=str(row.source_id),state=row.state,qty=str(row.qty),remaining=str(left),
            destination=row.destination,warehouse_id=str(row.warehouse_id) if row.warehouse_id else '',desired=str(row.desired),response=row.response or '',
            fulfilled=str(max(0,row.qty-left)),dispatch_state=('DISPATCHED' if left==0 else 'PARTIAL' if left<row.qty else 'PENDING'),
            batch_id=str(row.batch_id) if row.batch_id else '',recovery_note=row.recovery_note or ''))
    return result


def publish_pending_status(limit=10):
    """Bounded durable recovery on the existing worker, never in a stock lock.

    The migration marks historical reminders pending; ordinary changes use the
    same flag. Clearing it and creating its signed outbox record share one local
    transaction. Lost acknowledgements replay the immutable existing event.
    """
    from ...independent import integration
    from ...independent.database import new_session
    from ...independent.return_orders import customer_order
    from ..procurement.models import PurchaseOrder
    from .bridge import SourceLine
    from apex_runtime.flow_exchange import queue
    published = 0
    with new_session('life') as session:
        parents = list(session.scalars(select(Work.po_id).join(FactoryDeliveryRequest,
            FactoryDeliveryRequest.work_id == Work.id).join(SourceLine,SourceLine.po_line_id == Work.po_line_id)
            .where(FactoryDeliveryRequest.projection_pending,SourceLine.verified,
                FactoryDeliveryRequest.source_instance == SourceLine.source_instance)
            .group_by(Work.po_id).order_by(func.min(FactoryDeliveryRequest.id)).limit(max(1,min(10,limit)))))
    for po_id in parents:
        try:
            with new_session('life') as session:
                po = session.scalar(select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update(skip_locked=True))
                if po is None:
                    continue
                origin = customer_order(session.connection(),po.id)
                if origin is None:
                    continue
                records = list(session.execute(select(FactoryDeliveryRequest,SourceLine.source_line_id)
                    .join(Work,Work.id == FactoryDeliveryRequest.work_id)
                    .join(SourceLine,SourceLine.po_line_id == Work.po_line_id)
                    .where(Work.po_id == po.id,FactoryDeliveryRequest.projection_pending,SourceLine.verified,
                        SourceLine.source_instance == origin[0],FactoryDeliveryRequest.source_instance == origin[0])
                    .order_by(FactoryDeliveryRequest.id).limit(100)
                    .with_for_update(of=FactoryDeliveryRequest,skip_locked=True)))
                if not records:
                    continue
                done = dict(session.execute(_fulfilled(request_ids=[r.id for r,_ in records])).all())
                body = dict(kind='delivery_status',requests=[dict(id=str(row.source_id),line_id=str(line_id),
                    qty=str(row.qty),fulfilled=str(int(done.get(row.id,0))),state=row.state,
                    recovery_note=row.recovery_note or '')
                    for row,line_id in records])
                queue(integration,session,customer_instance=origin[0],customer_po=origin[1],
                    version=po.issued_version,body=body)
                for row,_ in records:
                    row.projection_pending=False
                session.commit()
                published += len(records)
        except ValueError as exc:
            # Keep this PO pending; another customer's valid stream can proceed.
            current_app.logger.warning('Dispatch request status needs review po=%s reason=%s',po_id,str(exc)[:250])
    return published
