"""Signed customer delivery requests and shipment commitment checks."""
from datetime import date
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
from .common import require,audit,can,page,tr,work_scope

class FactoryDeliveryRequest(db.Model):
    __tablename__='flow_delivery_request'
    id=db.Column(db.BigInteger,db.Identity(),primary_key=True)
    source_id=db.Column(db.BigInteger,nullable=False,unique=True)
    work_id=db.Column(db.BigInteger,db.ForeignKey('flow_work.id'),nullable=False,index=True)
    qty=db.Column(db.BigInteger,nullable=False)
    warehouse_id=db.Column(db.BigInteger)
    source_instance=db.Column(db.String(36))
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
        db.Index('ix_flow_delivery_request_publish','work_id','id',postgresql_where=db.text('projection_pending')))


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
    outstanding = db.and_(FactoryDeliveryRequest.state == 'ACCEPTED', remaining > 0)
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


def fulfill_dispatch(load, po, dispatch_lines):
    """FIFO by request creation/ID, then permanent pick ID, within the PO lock.

    Exact Work/PO line, verified customer and optional Batch ID must match.
    A pick unit may fulfill at most one request. Selecting a request is only a
    navigation hint: it cannot reserve stock or skip an older eligible request.
    Existing links make repeated calls and lost acknowledgements harmless.
    """
    from ...independent.return_orders import customer_order
    from .shipping_models import LoadPick
    origin = customer_order(db.session.connection(), po.id)
    if origin is None or not load.dispatch_id or not load.dispatch.is_active:
        return 0
    work_ids = sorted(dispatch_lines)
    pending = list(db.session.scalars(select(FactoryDeliveryRequest).where(
        FactoryDeliveryRequest.work_id.in_(work_ids), FactoryDeliveryRequest.state == 'ACCEPTED',
        FactoryDeliveryRequest.source_instance == origin[0],
        FactoryDeliveryRequest.created_at <= load.dispatch.created_at)
        .order_by(FactoryDeliveryRequest.created_at, FactoryDeliveryRequest.id).with_for_update()))
    if not pending:
        return 0
    fulfilled = used([r.id for r in pending])
    picks = {p.id: (line.work_id, p) for line in load.lines for p in line.picks}
    assigned = dict(db.session.execute(select(DeliveryFulfillment.load_pick_id, func.sum(DeliveryFulfillment.qty))
        .where(DeliveryFulfillment.load_pick_id.in_(picks), DeliveryFulfillment.reversed_at.is_(None))
        .group_by(DeliveryFulfillment.load_pick_id)).all())
    batch_ids = dict(db.session.execute(select(BatchAllocation.id, BatchAllocation.batch_id).where(
        BatchAllocation.id.in_([p.allocation_id for _, p in picks.values()]))).all())
    created = 0
    for row in pending:
        remaining = max(0, row.qty - fulfilled.get(row.id, 0))
        for pick_id, (work_id, pick) in sorted(picks.items()):
            if not remaining:
                break
            if work_id != row.work_id or (row.batch_id and row.batch_id != batch_ids[pick.allocation_id]):
                continue
            qty = min(remaining, max(0, pick.qty - int(assigned.get(pick_id, 0))))
            if not qty:
                continue
            link = DeliveryFulfillment(request_id=row.id, dispatch_line_id=dispatch_lines[work_id].id,
                load_pick_id=pick_id, qty=qty)
            db.session.add(link)
            remaining -= qty
            assigned[pick_id] = int(assigned.get(pick_id, 0)) + qty
            created += 1
            row.projection_pending = True
            db.session.info.setdefault('flow_delivery_changed', set()).add(row.id)
            audit('Delivery request fulfilled by dispatch', row,
                after={'dispatch_line_id': str(link.dispatch_line_id), 'load_pick_id': str(pick_id), 'qty': str(qty)},
                work_id=work_id)
    db.session.flush()
    return created


def request_status(row, remaining):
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
        stmt = stmt.where(FactoryDeliveryRequest.state == 'ACCEPTED', remaining > 0)
    elif state == 'dispatched':
        stmt = stmt.where(FactoryDeliveryRequest.state == 'ACCEPTED', remaining == 0)
    elif state == 'cancelled':
        stmt = stmt.where(FactoryDeliveryRequest.state.in_(('REJECTED', 'CANCELLED')))
    elif state != 'all':
        abort(400)
    if q:
        stmt = stmt.where(db.or_(PurchaseOrder.po_ref.icontains(q, autoescape=True),
            Item.item_code.icontains(q, autoescape=True), Item.item_name.icontains(q, autoescape=True)))
    # Paginate IDs first; retain two-column result without SQLAlchemy paginate's
    # scalar coercion, then retrieve only the requested, authorized rows.
    paging = page(stmt.with_only_columns(FactoryDeliveryRequest.id).order_by(
        FactoryDeliveryRequest.created_at, FactoryDeliveryRequest.id))
    ids = paging.items
    values = list(db.session.execute(stmt.where(FactoryDeliveryRequest.id.in_(ids)).order_by(
        FactoryDeliveryRequest.created_at, FactoryDeliveryRequest.id))) if ids else []
    works = {w.id: w for w in db.session.scalars(select(Work).where(Work.id.in_([r.work_id for r, _ in values]))
        .options(joinedload(Work.po), joinedload(Work.po_line), joinedload(Work.item)))} if values else {}
    batches = {b.id: b for b in db.session.scalars(select(Batch).where(Batch.id.in_([r.batch_id for r, _ in values if r.batch_id])))} if values else {}
    return render_template('flow/dispatch_requests.html', title=tr('Dispatch Request', 'طلب الإرسال'),
        rows=paging, values=values, works=works, batches=batches, status=state, q=q,
        request_status=request_status, can_ship=can('shipping'))


