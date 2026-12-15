"""Customer-owned requests and destination metadata for canonical local dispatches."""
from uuid import uuid4
from datetime import date
from flask import abort,request,jsonify,redirect,url_for,flash
from flask_login import current_user
from sqlalchemy import select,func
from ...extensions import db
from ...core.timezone import utcnow,business_today
from ...core.audit import add_audit_event
from ...independent import integration
from .models import PurchaseOrder,PurchaseOrderLine,PurchaseOrderDispatch,PurchaseOrderDispatchLine
from ..warehouses.models import Warehouse
from ..factory.proposals import can_decide_factory_proposal
from ..delivery_requests.access import can_access_order_request
from apex_runtime.flow_exchange import queue

class FactoryDeliveryRequest(db.Model):
    __tablename__='customer_factory_delivery_request'
    id=db.Column(db.BigInteger,db.Identity(),primary_key=True)
    po_id=db.Column(db.BigInteger,db.ForeignKey('purchase_orders.id'),nullable=False,index=True)
    line_id=db.Column(db.BigInteger,db.ForeignKey('purchase_order_lines.id'),nullable=False)
    warehouse_id=db.Column(db.BigInteger,db.ForeignKey('warehouses.id'),nullable=False)
    actor_id=db.Column(db.BigInteger,db.ForeignKey('users.id'),nullable=False)
    qty=db.Column(db.BigInteger,nullable=False)
    fulfilled_qty=db.Column(db.BigInteger,nullable=False,default=0,server_default='0')
    desired=db.Column(db.Date,nullable=False)
    reason=db.Column(db.String(500))
    key=db.Column(db.String(64),nullable=False,unique=True)
    state=db.Column(db.String(12),nullable=False,default='QUEUED')
    # Local immutable source snapshots. External identifiers are sent as text;
    # the only foreign keys here belong to the Healthcare database.
    item_id=db.Column(db.BigInteger,db.ForeignKey('items.id'))
    issued_version=db.Column(db.BigInteger)
    outbox_id=db.Column(db.BigInteger,db.ForeignKey('intercompany_outbox.id'),unique=True)
    recovery_event_id=db.Column(db.BigInteger,db.ForeignKey('intercompany_outbox.id'),unique=True)
    recovery_checked=db.Column(db.Boolean,nullable=False,default=True,server_default=db.false())
    recovery_note=db.Column(db.String(300))
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)
    __table_args__=(db.CheckConstraint("qty>0 AND state IN ('QUEUED','ACCEPTED','REJECTED','CANCELLED')"),
        db.Index('ix_customer_delivery_recovery','id',postgresql_where=db.text('NOT recovery_checked')))

class Destination(db.Model):
    __tablename__='factory_dispatch_destination'
    id=db.Column(db.BigInteger,db.Identity(),primary_key=True)
    dispatch_id=db.Column(db.BigInteger,db.ForeignKey('purchase_order_dispatches.id'),nullable=False,unique=True)
    warehouse_id=db.Column(db.BigInteger,db.ForeignKey('warehouses.id'),nullable=False)


def warehouse_options():
    q=request.args.get('q','').strip()[:120] if request.args.get('warehouses')=='1' else ''
    stmt=select(Warehouse).where(Warehouse.is_active)
    if q:stmt=stmt.where(db.or_(Warehouse.warehouse_name.icontains(q,autoescape=True),Warehouse.warehouse_code.icontains(q,autoescape=True)))
    if request.args.get('warehouse_id',type=int):stmt=stmt.where(Warehouse.id==request.args.get('warehouse_id',type=int))
    return list(db.session.scalars(stmt.order_by(Warehouse.warehouse_code).limit(50)))


def _free(row, pending, known_dispatched=0):
    """A request commits approved demand, not physical stock.

    The same calculation is used in the preview and under the source PO lock.
    Outstanding accepted requests are subtracted once; dispatched quantities
    already include their fulfilled portion. Stock is checked only by dispatch.
    """
    if row.get('status') in ('CANCELLED','REJECTED','COMPLETED'):
        return 0
    outstanding = max(0, int(row.get('confirmed', 0)) - max(int(row.get('dispatched', 0)),int(known_dispatched)))
    return max(0, outstanding - int(pending))


