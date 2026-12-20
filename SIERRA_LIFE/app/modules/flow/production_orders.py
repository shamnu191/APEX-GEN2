"""Explicit schedule bookings, physical issues and auditable partial completions."""
from collections import defaultdict
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
from uuid import uuid4
from flask import abort, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select, func, exists, or_, case
from sqlalchemy.orm import joinedload, selectinload
from ...extensions import db
from ...core.timezone import utcnow
from ..items.models import Item
from ..procurement.confirmation_rules import idempotency_key
from ...independent.models import LifeCustomerOrder, LifeCustomer
from . import bp
from .common import audit, can, page, require, serialize, tr, work_for, work_scope
from .models import Work, Schedule, Child, TeamAccess
from .master_models import BomEntry, ProductionLine
from .material_models import MaterialUsage, RawLot, Reservation, Requirement
from .production_models import Batch, BatchAllocation
from .planning_models import Slot, SlotPart, Shift, LineBlock
from .production_order_models import ProductionOrder as Order, ProductionBooking as Booking, ProductionCompletion as Completion, ProductionConsumption as Consumption
from . import production as ops, materials
from .direct_models import DirectOrder, DirectOutput, DirectBooking, DirectUsage, DirectCompletion, DirectConsumption
from .material_inventory import free_quantity, with_balances


def pending_positions():
    """One row per sales or direct lot reservation, before physical issue."""
    def positions(order, booking, source):
        from sqlalchemy import literal
        return select(booking.lot_id, booking.material_id, booking.qty, booking.order_id,
                      literal(source).label('source')).join(order, order.id==booking.order_id).where(order.status=='PENDING')
    return positions(Order, Booking, '').union_all(positions(DirectOrder, DirectBooking, 'D')).subquery()


def hard_booked(lot_ids):
    if not lot_ids:return {}
    pending = pending_positions().c
    return dict(db.session.execute(select(pending.lot_id,func.sum(pending.qty)).where(
        pending.lot_id.in_(lot_ids)).group_by(pending.lot_id)).all())


def pending_materials(work_ids):
    if not work_ids:return {}
    return {(w,m):q for w,m,q in db.session.execute(select(Order.work_id,Booking.material_id,func.sum(Booking.qty))
        .join(Booking).where(Order.work_id.in_(work_ids),Order.status=='PENDING').group_by(Order.work_id,Booking.material_id))}


def _commitments(column, ids):
    if not ids:return {}
    rejected=(select(Batch.production_order_id.label('oid'),func.sum(BatchAllocation.rejected_qty).label('qty'))
        .join(BatchAllocation,BatchAllocation.batch_id==Batch.id).where(Batch.production_order_id.in_(select(Order.id).where(column.in_(ids))))
        .group_by(Batch.production_order_id).subquery())
    # Cancelling the unfinished balance does not erase already-produced goods.
    # Retain those units as a schedule commitment, less subsequent QA rejection.
    committed=case((Order.status=='CANCELLED',Order.produced_qty),else_=Order.qty-Order.loss_qty)
    return dict(db.session.execute(select(column,func.sum(func.greatest(0,committed-func.coalesce(rejected.c.qty,0))))
        .outerjoin(rejected,rejected.c.oid==Order.id).where(column.in_(ids)).group_by(column)).all())


def committed_schedule_qty(schedule_ids):
    return _commitments(Order.schedule_id,schedule_ids)


def assigned_schedule_qty(schedule_ids):
    """Exact opening/legacy output that is outside ProductionOrder totals."""
    if not schedule_ids:return {}
    return dict(db.session.execute(select(BatchAllocation.schedule_id,
        func.sum(BatchAllocation.produced_qty-BatchAllocation.rejected_qty))
        .join(Batch,Batch.id==BatchAllocation.batch_id).where(BatchAllocation.schedule_id.in_(schedule_ids),
            Batch.production_order_id.is_(None),Batch.status=='COMPLETED')
        .group_by(BatchAllocation.schedule_id)).all())


def committed_work_qty(work_ids):
    return _commitments(Order.work_id,work_ids)


def active_work_qty(work_ids):
    if not work_ids:return {}
    return dict(db.session.execute(select(Order.work_id,func.sum(Order.qty-Order.produced_qty-Order.loss_qty)).where(
        Order.work_id.in_(work_ids),Order.status.in_(['PENDING','RUNNING'])).group_by(Order.work_id)).all())


def validate_schedule_revision(work_id, rows):
    by_date=defaultdict(int)
    for row in rows:
        day=row.get('date',row.get('due_date')) if isinstance(row,dict) else row[1] if isinstance(row,(list,tuple)) else row.due_date
        qty=row.get('qty') if isinstance(row,dict) else row[0] if isinstance(row,(list,tuple)) else row.qty
        by_date[str(day)]+=int(qty)
    schedules=list(db.session.scalars(select(Schedule).where(Schedule.work_id==work_id)))
    committed=committed_schedule_qty([s.id for s in schedules]);assigned=assigned_schedule_qty([s.id for s in schedules]);totals=defaultdict(int)
    for schedule in schedules:totals[str(schedule.due_date)]+=int(committed.get(schedule.id,0))+int(assigned.get(schedule.id,0))
    if any(by_date[day]<qty for day,qty in totals.items()):
        raise ValueError(tr('Cancel unstarted production bookings before reducing their approved date or quantity.',
                            'ألغ حجوزات الإنتاج غير المبدوءة قبل تقليل التاريخ أو الكمية المعتمدة.'))


