"""Batched, customer-safe schedule and output projection for one linked PO."""
from collections import defaultdict
from sqlalchemy import select,func,case
from ...extensions import db
from ...independent.models import LifeReceiptAcknowledgement as Ack
from .models import Work
from .production_order_models import ProductionOrder
from .production_models import Batch,BatchAllocation


def details(work_ids):
    keys=('booked','pending_production','under_production','produced','quarantine','released','ready','dispatched','received')
    work={wid:{key:0 for key in keys} for wid in work_ids}
    schedules=defaultdict(lambda:{key:0 for key in keys})
    batches=defaultdict(list)
    # One filtered aggregate supplies both Work and Schedule commitments, plus
    # pending/running balances. Previously the same production ledger was
    # aggregated three times for every order projection.
    rejected=(select(Batch.production_order_id.label('oid'),func.sum(BatchAllocation.rejected_qty).label('qty'))
        .join(BatchAllocation,BatchAllocation.batch_id==Batch.id)
        .where(Batch.production_order_id.in_(select(ProductionOrder.id).where(ProductionOrder.work_id.in_(work_ids))))
        .group_by(Batch.production_order_id).subquery())
    retained=case((ProductionOrder.status=='CANCELLED',ProductionOrder.produced_qty),
        else_=ProductionOrder.qty-ProductionOrder.loss_qty)
    remaining=ProductionOrder.qty-ProductionOrder.produced_qty-ProductionOrder.loss_qty
    orders=db.session.execute(select(ProductionOrder.work_id,ProductionOrder.schedule_id,
        func.sum(func.greatest(0,retained-func.coalesce(rejected.c.qty,0))),
        func.sum(case((ProductionOrder.status=='PENDING',remaining),else_=0)),
        func.sum(case((ProductionOrder.status=='RUNNING',remaining),else_=0)))
        .outerjoin(rejected,rejected.c.oid==ProductionOrder.id)
        .where(ProductionOrder.work_id.in_(work_ids))
        .group_by(ProductionOrder.work_id,ProductionOrder.schedule_id))
    for wid,sid,booked,pending,running in orders:
        for target in (work[wid],schedules[sid]):
            target['booked']+=int(booked)
            target['pending_production']+=int(pending)
            target['under_production']+=int(running)
    receipts={};unknown=set()
    for wid,bid,qty in db.session.execute(select(Work.id,Batch.id,func.sum(Ack.received))
        .join(Ack,Ack.purchase_order_line_id==Work.po_line_id)
        .outerjoin(Batch,db.and_(Batch.item_id==Work.item_id,Batch.batch_number==Ack.batch_number,
                           Batch.mfg_date==Ack.mfg_date,Batch.exp_date==Ack.exp_date))
        .where(Work.id.in_(work_ids)).group_by(Work.id,Batch.id)):
        if bid is None and qty:unknown.add(wid)
        elif bid is not None:receipts[wid,bid]=int(qty)
    unknown_schedule=set(unknown)
    from ...core.timezone import business_today
    today=business_today()
    for row in work.values():row.update(hold=0,rejected=0,available_delivery=0,production_observed=False)
    rows=db.session.execute(select(BatchAllocation,Batch.batch_number,Batch.mfg_date,Batch.exp_date,Batch.held,Batch.production_order_id)
        .join(Batch,Batch.id==BatchAllocation.batch_id).where(BatchAllocation.work_id.in_(work_ids),Batch.status=='COMPLETED',~Batch.is_run)
        .order_by(Batch.exp_date,Batch.id,BatchAllocation.id))
    for a,number,mfg,exp,held,order_id in rows:
        work[a.work_id]['production_observed']=True
        if order_id is None:
            retained=int(a.produced_qty-a.rejected_qty)
            work[a.work_id]['booked']+=retained
            if a.schedule_id:schedules[a.schedule_id]['booked']+=retained
        qty=dict(produced=a.produced_qty,quarantine=a.produced_qty-a.released_qty-a.rejected_qty,
            released=a.released_qty,ready=a.ready_qty,dispatched=a.dispatched_qty,received=receipts.get((a.work_id,a.batch_id),0))
        for key,value in qty.items():work[a.work_id][key]+=int(value)
        work[a.work_id]['rejected']+=int(a.rejected_qty)
        if held:work[a.work_id]['hold']+=int(a.produced_qty-a.rejected_qty-a.dispatched_qty)
        elif exp and exp>today:work[a.work_id]['available_delivery']+=int(a.released_qty-a.ready_qty-a.dispatched_qty)
        if not a.schedule_id and qty['received']:
            unknown_schedule.add(a.work_id)
        if a.schedule_id:
            for key,value in qty.items():schedules[a.schedule_id][key]+=int(value)
        batches[a.work_id].append(dict(id=str(a.batch_id),schedule=str(a.schedule_id) if a.schedule_id else '',
            number=number,mfg=str(mfg) if mfg else '',exp=str(exp) if exp else '',held=held,
            **{k:str(v) for k,v in qty.items()},remaining=str(a.released_qty-a.ready_qty-a.dispatched_qty),
            received_known=a.work_id not in unknown))
    return work,schedules,batches,unknown_schedule
