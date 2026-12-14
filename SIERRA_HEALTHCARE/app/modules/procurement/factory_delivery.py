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
from .models import PurchaseOrder,PurchaseOrderLine,PurchaseOrderDispatch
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
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)
    __table_args__=(db.CheckConstraint("qty>0 AND state IN ('QUEUED','ACCEPTED','REJECTED','CANCELLED')"),)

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


def _free(row, queued):
    """Same eligibility for the preview and the locked transaction."""
    reserved = sum(int(r['remaining']) for r in row.get('delivery_requests', []) if r['state']=='ACCEPTED')
    return max(0, int(row.get('available_delivery', 0)) - int(queued) - reserved)


def context(po, lines, can_request):
    params = request.form if request.method == 'POST' else request.args
    size = max(1, min(100, params.get('delivery_size', 10, type=int)))
    dr = FactoryDeliveryRequest
    # One indexed scan computes both the pager and pending quantities, including
    # requests on other pages that the factory has not yet acknowledged.
    grouped = db.session.execute(select(dr.line_id, func.count(dr.id),
        func.sum(dr.qty).filter(dr.state == 'QUEUED')).where(dr.po_id == po.id).group_by(dr.line_id)).all()
    total = sum(count for _, count, _ in grouped)
    queued = {str(line): qty or 0 for line, _, qty in grouped}
    free = {key: _free(row, queued.get(key, 0)) for key, row in lines.items()} if can_request else {}
    pages = max(1, (total + size - 1) // size)
    page = max(1, min(pages, params.get('delivery_page', 1, type=int)))
    rows = db.session.scalars(select(dr).where(dr.po_id == po.id).order_by(dr.id.desc())
        .limit(size).offset((page-1)*size)).all() if total else []
    return dict(delivery_rows=rows, delivery_key=uuid4().hex, delivery_free=free,
        delivery_warehouses=warehouse_options() if any(free.values()) else [],
        delivery_page=page, delivery_size=size, delivery_pages=pages, delivery_total=total,
        delivery_min_date=business_today())


def reconcile(po_id,body):
    ids=[int(value['id']) for line in body['lines'] for value in line.get('delivery_requests',[])]
    requests={r.id:r for r in db.session.scalars(select(FactoryDeliveryRequest).where(FactoryDeliveryRequest.po_id==po_id,FactoryDeliveryRequest.id.in_(ids)).with_for_update())} if ids else {}
    for line in body['lines']:
        for value in line.get('delivery_requests',[]):
            r=requests.get(int(value['id']))
            if r and r.line_id==int(line['line_id']) and value['state'] in ('ACCEPTED','REJECTED','CANCELLED'):
                r.state=value['state']
                if 'fulfilled' in value:
                    done=int(value['fulfilled'])
                    if not 0<=done<=r.qty or int(value['qty'])!=r.qty:
                        raise ValueError('Invalid signed delivery fulfillment quantity.')
                    r.fulfilled_qty=done
    loads={x['ref']:x for line in body['lines'] for x in line['loads'] if x.get('dispatched') and x.get('warehouse_id')}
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
    from .factory_progress import Progress
    po=db.session.scalar(select(PurchaseOrder).where(PurchaseOrder.id==po_id).with_for_update())
    if not po or not can_decide_factory_proposal(current_user,po) or not can_access_order_request(current_user,po):abort(403)
    progress=db.session.scalar(select(Progress).where(Progress.po_id==po_id).with_for_update())
    key=request.form.get('request_key','')
    if not 33<len(key)<=64 or any(c not in '0123456789abcdef-' for c in key):abort(400)
    prior=db.session.scalar(select(FactoryDeliveryRequest).where(FactoryDeliveryRequest.key==key))
    if prior:
        if (prior.po_id!=po_id or prior.actor_id!=current_user.id or
            any(str(getattr(prior,k))!=request.form.get(k,'') for k in ('line_id','qty','warehouse_id','desired')) or
            (prior.reason or '')!=request.form.get('reason','').strip()):abort(409)
        if request.accept_mimetypes.best=='application/json':
            from .factory_progress import panel
            return jsonify(ok=True,html=panel(po,request.form.get('mode','full')))
        return redirect(url_for('procurement.my_order_details',po_id=po_id))
    try:
        line_id=int(request.form['line_id']);qty=int(request.form['qty']);wid=int(request.form['warehouse_id'])
        desired=date.fromisoformat(request.form['desired']);reason=request.form.get('reason','').strip()
    except (ValueError,KeyError):abort(400)
    row=next((r for r in (progress.snapshot or {}).get('lines',[]) if r['line_id']==str(line_id)),None) if progress else None
    wh=db.session.scalar(select(Warehouse).where(Warehouse.id==wid,Warehouse.is_active))
    if not row or not wh or qty<=0 or qty>=2**63 or desired<business_today() or len(reason)>500:abort(400)
    if progress.issued_version!=po.issued_version or po.document_version!=po.issued_version or po.status=='CANCELLED':abort(409)
    existing=int(db.session.scalar(select(func.coalesce(func.sum(FactoryDeliveryRequest.qty),0)).where(FactoryDeliveryRequest.po_id==po_id,FactoryDeliveryRequest.line_id==line_id,FactoryDeliveryRequest.state=='QUEUED')))
    free=_free(row,existing)
    if qty>free:abort(409,description='Released quantity changed. Refresh the PO before requesting delivery.')
    r=FactoryDeliveryRequest(po_id=po_id,line_id=line_id,warehouse_id=wid,actor_id=current_user.id,qty=qty,desired=desired,reason=reason,key=key)
    db.session.add(r);db.session.flush()
    instance=integration.database_identity(db.session.connection(),'healthcare')
    queue(integration,db.session(),customer_instance=instance,customer_po=po_id,version=po.issued_version,
        body=dict(kind='delivery_request',actor=str(current_user.id),request_id=str(r.id),line_id=str(line_id),qty=str(qty),
                  warehouse_id=str(wid),destination=f'{wh.warehouse_code} · {wh.warehouse_name}',desired=str(desired),reason=reason))
    add_audit_event(module='procurement',action='factory_delivery_requested',entity_type='purchase_order',entity_id=po_id,
        reference=po.po_ref,summary='Delivery requested from released factory stock.',metadata={'request':str(r.id),'line':str(line_id),'quantity':str(qty)})
    progress.updated_at=utcnow()
    db.session.commit()
    if request.accept_mimetypes.best=='application/json':
        from .factory_progress import panel
        return jsonify(ok=True,html=panel(po,request.form.get('mode','full')))
    flash('Delivery requested. Waiting for the factory acknowledgement.','success')
    return redirect(url_for('procurement.my_order_details',po_id=po_id))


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
        normalized[key]=(line_id,qty,done,state)
    rows=list(db.session.scalars(select(FactoryDeliveryRequest).where(
        FactoryDeliveryRequest.po_id==po.id,FactoryDeliveryRequest.id.in_(normalized))
        .order_by(FactoryDeliveryRequest.id).with_for_update()))
    if {r.id for r in rows}!=set(normalized):
        raise ValueError('The original Healthcare delivery request is unavailable.')
    for row in rows:
        line_id,qty,done,state=normalized[row.id]
        if row.line_id!=line_id or row.qty!=qty:
            raise ValueError('Delivery status does not match its original Healthcare PO line and quantity.')
    changes=[]
    for row in rows:
        _,_,done,state=normalized[row.id]
        if row.fulfilled_qty!=done or row.state!=state:
            changes.append(dict(request_id=str(row.id),previous=str(row.fulfilled_qty),fulfilled=str(done),state=state))
            row.fulfilled_qty,row.state=done,state
    if changes:
        progress=db.session.scalar(select(Progress).where(Progress.po_id==po.id).with_for_update())
        if progress:
            snapshot=deepcopy(progress.snapshot)
            for line in (snapshot or {}).get('lines',[]):
                for value in line.get('delivery_requests',[]):
                    terms=normalized.get(int(value['id']))
                    if terms:
                        _,qty,done,state=terms
                        value.update(state=state,fulfilled=str(done),remaining=str(qty-done),
                            dispatch_state='DISPATCHED' if done==qty else 'PARTIAL' if done else 'PENDING')
            progress.snapshot=snapshot
            progress.updated_at=utcnow()
        add_audit_event(module='procurement',action='factory_delivery_status_received',entity_type='purchase_order',
            entity_id=po.id,reference=po.po_ref,summary='Signed dispatch request balances synchronized.',
            metadata={'event_id':event_id,'source_instance':peer,'requests':changes})