@bp.app_template_global()
def can_book_production(line_id):
    """Only the booking itself is delegated to editors assigned to this line."""
    return bool(line_id and can(('production', 'planner', 'orders', 'confirmed'), True, line_id))


def _schedule(sid,edit=False):
    query=select(Schedule).join(Work,Work.id==Schedule.work_id).where(
        Schedule.id==ops._whole(sid,minimum=1),work_scope())
    s=db.session.scalar(query.with_for_update(of=Schedule) if edit else query)
    if not s:abort(404)
    w=work_for(s.work_id,edit)
    if not can_book_production(w.line_id):
        abort(403)
    if edit:
        membership = select(TeamAccess.id).join(ProductionLine, ProductionLine.id == TeamAccess.line_id).where(
            TeamAccess.line_id == w.line_id, TeamAccess.user_id == current_user.id, TeamAccess.active, ProductionLine.active)
        if not db.session.scalar(membership.with_for_update(read=True)):
            abort(403)
    if s.status!='APPROVED' or w.status!='CONFIRMED' or not w.bom_id or w.error or not w.line or not w.line.active:
        raise ValueError(tr('Review the approved schedule, line and BOM.', 'راجع الموعد والخط والمكونات المعتمدة.'))
    if not w.item.is_active or not w.bom.approved_at or w.bom.status not in ('APPROVED','RETIRED'):
        raise ValueError(tr('The approved product setup is unavailable.', 'إعداد المنتج المعتمد غير متاح.'))
    return s,w


def available_schedules(schedules):
    """Batched equivalent of the locked single-schedule review used by book()."""
    if not schedules:
        return {}
    work_ids={s.work_id for s in schedules}
    ids=[s.id for s in schedules]
    legacy=set(db.session.scalars(select(BatchAllocation.work_id).distinct().where(
        BatchAllocation.work_id.in_(work_ids),BatchAllocation.schedule_id.is_(None))))
    planned=set(db.session.scalars(select(SlotPart.work_id).distinct().join(Slot).where(
        SlotPart.work_id.in_(work_ids),Slot.status.in_(['CONFIRMED','RUNNING']),
        ~exists(select(Order.id).where(Order.slot_id==Slot.id)))))
    committed=committed_schedule_qty(ids)
    assigned=assigned_schedule_qty(ids)
    return {s.id:max(0,s.qty-int(committed.get(s.id,0))-int(assigned.get(s.id,0)))
            for s in schedules if s.work_id not in legacy and s.work_id not in planned}


def _remaining(s,w):
    # Legacy runs have no reviewed schedule identity. They must not be duplicated.
    legacy=db.session.scalar(select(BatchAllocation.id).where(BatchAllocation.work_id==w.id,
        BatchAllocation.schedule_id.is_(None)).limit(1))
    planned=db.session.scalar(select(SlotPart.id).join(Slot).where(SlotPart.work_id==w.id,
        Slot.status.in_(['CONFIRMED','RUNNING']),~exists(select(Order.id).where(Order.slot_id==Slot.id))).limit(1))
    if legacy or planned:
        raise ValueError(tr('This order has earlier production commitments. Review them before adding schedule bookings.',
                            'لهذا الطلب التزامات إنتاج سابقة. راجعها قبل إضافة حجوزات المواعيد.'))
    return max(0,s.qty-int(committed_schedule_qty([s.id]).get(s.id,0))-int(assigned_schedule_qty([s.id]).get(s.id,0)))


def _needs(w,qty):
    entries=list(db.session.scalars(select(BomEntry).where(BomEntry.bom_id==w.bom_id)
        .options(joinedload(BomEntry.material).joinedload(Item.uom)).order_by(BomEntry.material_id)))
    if not entries:raise ValueError('BOM Configuration Required')
    out={}
    with localcontext() as ctx:
        ctx.prec=64
        for e in entries:
            n=D(qty)*w.pieces_per_unit*e.qty
            if n>=10**19 or n!=n.quantize(D('.000000001')):raise ValueError('Material requirement exceeds the supported stock precision.')
            if not e.material.is_active or e.material.uom_id!=e.uom_id:raise ValueError('Review the raw material stock unit.')
            out[e.material_id]=(e,n)
    return out


def _lots(w,needs,*,lock=True):
    stmt=materials._lot_rows(needs)
    if lock:stmt=stmt.with_for_update(of=(RawLot,materials.Position))
    rows=list(db.session.execute(stmt))
    held=hard_booked([r[0].id for r in rows])
    # Honor any earlier hard reservations while users reconcile historical plans.
    legacy=dict(db.session.execute(select(Reservation.lot_id,func.sum(Reservation.qty)).where(
        Reservation.lot_id.in_([r[0].id for r in rows]),~Reservation.provisional).group_by(Reservation.lot_id)).all())
    result=[]
    for lot,pos,rec,loc,wh in rows:
        if not materials._eligible(lot,pos,rec,loc,wh):continue
        free=max(D(0),free_quantity(pos)-held.get(lot.id,0)-legacy.get(lot.id,0))
        if free:result.append((lot,pos,rec,loc,wh,free))
    return result


def preview(sid,qty):
    s,w=_schedule(sid)
    remaining=_remaining(s,w)
    qty=ops._whole(qty,remaining,minimum=1)
    needs=_needs(w,qty);lots=_lots(w,needs,lock=False)
    totals=defaultdict(D)
    for lot,pos,rec,loc,wh,free in lots:totals[rec.item_id]+=free
    return s,w,remaining,needs,lots,{k:max(D(0),v[1]-totals[k]) for k,v in needs.items()}