def available(work_id):
    return int(db.session.scalar(select(func.coalesce(func.sum(BatchAllocation.released_qty-BatchAllocation.ready_qty-BatchAllocation.dispatched_qty),0))
        .join(Batch,Batch.id==BatchAllocation.batch_id).where(BatchAllocation.work_id==work_id,
            Batch.status=='COMPLETED',~Batch.held,Batch.exp_date>business_today())) or 0)


def incoming(po,body,peer,event_id):
    from .bridge import SourceLine
    actor=db.session.scalar(select(LifeIdentity.healthcare_identity_id).where(LifeIdentity.user_id==po.requester_id))
    if not actor or str(actor)!=body.get('actor'):
        raise ValueError('Delivery request needs the authorized customer identity.')
    source_id=int(body['request_id']);line=int(body['line_id']);qty=int(body['qty'])
    warehouse=int(body['warehouse_id']) if body.get('warehouse_id') else None
    batch_id=int(body['batch_id']) if body.get('batch_id') else None
    if not all(0<v<2**63 for v in (source_id,line,qty)) or (warehouse is not None and not 0<warehouse<2**63) or (batch_id is not None and not 0<batch_id<2**63):
        raise ValueError('Invalid delivery quantity or identity.')
    old=db.session.scalar(select(FactoryDeliveryRequest).where(FactoryDeliveryRequest.source_id==source_id))
    if old:return
    work=db.session.scalar(select(Work).join(SourceLine,SourceLine.po_line_id==Work.po_line_id).where(
        Work.po_id==po.id,SourceLine.source_instance==peer,SourceLine.source_line_id==line).with_for_update(of=Work))
    if not work:raise ValueError('Unknown source PO line.')
    desired=date.fromisoformat(body['desired']);destination=str(body['destination']).strip();reason=str(body.get('reason','')).strip()
    if not destination or len(destination)>255 or len(reason)>500:raise ValueError('Invalid destination.')
    if batch_id and not db.session.scalar(select(BatchAllocation.id).where(BatchAllocation.work_id == work.id, BatchAllocation.batch_id == batch_id)):
        raise ValueError('Requested batch does not belong to the verified PO line.')
    # A delivery request is a reminder, not a stock hold. Final dispatch alone
    # validates and consumes live released stock.
    valid=work.status=='CONFIRMED' and desired>=business_today() and qty<=work.confirmed
    row=FactoryDeliveryRequest(source_id=source_id,source_instance=peer,batch_id=batch_id,work_id=work.id,qty=qty,warehouse_id=warehouse,destination=destination,
        desired=desired,reason=reason,state='ACCEPTED' if valid else 'REJECTED',
        response=None if valid else 'Confirmed quantity or schedule changed. Review and request again.')
    db.session.add(row);db.session.flush()
    audit('Customer delivery requested',row,after={'qty':str(qty),'warehouse':str(warehouse),'state':row.state},work_id=work.id)
    from ..notifications.services import emit_event
    users=notification_recipients(po,work)
    if valid and users:
        emit_event(event_code='FACTORY_PROGRESS_UPDATED',user_ids=users,title='Healthcare requested delivery',
            message=f'{po.po_ref} · {qty} · {destination}',source_type='PURCHASE_ORDER',source_id=po.id,
            target_action='FACTORY_DELIVERY',event_key='delivery:'+event_id,permission_key='flow_shipping')



def notification_recipients(po,work):
    from .common import factory_customer_scope
    from .master_models import ProductionLine
    from ...independent.models import LifeCustomerOrder
    from ..procurement.models import PurchaseOrder
    return list(db.session.scalars(select(TeamAccess.user_id)
        .join(ProductionLine,ProductionLine.id==TeamAccess.line_id)
        .join(Work,Work.line_id==ProductionLine.id)
        .join(PurchaseOrder,PurchaseOrder.id==Work.po_id)
        .join(LifeCustomerOrder,LifeCustomerOrder.purchase_order_id==PurchaseOrder.id)
        .where(Work.id==work.id,TeamAccess.active,ProductionLine.active,
               factory_customer_scope(TeamAccess.user_id)).distinct()))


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
        FactoryDeliveryRequest.state == 'ACCEPTED').with_for_update())
    if row is None or set(work_ids) != {row.work_id}:
        raise ValueError('The delivery request does not belong to the selected PO line.')
    if row.batch_id and selections:
        selected = set(db.session.scalars(select(BatchAllocation.batch_id).where(BatchAllocation.id.in_(selections))))
        if selected != {row.batch_id}:
            raise ValueError('Select the batch specified in the delivery request, or use Direct delivery.')
    return row


def projection(work_ids):
    result={wid:[] for wid in work_ids}
    for row,left in requests(work_ids,history=True):
        result[row.work_id].append(dict(id=str(row.source_id),state=row.state,qty=str(row.qty),remaining=str(left),
            destination=row.destination,warehouse_id=str(row.warehouse_id) if row.warehouse_id else '',desired=str(row.desired),response=row.response or '',
            fulfilled=str(max(0,row.qty-left)),dispatch_state=('DISPATCHED' if left==0 else 'PARTIAL' if left<row.qty else 'PENDING'),
            batch_id=str(row.batch_id) if row.batch_id else ''))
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
                    qty=str(row.qty),fulfilled=str(int(done.get(row.id,0))),state=row.state)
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