def request_body(row, po, line, warehouse):
    """Allowlisted immutable source terms for one signed request identity."""
    return dict(kind='delivery_request',actor=str(row.actor_id),request_id=str(row.id),
        request_reference='#'+str(row.id),po_reference=po.po_ref,
        line_id=str(row.line_id),line_number=line.line_number,
        item_id=str(row.item_id or line.item_id),qty=str(row.qty),
        warehouse_id=str(row.warehouse_id),
        destination=f'{warehouse.warehouse_code} · {warehouse.warehouse_name}',
        desired=str(row.desired),reason=row.reason or '',
        requested_at=row.created_at.isoformat())


def dispatched_by_line(session,po_id,line_ids=None):
    """Locally received canonical shipments can precede the flow snapshot."""
    stmt=select(PurchaseOrderDispatchLine.purchase_order_line_id,
        func.sum(PurchaseOrderDispatchLine.dispatched_qty)).join(PurchaseOrderDispatch,
            PurchaseOrderDispatch.id==PurchaseOrderDispatchLine.dispatch_id).where(
            PurchaseOrderDispatchLine.purchase_order_id==po_id,PurchaseOrderDispatch.is_active)
    if line_ids is not None:stmt=stmt.where(PurchaseOrderDispatchLine.purchase_order_line_id.in_(line_ids))
    return {str(key):int(qty) for key,qty in session.execute(stmt.group_by(
        PurchaseOrderDispatchLine.purchase_order_line_id))}