def _digest(data):return sha256(json.dumps(data,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()


def book(data):
    serialize();materials._lock()
    sid=ops._whole(data.get('schedule_id'),minimum=1)
    s,w=_schedule(sid,True)
    mode=data.get('method','FEFO')
    if mode not in ('FEFO','MANUAL'):raise ValueError('Choose FEFO or Manual Batch Selection.')
    qty=ops._whole(data.get('qty'),minimum=1)
    key=idempotency_key(data.get('request_key'))
    raw=data.get('lots') or {}
    if not isinstance(raw,dict) or len(raw)>500:raise ValueError('Check selected material lots.')
    picks={ops._whole(k,minimum=1):materials.measure(v,True) for k,v in raw.items()}
    digest=_digest([sid,qty,mode,sorted(picks.items())])
    prior=db.session.scalar(select(Order).where(Order.request_key==key))
    if prior:
        if (prior.work_id!=w.id or prior.digest!=digest or prior.created_by!=current_user.id
                or (data.get('bom_id') and ops._whole(data.get('bom_id'),minimum=1)!=prior.bom_id)):
            raise ValueError('Booking key belongs to another submission.')
        return prior
    # Resolve a changed active recipe and every competing material commitment
    # before trusting any quantity displayed by a prior preview.
    materials.reconcile([w.id])
    if not data.get('bom_id') or ops._whole(data.get('bom_id'),minimum=1)!=w.bom_id:
        raise ValueError('The applicable BOM changed. Recalculate Add to Production and review its material quantities before confirming.')
    remaining=_remaining(s,w)
    if qty>remaining:raise ValueError('Quantity exceeds the remaining approved schedule.')
    needs=_needs(w,qty);lots=_lots(w,needs)
    remaining_by_material={mid:n for mid,(e,n) in needs.items()};selected=[]
    seen=set()
    for lot,pos,rec,loc,wh,available in lots:
        n=min(available,remaining_by_material[rec.item_id]) if mode=='FEFO' else picks.get(lot.id,D(0))
        seen.add(lot.id)
        if n<0 or n>available or n>remaining_by_material[rec.item_id]:raise ValueError('A selected lot exceeds available stock or the required quantity.')
        if n:selected.append((lot,rec,n));remaining_by_material[rec.item_id]-=n
    if mode=='MANUAL' and any(n for k,n in picks.items() if k not in seen):raise ValueError('A selected material lot is unavailable.')
    if any(remaining_by_material.values()):raise ValueError('Insufficient eligible material. Choose a smaller production quantity.')
    o=Order(work_id=w.id,schedule_id=s.id,bom_id=w.bom_id,line_id=w.line_id,qty=qty,request_key=key,digest=digest,created_by=current_user.id)
    o.bookings=[Booking(material_id=r.item_id,lot_id=lot.id,qty=n) for lot,r,n in selected]
    db.session.add(o);db.session.flush()
    audit('Production materials booked',o,after={'schedule':str(s.id),'qty':str(qty),'method':mode,'lots':[{ 'lot':str(l.id),'qty':str(n)} for l,r,n in selected]},work_id=w.id,line_id=w.line_id)
    materials.reconcile([w.id])
    from .sales import sync_sales_quantities
    sync_sales_quantities([w.id])
    return o


def _order(oid,edit=False):
    query=(select(Order).join(Work,Work.id==Order.work_id).where(Order.id==ops._whole(oid,minimum=1),work_scope())
        .options(joinedload(Order.work).joinedload(Work.item).joinedload(Item.uom),joinedload(Order.work).joinedload(Work.child),
                 joinedload(Order.schedule),joinedload(Order.line)))
    o=db.session.scalar(query.with_for_update(of=Order) if edit else query)
    if not o:abort(404)
    require('production',edit=edit,line_id=o.line_id)
    return o


def _reconcile(o):
    if isinstance(o, DirectOrder):
        materials.reconcile(material_ids={b.material_id for b in o.bookings})
    else:
        materials.reconcile([o.work_id])


def _key(o):
    return o.key if isinstance(o, DirectOrder) else str(o.id)


def _usage(o):
    return DirectUsage if isinstance(o, DirectOrder) else MaterialUsage


def _run_source(o):
    if not isinstance(o, DirectOrder):
        return work_for(o.work_id, True)
    from .direct import _line
    _line(o.line_id, True)
    return o


def _start(o,data):
    if o.status=='RUNNING' and not o.clock_stop and not o.parked_at:return
    if o.status!='PENDING':raise ValueError('Only Pending Production can start.')
    materials._lock()
    direct = isinstance(o, DirectOrder)
    w = _run_source(o)
    if (not direct and (w.status!='CONFIRMED' or w.error)) or not w.item.is_active or not w.line.active:raise ValueError('Review the approved order before starting.')
    now=utcnow()
    if db.session.scalar(select(Batch.id).where(Batch.line_id==o.line_id,Batch.status.in_(['RUNNING','PAUSED'])).limit(1)):
        raise ValueError('Another production order is running on this line.')
    slotid=data.get('slot_id') or o.slot_id
    if slotid and direct:
        raise ValueError('Direct production cannot use a sales schedule.')
    if slotid:
        from .planning import start_slot, slot_parts
        if o.slot_id is not None and ops._whole(slotid,minimum=1)!=o.slot_id:
            raise ValueError('This production order already has a timing slot. Review its saved slot before starting.')
        selected=db.session.get(Slot,ops._whole(slotid,minimum=1))
        if not selected or slot_parts(selected)!={w.id:o.qty}:
            raise ValueError(tr("Select a slot dedicated to this production order quantity.", "اختر موعداً مخصصاً لكمية أمر الإنتاج هذا."))
        slot=start_slot(selected.id,w.id,o.qty,production_order=o)
        o.slot_id=slot.id
    else:
        if db.session.scalar(select(LineBlock.id).where(LineBlock.line_id==o.line_id,LineBlock.active,LineBlock.start_at<=now,LineBlock.end_at>now).limit(1)):
            raise ValueError('The production line is unavailable now.')
        if db.session.scalar(select(Slot.id).where(Slot.line_id==o.line_id,Slot.status.in_(['CONFIRMED','RUNNING']),Slot.start_at<=now,Slot.end_at>now).limit(1)):
            raise ValueError('A configured production slot occupies this line. Select that slot or revise the plan.')
        shifts=list(db.session.scalars(select(Shift).where(Shift.line_id==o.line_id,Shift.active)))
        if shifts:
            from .planning import _shifts
            from datetime import timedelta
            if not any(a<=now<b for a,b,_ in _shifts(shifts,now,now+timedelta(minutes=1))):raise ValueError('Outside configured production shifts.')
    b=Batch(line_id=o.line_id,item_id=w.item_id,planned_qty=o.qty,batch_number='RUN-'+_key(o),status='RUNNING',
        production_order_id=None if direct else o.id,is_run=True,operator_id=current_user.id,started_at=now,remarks=ops._text(data.get('remarks'),required=False))
    db.session.add(b);db.session.flush()
    booking = DirectBooking if direct else Booking
    stmt=(select(booking,RawLot,materials.Position,materials.Receipt,materials.Location,materials.Warehouse)
        .join(RawLot,RawLot.id==booking.lot_id).join(materials.Position,materials.Position.id==RawLot.allocation_id)
        .join(materials.Receipt,materials.Receipt.id==materials.Position.receipt_id).join(materials.Location,materials.Location.id==materials.Position.location_id)
        .join(materials.Warehouse,materials.Warehouse.id==materials.Location.warehouse_id).where(booking.order_id==o.id)
        .order_by(booking.id).with_for_update(of=(booking,RawLot,materials.Position)))
    rows=list(db.session.execute(with_balances(stmt,allocation_ids=select(RawLot.allocation_id)
        .join(booking,booking.lot_id==RawLot.id).where(booking.order_id==o.id))))
    if not rows:raise ValueError('This production order has no reviewed material bookings.')
    held=materials._balances([row[1].id for row in rows])
    for r,lot,pos,rec,loc,wh in rows:
        if not materials._eligible(lot,pos,rec,loc,wh) or free_quantity(pos)<held.get(lot.id,0) or rec.item_id!=r.material_id:
            raise ValueError('Booked material is held, expired or unavailable. Review the booking before starting.')
        materials.movement(pos,rec,-r.qty,'RAW_ISSUE','Production started','Production '+_key(o))
        db.session.add(_usage(o)(batch_id=b.id,work_id=o.work_id,material_id=r.material_id,lot_id=lot.id,expected=r.qty,issued=r.qty))
    o.status='RUNNING';o.started_at=now;o.started_by=current_user.id;o.run_batch_id=b.id;o.revision+=1
    audit('Production started',o,after={'run':str(b.id),'qty':str(o.qty)},work_id=o.work_id,line_id=o.line_id)
    _reconcile(o)


def _complete(o,data):
    serialize();materials._lock()
    direct = isinstance(o, DirectOrder)
    model = type(o)
    completion = DirectCompletion if direct else Completion
    consumption_model = DirectConsumption if direct else Consumption
    o=db.session.scalar(select(model).where(model.id==o.id).with_for_update(of=model).execution_options(populate_existing=True))
    source = _run_source(o)
    key=idempotency_key(data.get('request_key'))
    rows=data.get('batches');consumption=data.get('consumption')
    digest=_digest([o.id,rows,consumption,data.get('material_totals'),data.get('remarks')])
    prior=db.session.scalar(select(completion).where(completion.request_key==key))
    if prior:
        if prior.order_id!=o.id or prior.digest!=digest or prior.actor_id!=current_user.id:raise ValueError('Completion key belongs to another submission.')
        return prior
    if o.status!='RUNNING' or o.clock_stop or o.parked_at:raise ValueError('Start production before recording a completion.')
    if ops._whole(data.get('revision'),minimum=1)!=o.revision:raise ValueError('Production changed. Review the current quantities.')
    if not isinstance(rows,list) or not 1<=len(rows)<=50:raise ValueError('Enter one or more output batches.')
    values=[];numbers=set();qty=loss=0
    for row in rows:
        if not isinstance(row,dict):raise ValueError('Check the output batches.')
        n=ops._whole(row.get('qty'));waste=ops._whole(row.get('loss'))
        if n+waste<=0:raise ValueError('Enter produced or rejected quantity on each row.')
        number=ops._batch_number(source.item_id,row.get('batch'))
        if number in numbers:raise ValueError('Enter each batch number once.')
        numbers.add(number)
        values.append((row,number,n,waste));qty+=n;loss+=waste
    if qty+loss>o.remaining:raise ValueError('Output and waste exceed the production order balance.')
    reason=ops._text(data.get('remarks'),required=bool(loss))
    c=completion(order_id=o.id,request_key=key,digest=digest,actor_id=current_user.id,qty=qty,loss_qty=loss,remarks=reason)
    db.session.add(c);db.session.flush()
    final=qty+loss==o.remaining
    if 'material_totals' in data:
        from .completion_usage import record
        total_consumed=record(o,c,data.get('material_totals'),final=final,reason=reason)
    else:
        uses=materials._used(o.run_batch_id, usage_model=_usage(o))
        if not isinstance(consumption,list) or len(consumption)!=len(uses):raise ValueError('Record actual consumption, return and waste for every issued lot.')
        entered={ops._whole(r.get('id'),minimum=1):r for r in consumption}
        if len(entered)!=len(uses) or set(entered)!={u.id for u,*_ in uses}:raise ValueError('Each issued lot must be recorded once.')
        from .usage_units import options
        units,_=options([u for u,*_ in uses],save=True)
        total_consumed=D(0)
        for u,lot,pos,rec,loc,wh in uses:
            row=entered[u.id];amounts=tuple(materials.measure(row.get(k),True) for k in ('consumed','returned','loss'))
            selected=str(row.get('unit') or u.material.uom_id)
            option=next((x for x in units[u.material_id] if x['id']==selected),None)
            if not option:raise ValueError('Review the material unit and its conversion approval.')
            with localcontext() as ctx:
                ctx.prec=64
                converted=tuple(n*D(option['factor']) for n in amounts)
                if any(n>=10**19 or n!=n.quantize(D('.000000001')) for n in converted):raise ValueError('Material quantity exceeds stock precision.')
            if converted[2] and not reason:raise ValueError('Enter a variance reason for material waste.')
            total_consumed+=converted[0]
            left=u.issued-u.consumed-u.returned-u.loss
            if sum(converted)>left or (final and sum(converted)!=left):raise ValueError('Reconcile each issued lot. Final completion must account for all material.')
            if converted[1]:
                if not materials._eligible(lot,pos,rec,loc,wh):raise ValueError('Returned stock requires an eligible original lot or a reviewed stock correction.')
                materials.movement(pos,rec,converted[1],'RAW_RETURN',reason or 'Unused production material returned','Production '+_key(o))
            before=materials._snapshot(u,'issued consumed returned loss settled')
            u.consumed+=converted[0];u.returned+=converted[1];u.loss+=converted[2]
            u.settled=u.consumed+u.returned+u.loss==u.issued
            db.session.add(consumption_model(completion_id=c.id,usage_id=u.id,unit_id=int(option['source']),
                conversion_id=int(option['conversion']) if option['conversion'] else None,
                entered_consumed=amounts[0],entered_returned=amounts[1],entered_loss=amounts[2],consumed=converted[0],returned=converted[1],loss=converted[2]))
            audit('Production consumption recorded',u,before,materials._snapshot(u,'consumed returned loss settled'),reason,work_id=o.work_id,line_id=o.line_id)
    if qty and not total_consumed:raise ValueError('Record actual consumption for the produced output.')
    for row,number,n,waste in values:
        b=Batch(production_order_id=None if direct else o.id,completion_id=None if direct else c.id,line_id=o.line_id,item_id=source.item_id,batch_number=number,
            planned_qty=n+waste,produced_qty=n,loss_qty=waste,status='COMPLETED',operator_id=current_user.id,
            started_at=o.started_at,completed_at=utcnow(),quarantine_at=utcnow() if n else None,remarks=reason)
        if direct:
            b.direct_output = DirectOutput(order_id=o.id, completion_id=c.id)
        else:
            b.allocations=[BatchAllocation(work_id=o.work_id,schedule_id=o.schedule_id,bom_id=o.bom_id,planned_qty=n+waste,produced_qty=n)]
        db.session.add(b)
        if n and (row.get('location') not in ('FG-QUARANTINE',None,'Quarantine') or ops._date(row.get('exp_date')) <= ops.today()):
            raise ValueError('Choose protected Quarantine and an unexpired batch.')
        if n:ops._inventory(b,dict(mfg_date=row.get('mfg_date'),exp_date=row.get('exp_date')))
        db.session.flush()
        ops._record(b,'Batch entered quarantine' if n else 'Production loss',None,reason or 'Production completion')
    o.draft_text=None
    o.produced_qty+=qty;o.loss_qty+=loss;o.revision+=1
    if not direct:o.work.produced+=qty
    if final:
        o.status='COMPLETED';o.completed_at=utcnow()
        run=db.session.get(Batch,o.run_batch_id);run.status='COMPLETED';run.completed_at=o.completed_at
        if o.slot_id:
            from .planning import finish_slot
            finish_slot(o.slot_id)
    audit('Production completion recorded',o,after={'completion':str(c.id),'produced':str(qty),'waste':str(loss),'remaining':str(o.remaining)},reason=reason,work_id=o.work_id,line_id=o.line_id)
    _reconcile(o)
    return c


def _correct(o,data):
    if o.status!='RUNNING':raise ValueError(tr('Only active production material totals may be corrected here.', 'يمكن تصحيح إجماليات مواد الإنتاج النشط فقط هنا.'))
    if ops._whole(data.get('revision'),minimum=1)!=o.revision:raise ValueError(tr('Production changed. Review the current quantities.', 'تغير الإنتاج. راجع الكميات الحالية.'))
    reason=ops._text(data.get('remarks'))
    uid=ops._whole(data.get('usage_id'),minimum=1)
    selected=next((row for row in materials._used(o.run_batch_id, usage_model=_usage(o)) if row[0].id==uid),None)
    if not selected:raise ValueError(tr('Select an issued material lot.', 'اختر دفعة مادة مصروفة.'))
    u,lot,pos,rec,loc,wh=selected
    consumed,returned,loss=(materials.measure(data.get(k),True) for k in ('consumed','returned','loss'))
    if consumed+returned+loss>u.issued:raise ValueError(tr('Actual totals exceed issued material.', 'الإجمالي الفعلي يتجاوز المادة المصروفة.'))
    delta=returned-u.returned
    if delta:
        held=materials._balances([lot.id]).get(lot.id,D(0))
        if not materials._eligible(lot,pos,rec,loc,wh) or (delta<0 and free_quantity(pos)+delta<held):
            raise ValueError(tr('This correction requires eligible unreserved stock in the original lot.', 'يتطلب التصحيح مخزوناً صالحاً غير محجوز في الدفعة الأصلية.'))
        materials.movement(pos,rec,delta,'RAW_RETURN' if delta>0 else 'RAW_ISSUE',reason,'Production correction '+_key(o))
    before=materials._snapshot(u,'issued consumed returned loss settled')
    u.consumed,u.returned,u.loss=consumed,returned,loss
    u.settled=consumed+returned+loss==u.issued
    o.revision+=1
    audit('Active production material correction',u,before,materials._snapshot(u,'issued consumed returned loss settled'),reason,work_id=o.work_id,line_id=o.line_id)
    _reconcile(o)


def _cancel(o,data):
    """Return only the unfinished commitment; preserve every physical movement."""
    if o.status=='CANCELLED':
        return
    if o.status not in ('PENDING','RUNNING'):
        raise ValueError('Completed production cannot be cancelled. Review the recorded batches in Quarantine & Quality.')
    if ops._whole(data.get('revision'),minimum=1)!=o.revision:
        raise ValueError('Production changed. Review the current quantities before cancelling.')
    reason=ops._text(data.get('remarks'))
    materials._lock()
    before=dict(status=o.status,qty=str(o.qty),produced=str(o.produced_qty),loss=str(o.loss_qty),remaining=str(o.remaining))
    now=utcnow()
    if o.status=='RUNNING':
        uses=materials._used(o.run_batch_id, usage_model=_usage(o))
        consumption=data.get('consumption')
        if not isinstance(consumption,list) or len(consumption)!=len(uses) or not all(isinstance(r,dict) for r in consumption):
            raise ValueError('Reconcile the remaining consumed, returned and waste quantities for every issued material before cancelling.')
        entered={ops._whole(r.get('id'),minimum=1):r for r in consumption}
        if len(entered)!=len(consumption) or set(entered)!={u.id for u,*_ in uses}:
            raise ValueError('Each issued material must be reconciled exactly once.')
        from .usage_units import options
        units,_=options([u for u,*_ in uses],save=True)
        changes=[]
        with localcontext() as ctx:
            ctx.prec=64
            for u,lot,pos,rec,loc,wh in uses:
                row=entered[u.id]
                amounts=tuple(materials.measure(row.get(k),True) for k in ('consumed','returned','loss'))
                selected=str(row.get('unit') or u.material.uom_id)
                option=next((x for x in units.get(u.material_id,[]) if x['id']==selected),None)
                if not option:
                    raise ValueError('Review the material unit and its approved conversion.')
                converted=tuple(n*D(option['factor']) for n in amounts)
                if any(n>=10**19 or n!=n.quantize(D('.000000001')) for n in converted):
                    raise ValueError('Material quantity exceeds stock precision.')
                remaining=u.issued-u.consumed-u.returned-u.loss
                if remaining<0 or sum(converted)!=remaining:
                    raise ValueError('Consumed, returned and waste quantities must account for the exact remaining material on each row.')
                if converted[1] and not materials._eligible(lot,pos,rec,loc,wh):
                    raise ValueError('Returned material requires an eligible original lot. Resolve its stock status before cancelling.')
                changes.append((u,pos,rec,amounts,converted,option))
            for u,pos,rec,amounts,converted,option in changes:
                old=materials._snapshot(u,'issued consumed returned loss settled')
                if converted[1]:
                    materials.movement(pos,rec,converted[1],'RAW_RETURN',reason,'Production cancellation '+_key(o))
                u.consumed+=converted[0];u.returned+=converted[1];u.loss+=converted[2];u.settled=True
                after=materials._snapshot(u,'issued consumed returned loss settled')
                after['input']={**{k:str(n) for k,n in zip(('consumed','returned','loss'),amounts)},
                    'unit':str(option['source']),'conversion':str(option['conversion']) if option['conversion'] else None,
                    'production_order_id':str(o.id)}
                audit('Production cancellation material reconciled',u,old,after,reason,work_id=o.work_id,line_id=o.line_id)
        run=db.session.scalar(select(Batch).where(Batch.id==o.run_batch_id).with_for_update())
        if not run or run.production_order_id!=(None if isinstance(o, DirectOrder) else o.id) or not run.is_run or run.status not in ('RUNNING','PAUSED'):
            raise ValueError('Review the active production run before cancelling.')
        run.status='COMPLETED';run.completed_at=now
        ops._record(run,'Production cancelled',None,reason,extra={'remaining_cancelled':str(o.remaining)})
    if o.slot_id:
        slot=db.session.scalar(select(Slot).where(Slot.id==o.slot_id).with_for_update())
        if (not slot or slot.line_id!=o.line_id or
                slot.status not in (('PROPOSED','CONFIRMED') if o.status=='PENDING' else ('RUNNING',))):
            raise ValueError('Review the linked production slot before cancelling.')
        previous=dict(status=slot.status,version=slot.version)
        slot.status='CANCELLED';slot.finished_at=now;slot.version+=1
        audit('Production slot cancelled',slot,previous,{'status':slot.status,'version':slot.version},reason,
              work_id=o.work_id,line_id=o.line_id)
    o.status='CANCELLED';o.completed_at=now;o.remarks=reason;o.revision+=1
    audit('Direct Production cancelled' if isinstance(o, DirectOrder) else 'Production cancelled and balance returned to Sales PO',o,before,
        {'status':o.status,'remaining_cancelled':str(o.remaining),'produced_retained':str(o.produced_qty)},
        reason,work_id=o.work_id,line_id=o.line_id)
    _reconcile(o)


@bp.route('/production/book/<int:schedule_id>',methods=['GET','POST'])
def production_booking(schedule_id):
    if request.method=='POST':
        data=request.get_json() if request.is_json else dict(request.form)
        if not isinstance(data,dict):abort(400)
        data['schedule_id']=schedule_id
        if not request.is_json:
            data['method']=request.form.get('booking_method','FEFO')
            data['lots']={k[4:]:v for k,v in request.form.items() if k.startswith('lot_') and v.strip()}
        o=book(data);db.session.commit()
        production_access = can('production', line_id=o.line_id)
        target = (url_for('flow.production_order', order_id=o.id) if production_access
                  else url_for('operations.order_tracking', work_id=o.work_id))
        return jsonify(ok=True, url=target, id=str(o.id), production_access=production_access)
    s,w=_schedule(schedule_id)
    from .material_refresh import ensure_current
    ensure_current(work_ids=[w.id],commit=True)
    remaining=_remaining(s,w)
    count=request.args.get('qty',min(w.can_produce,remaining) or remaining,type=int)
    if remaining<=0:raise ValueError('The approved schedule is fully committed.')
    s,w,remaining,needs,lots,shortage=preview(schedule_id,count)
    from .floor_routes import _qty
    projected=defaultdict(list);available=defaultdict(D)
    automatic={};left={mid:n for mid,(entry,n) in needs.items()}
    for index,(lot,pos,rec,loc,wh,free) in enumerate(lots):
        available[rec.item_id]+=free
        if index<500:projected[rec.item_id].append((lot,pos,rec,loc,wh,free))
        automatic[lot.id]=min(free,left[rec.item_id]);left[rec.item_id]-=automatic[lot.id]
    return render_template('flow/production_booking.html',title=tr('Add to Production','إضافة للإنتاج'),schedule=s,w=w,remaining=remaining,
        amount=count,needs=needs,automatic=automatic,projected=projected,available=available,fmt=_qty,can_book=not any(shortage.values()) and can_book_production(w.line_id),lots=lots[:500],truncated=len(lots)>500,shortage=shortage,key=uuid4().hex)


def order_queue(selected=None):
    from .production_workspace import workspace
    return workspace('production', selected.id if selected is not None else None)


def _legacy_order_queue(selected=None):
    require('production')
    state=request.args.get('state','')
    if state not in ('PENDING','RUNNING','COMPLETED','CANCELLED'):state=''
    q=(select(Order).join(Work,Work.id==Order.work_id).join(Item,Item.id==Work.item_id)
       .join(Child,Child.id==Work.child_id).join(ProductionLine,ProductionLine.id==Order.line_id).where(work_scope()))
    if state:q=q.where(Order.status==state)
    term=request.args.get('q','').strip()[:120]
    if term:
        filters=[col.icontains(term,autoescape=True) for col in
                 (Item.item_name,Item.item_code,Work.item_line_reference,ProductionLine.name)]
        key=term.upper().removeprefix('PRD-')
        if key.isdecimal() and len(key)<=19 and int(key)<2**63:filters.append(Order.id==int(key))
        q=q.where(or_(*filters))
    sort='oldest' if request.args.get('sort')=='oldest' else 'newest'
    rows=page(q.options(joinedload(Order.work).joinedload(Work.item).joinedload(Item.uom),
        joinedload(Order.work).joinedload(Work.child),joinedload(Order.line),joinedload(Order.schedule))
        .order_by(Order.id.asc() if sort=='oldest' else Order.id.desc()))
    if selected is None and rows.items:
        selected=rows.items[0]
        require('production', line_id=selected.line_id)
    options=dict(state=state,q=term,sort=sort,size=rows.per_page,page=rows.page)
    def browse(oid=None,**params):
        args=dict(options,**params)
        if oid:return url_for('flow.production_order',order_id=oid,**args)
        return url_for('flow.production',**args)
    detail=_production_details(selected) if selected else {}
    return render_template('flow/production_orders.html',title=tr('Production','الإنتاج'),rows=rows,
        state=state,sort=sort,browse=browse,o=selected,**detail)


@bp.route('/production/orders/<int:order_id>',methods=['GET','POST'])
def production_order(order_id):
    o=_order(order_id,request.method=='POST')
    return _order_response(o)


@bp.post('/production/direct/<int:order_id>')
def direct_action(order_id):
    from .direct import load_order
    o=load_order(order_id, True)
    if not request.is_json or not isinstance(request.json, dict) or request.json.get('action') not in ('extra_issue','correct'):
        abort(400)
    return _order_response(o)


def _order_response(o):
    direct = isinstance(o, DirectOrder)
    if request.method=='POST':
        data=request.get_json() if request.is_json else request.form
        if not hasattr(data,'get'):abort(400)
        action=data.get('action')
        if o.clock_stop or o.parked_at:
            raise ValueError('Resume the order from the production floor first.')
        if action=='start':_start(o,data)
        elif action=='cancel':_cancel(o,data)
        elif action=='complete':_complete(o,data)
        elif action=='correct':_correct(o,data)
        elif action=='extra_issue':
            if o.status!='RUNNING' or ops._whole(data.get('revision'),minimum=1)!=o.revision:raise ValueError('Review the active production order before issuing additional material.')
            uid=ops._whole(data.get('usage_id'),minimum=1)
            usage_model=_usage(o)
            usage=db.session.scalar(select(usage_model).where(usage_model.id==uid,usage_model.batch_id==o.run_batch_id))
            if not usage:raise ValueError('Choose an issued material lot.')
            usage.settled=False
            materials.extra_issue(o.run_batch_id,uid,data.get('qty'),ops._text(data.get('remarks')),usage_model=usage_model)
            o.revision+=1
            _reconcile(o)
        else:raise ValueError('Choose a production action.')
        if direct:
            db.session.commit()
            return jsonify(ok=True,url=url_for('flow.production',order_id=o.key),id=o.key)
        from .sales import sync_sales_quantities
        sync_sales_quantities([o.work_id])
        db.session.commit()
        target=url_for('operations.order_tracking',work_id=o.work_id) if action=='cancel' else url_for('flow.production_order',order_id=o.id)
        return jsonify(ok=True,url=target,id=str(o.id),cancelled=action=='cancel')
    return order_queue(o)


def _production_details(o):
    from .floor_routes import _qty
    uses=materials._used(o.run_batch_id,lock=False) if o.run_batch_id else []
    from .usage_units import options
    units,_=options([u for u,*_ in uses])
    history=db.paginate(select(Batch).where(Batch.production_order_id==o.id,~Batch.is_run).order_by(Batch.id.desc()),
                        page=max(1,request.args.get('batch_page',1,type=int)),per_page=max(1,min(100,request.args.get('batch_size',10,type=int))),error_out=False)
    batches=history.items
    bookings=list(db.session.scalars(select(Booking).where(Booking.order_id==o.id).options(joinedload(Booking.material).joinedload(Item.uom),
        joinedload(Booking.lot).joinedload(RawLot.allocation).joinedload(materials.Position.receipt))))
    customer=db.session.execute(select(LifeCustomer.name,LifeCustomerOrder.customer_order_reference)
        .join_from(LifeCustomerOrder,LifeCustomer,LifeCustomer.id==LifeCustomerOrder.customer_id)
        .where(LifeCustomerOrder.purchase_order_id==o.work.po_id)).first()
    return dict(customer=customer,fmt=_qty,uses=uses,units=units,batches=batches,history=history,bookings=bookings,key=uuid4().hex,today=ops.today())


@bp.get('/production/orders/<int:order_id>/materials/<int:material_id>/extra')
def production_extra_stock(order_id, material_id):
    return _extra_stock(_order(order_id), material_id)


@bp.get('/production/direct/<int:order_id>/materials/<int:material_id>/extra')
def direct_extra_stock(order_id,material_id):
    from .direct import load_order
    return _extra_stock(load_order(order_id),material_id)


def _extra_stock(o,material_id):
    require('production',edit=True,line_id=o.line_id)
    if o.status!='RUNNING':
        raise ValueError('Additional material selection is available only for running production.')
    usage=_usage(o)
    source=db.session.scalar(select(usage.id).where(usage.batch_id==o.run_batch_id,
        usage.material_id==material_id).limit(1))
    if not source:abort(404)
    term=request.args.get('q','').strip()[:120]
    q=materials._lot_rows([material_id])
    if term:
        q=q.where(or_(materials.Receipt.batch.icontains(term,autoescape=True),
            materials.Location.location_ref.icontains(term,autoescape=True)))
    size=max(1,min(request.args.get('size',10,type=int),100))
    number=max(1,request.args.get('page',1,type=int))
    total=int(db.session.scalar(select(func.count()).select_from(q.order_by(None).subquery())))
    rows=list(db.session.execute(q.offset((number-1)*size).limit(size)))
    held=materials._balances([r[0].id for r in rows])
    payload=[]
    for lot,pos,rec,loc,wh in rows:
        available=max(D(0),free_quantity(pos)-held.get(lot.id,D(0)))
        if not available or not materials._eligible(lot,pos,rec,loc,wh):continue
        payload.append(dict(id=str(lot.id),positionId=str(pos.id),receiptId=str(rec.id),
            locationId=str(loc.id),batch=rec.batch or '',mfg=str(rec.mfg_date or ''),exp=str(rec.exp_date or ''),
            location=loc.display_name,available=format(available,'f')))
    response=jsonify(ok=True,materialId=str(material_id),rows=payload,
        pagination=dict(page=number,size=size,total=total,pages=(total+size-1)//size),revision=str(o.revision))
    response.headers['Cache-Control']='private, no-store'
    return response
