"""Approved manufacturing commitments use the existing Operations Sales PO ledger."""
from collections import defaultdict
from functools import wraps
from flask import render_template,request,redirect,url_for
from flask_login import current_user
from sqlalchemy import select,func,text,exists,case
from sqlalchemy.orm import joinedload
from ...extensions import db
from ...core.references import next_reference
from ...core.timezone import utcnow
from ..operations.models import OperationsOrder,OperationsOrderLine
from ..items.models import Item
from .models import Work,Schedule,Child
from .common import can,require,work_scope,page,audit,serialize
from . import bp

class SalesLink(db.Model):
    __tablename__='flow_sales_link'
    id=db.Column(db.BigInteger,db.Identity(),primary_key=True)
    po_id=db.Column(db.BigInteger,db.ForeignKey('purchase_orders.id'),nullable=False,unique=True)
    sales_order_id=db.Column(db.BigInteger,db.ForeignKey('operations_orders.id'),nullable=False,unique=True)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)


def _factory_write(fn):
    @wraps(fn)
    def wrapped(*args,**kwargs):
        # ensure_sales delegates to this same guarded service. A transaction's
        # existing guard covers nested calls without repeated SQL settings.
        if db.session.info.get('flow_sales_write_depth'):
            return fn(*args,**kwargs)
        previous=db.session.execute(text("SELECT current_setting('apex.factory_sales_write',true)")).scalar() or ''
        db.session.execute(text("SELECT set_config('apex.factory_sales_write','yes',true)"))
        db.session.info['flow_sales_write_depth']=1
        try:
            result=fn(*args,**kwargs)
            db.session.flush()
            db.session.execute(text("SELECT set_config('apex.factory_sales_write',:previous,true)"),{'previous':previous})
            return result
        finally:
            db.session.info.pop('flow_sales_write_depth',None)
    return wrapped


@_factory_write
def ensure_sales(po_id):
    """The caller holds the factory transaction lock. Never adopt by a name."""
    works=list(db.session.scalars(select(Work).where(Work.po_id==po_id).options(joinedload(Work.item),joinedload(Work.po),joinedload(Work.po_line)).order_by(Work.id).with_for_update(of=Work)))
    if not any(w.confirmed or w.sales_line_id for w in works):return
    link=db.session.scalar(select(SalesLink).where(SalesLink.po_id==po_id).with_for_update())
    if not link:
        po=works[0].po
        external=po.po_ref
        if db.session.scalar(select(OperationsOrder.id).where(OperationsOrder.external_po_number==external)):
            raise ValueError('The factory PO reference already belongs to a Sales PO. Review the existing record before linking.')
        order=OperationsOrder(operations_ref=next_reference('OPS'),external_po_number=external,created_by=None,updated_by=None)
        db.session.add(order);db.session.flush()
        link=SalesLink(po_id=po_id,sales_order_id=order.id);db.session.add(link);db.session.flush()
    rows={r.id:r for r in db.session.scalars(select(OperationsOrderLine).where(OperationsOrderLine.id.in_([w.sales_line_id for w in works if w.sales_line_id])).with_for_update())}
    from .schedule_lines import ScheduleLine
    sources=dict(db.session.execute(select(ScheduleLine.work_id,ScheduleLine.source_work_id).where(
        ScheduleLine.work_id.in_([w.id for w in works])).order_by(ScheduleLine.id)).all())
    work_by_id={w.id:w for w in works}
    commercial=('item_type','area','area_id','type','po_type_id','hospital','delivery_location',
        'price_wo_vat','price_w_vat','vat_rate','moh_code','hospital_code','hospital_internal_po',
        'tender','update_date','remarks','supervisor','med_rep','supervisor_user_id','salesman_user_id')
    for w in works:
        if not w.confirmed and not w.sales_line_id:continue
        row=rows.get(w.sales_line_id)
        if row is None:
            row=OperationsOrderLine(operations_order_id=link.sales_order_id,line_number=w.po_line.line_number,item_id=w.item_id,item_code=w.item.item_code,product_description=w.item.item_name,quantity=w.confirmed,remaining=w.confirmed,on_hold=0,booked=0,delivered=0,is_active=True,remarks='Healthcare '+str(w.po.customer_po_reference or ''))
            source_work=work_by_id.get(sources.get(w.id))
            original=rows.get(source_work.sales_line_id) if source_work else None
            if original:
                if original.line_type!='NORMAL' or original.is_cancelled or not original.is_active:
                    raise ValueError('Review the original commercial Sales line before splitting it.')
                for field in commercial:setattr(row,field,getattr(original,field))
            db.session.add(row);db.session.flush();w.sales_line_id=row.id
            rows[row.id]=row
        if row.operations_order_id!=link.sales_order_id or row.item_id!=w.item_id:
            raise ValueError('Review the permanent factory Sales PO relationship.')
        row.quantity=w.confirmed
        row.is_active=bool(w.confirmed);row.is_cancelled=not w.confirmed
        row.schedule_date=w.due_date
        row.line_number=w.po_line.line_number
        row.updated_at=utcnow()
    db.session.flush()
    sync_sales_quantities([w.id for w in works])
    audit('Factory Sales PO synchronized',link,after={'sales_order_id':str(link.sales_order_id),'work_ids':[str(w.id) for w in works]})
    db.session.flush()