def context(po, lines, can_request):
    params = request.form if request.method == 'POST' else request.args
    size = max(1, min(100, params.get('delivery_size', 10, type=int)))
    dr = FactoryDeliveryRequest
    # Local signed acknowledgements are authoritative even while the larger
    # factory snapshot is in transit. Count every page and each request once.
    total = int(db.session.scalar(select(func.count(dr.id)).where(dr.po_id == po.id)))
    pages = max(1, (total + size - 1) // size)
    page = max(1, min(pages, params.get('delivery_page', 1, type=int)))
    rows = db.session.scalars(select(dr).where(dr.po_id == po.id).order_by(dr.id.desc())
        .limit(size).offset((page-1)*size)).all() if total else []
    return dict(delivery_rows=rows,delivery_page=page,delivery_size=size,
                delivery_pages=pages,delivery_total=total)


def reconcile(po_id,body):
    ids=[int(value['id']) for line in body['lines'] for value in line.get('delivery_requests',[])]
    requests={r.id:r for r in db.session.scalars(select(FactoryDeliveryRequest).where(FactoryDeliveryRequest.po_id==po_id,FactoryDeliveryRequest.id.in_(ids)).with_for_update())} if ids else {}
    for line in body['lines']:
        for value in line.get('delivery_requests',[]):
            r=requests.get(int(value['id']))
            if r and r.line_id==int(line['line_id']) and value['state'] in ('ACCEPTED','REJECTED','CANCELLED'):
                r.state=value['state']
                if 'recovery_note' in value:
                    r.recovery_note=str(value['recovery_note'] or '')[:300] or None
                if 'fulfilled' in value:
                    done=int(value['fulfilled'])
                    if not 0<=done<=r.qty or int(value['qty'])!=r.qty:
                        raise ValueError('Invalid signed delivery fulfillment quantity.')
                    r.fulfilled_qty=done
    loads={x['ref']:x for line in body['lines'] for x in line.get('loads',[]) if x.get('dispatched') and x.get('warehouse_id')}
    if not loads:return
    dispatches=list(db.session.scalars(select(PurchaseOrderDispatch).where(PurchaseOrderDispatch.purchase_order_id==po_id,PurchaseOrderDispatch.dispatch_ref.in_(loads))))
    old={d.dispatch_id:d for d in db.session.scalars(select(Destination).where(Destination.dispatch_id.in_([d.id for d in dispatches])))}
    destinations={int(loads[d.dispatch_ref]['warehouse_id']) for d in dispatches}
    if destinations and set(db.session.scalars(select(Warehouse.id).where(Warehouse.id.in_(destinations)))) != destinations:
        raise ValueError('Unknown Healthcare destination.')
    for d in dispatches:
        wid=int(loads[d.dispatch_ref]['warehouse_id'])
        if d.id in old:
            if old[d.id].warehouse_id!=wid:raise ValueError('Dispatch destination changed after handoff.')
        else:db.session.add(Destination(dispatch_id=d.id,warehouse_id=wid))


def submit(po_id):
    """Retired creation endpoint retained for stale clients and bookmarks."""
    if not 0 < po_id < 2**63:
        abort(404)
    po = db.session.get(PurchaseOrder,po_id)
    if not po or not can_decide_factory_proposal(current_user,po) or not can_access_order_request(current_user,po):
        abort(403)
    message = "Request Delivery for Sierra Life is currently unavailable. Existing requests remain in order history."
    if request.is_json or request.accept_mimetypes.best == "application/json" or request.headers.get('X-Requested-With'):
        return jsonify(ok=False, error=message, message=message), 410
    return message, 410, {"Content-Type":"text/plain; charset=utf-8"}


def apply_destinations(po_id,peer,records,resolve):
    if not isinstance(records,list) or len(records)>1000:raise ValueError('Invalid dispatch destinations.')
    for value in records:
        did=resolve((peer,'purchase_order_dispatches',int(value['dispatch'])))
        dispatch=db.session.get(PurchaseOrderDispatch,did)
        wid=int(value['warehouse'])
        warehouse=db.session.get(Warehouse,wid)
        if not dispatch or dispatch.purchase_order_id!=po_id or not warehouse:
            raise ValueError('Check the signed dispatch destination identity.')
        old=db.session.scalar(select(Destination).where(Destination.dispatch_id==did))
        if old and old.warehouse_id!=wid:raise ValueError('Dispatch destination is immutable.')
        if not old:db.session.add(Destination(dispatch_id=did,warehouse_id=wid))
    db.session.flush()


def receive_status(po, body, peer, event_id):
    """Apply one bounded signed reminder projection, independent of PO edits."""
    from copy import deepcopy
    from .factory_progress import Progress
    values=body.get('requests')
    if not isinstance(values,list) or not 1<=len(values)<=100:
        raise ValueError('Invalid bounded delivery status update.')
    normalized={}
    for value in values:
        if not isinstance(value,dict):
            raise ValueError('Invalid delivery status record.')
        fields=('id','line_id','qty','fulfilled')
        if any(isinstance(value.get(k),bool) or not str(value.get(k,'')).isdigit() for k in fields):
            raise ValueError('Invalid delivery status quantity or identity.')
        key,line_id,qty,done=(int(value[k]) for k in fields)
        state=value.get('state')
        if (not all(0<x<2**63 for x in (key,line_id,qty)) or not 0<=done<=qty
                or key in normalized or state not in ('ACCEPTED','REJECTED','CANCELLED')):
            raise ValueError('Invalid delivery status identity or quantity.')
        note=value.get('recovery_note','')
        if not isinstance(note,str) or len(note)>300:
            raise ValueError('Invalid dispatch request review note.')
        normalized[key]=(line_id,qty,done,state,note or None)
    rows=list(db.session.scalars(select(FactoryDeliveryRequest).where(
        FactoryDeliveryRequest.po_id==po.id,FactoryDeliveryRequest.id.in_(normalized))
        .order_by(FactoryDeliveryRequest.id).with_for_update()))
    if {r.id for r in rows}!=set(normalized):
        raise ValueError('The original Healthcare delivery request is unavailable.')
    for row in rows:
        line_id,qty,done,state,_=normalized[row.id]
        if row.line_id!=line_id or row.qty!=qty:
            raise ValueError('Delivery status does not match its original Healthcare PO line and quantity.')
    changes=[]
    for row in rows:
        _,_,done,state,note=normalized[row.id]
        if row.fulfilled_qty!=done or row.state!=state or row.recovery_note!=note:
            changes.append(dict(request_id=str(row.id),previous=str(row.fulfilled_qty),fulfilled=str(done),state=state))
            row.fulfilled_qty,row.state=done,state
            row.recovery_note=note
    if changes:
        progress=db.session.scalar(select(Progress).where(Progress.po_id==po.id).with_for_update())
        if progress:
            snapshot=deepcopy(progress.snapshot)
            for line in (snapshot or {}).get('lines',[]):
                for value in line.get('delivery_requests',[]):
                    terms=normalized.get(int(value['id']))
                    if terms:
                        _,qty,done,state,note=terms
                        value.update(state=state,fulfilled=str(done),remaining=str(qty-done),
                            dispatch_state='DISPATCHED' if done==qty else 'PARTIAL' if done else 'PENDING',
                            recovery_note=note or '')
            progress.snapshot=snapshot
            progress.updated_at=utcnow()
        add_audit_event(module='procurement',action='factory_delivery_status_received',entity_type='purchase_order',
            entity_id=po.id,reference=po.po_ref,summary='Signed dispatch request balances synchronized.',
            metadata={'event_id':event_id,'source_instance':peer,'requests':changes})