@_factory_write
def sync_sales_quantities(work_ids):
    """Update the existing Sales line caches inside the factory transaction.

    Factory booked quantity follows active commitments and output retained from
    cancelled runs, less reviewed loss/rejection. Dispatch never reopens demand.
    """
    from .production_order_models import ProductionOrder
    from .production_models import Batch,BatchAllocation
    from .shipping_models import Load,LoadLine
    from ..procurement.models import PurchaseOrderDispatch
    from ..procurement.ready_models import ReadyToShipLine
    ids=sorted({int(i) for i in work_ids})
    if not ids:return
    db.session.flush()
    rows=list(db.session.execute(select(Work,OperationsOrderLine).join(OperationsOrderLine,
        OperationsOrderLine.id==Work.sales_line_id).where(Work.id.in_(ids)).with_for_update(of=OperationsOrderLine)))
    from .production_orders import committed_work_qty
    committed=committed_work_qty(ids)
    from .planning_models import Slot,SlotPart
    legacy_planned=dict(db.session.execute(select(SlotPart.work_id,func.sum(SlotPart.qty)).join(Slot).where(
        SlotPart.work_id.in_(ids),Slot.status.in_(['CONFIRMED','RUNNING']),
        ~exists(select(ProductionOrder.id).where(ProductionOrder.slot_id==Slot.id,ProductionOrder.status!='CANCELLED'))
        ).group_by(SlotPart.work_id)).all())
    # Opening output is a separate, explicitly linked commitment. Produced
    # output from a ProductionOrder is already contained in its commitment.
    output={wid:(int(observed),int(opening)) for wid,observed,opening in db.session.execute(
        select(BatchAllocation.work_id,func.sum(BatchAllocation.produced_qty),func.sum(case(
            (Batch.production_order_id.is_(None),BatchAllocation.produced_qty-BatchAllocation.rejected_qty),else_=0)))
        .join(Batch,Batch.id==BatchAllocation.batch_id).where(BatchAllocation.work_id.in_(ids),
            Batch.status=='COMPLETED',~Batch.is_run).group_by(BatchAllocation.work_id))}
    # Only the canonical active dispatched quantity is needed here. Loading
    # every transport, pick, batch and receipt to update one numeric cache was
    # an unnecessary repeated projection on each production mutation.
    dispatched=dict(db.session.execute(select(LoadLine.work_id,func.sum(ReadyToShipLine.staged_qty))
        .join(Load,Load.id==LoadLine.load_id).join(PurchaseOrderDispatch,PurchaseOrderDispatch.id==Load.dispatch_id)
        .join(ReadyToShipLine,ReadyToShipLine.id==LoadLine.ready_line_id)
        .where(LoadLine.work_id.in_(ids),PurchaseOrderDispatch.is_active).group_by(LoadLine.work_id)).all())
    for work,line in rows:
        observed,opening=output.get(work.id,(0,0))
        booked=int(committed.get(work.id,0))+opening
        if int(work.produced or 0)>observed:
            # Preserve unexplained legacy output until its existing review path
            # provides exact attribution; never make that quantity bookable.
            booked=max(booked,int(work.produced))
        booked+=int(legacy_planned.get(work.id,0))
        if booked>work.confirmed:raise ValueError('Production commitments exceed the approved Sales quantity.')
        line.quantity=work.confirmed;line.on_hold=0;line.booked=booked
        line.delivered=int(dispatched.get(work.id,0))
        line.remaining=work.confirmed-booked;line.updated_at=utcnow()
    db.session.flush()


def _sales_read(fn):
    @wraps(fn)
    def wrapped(*args,**kwargs):
        from ...independent.ownership import factory_sales_query
        with factory_sales_query():return fn(*args,**kwargs)
    return wrapped


@_sales_read
def order_view():
    require(('orders','confirmed','planner','production','shipping','reports'))
    from .order_workspace import order_workspace
    return order_workspace(sales=True)


@bp.post('/sales/initialize')
def initialize_sales():
    require('admin',True);serialize()
    reason=request.form.get('reason','').strip()
    if not reason:raise ValueError('Enter the reason for linking the approved records.')
    ids=list(db.session.scalars(select(Work.po_id).where(Work.confirmed>0,Work.sales_line_id.is_(None),work_scope()).distinct().order_by(Work.po_id).limit(100)))
    for po_id in ids:ensure_sales(po_id)
    from ...core.audit import add_audit_event
    add_audit_event(module='factory',action='sales_initialized',entity_type='flow_sales_link',summary='Approved orders linked to Sales PO.',metadata={'po_ids':[str(x) for x in ids],'reason':reason})
    db.session.commit()
    return redirect(url_for('operations.order_tracking'))
