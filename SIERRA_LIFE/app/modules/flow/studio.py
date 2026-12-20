"""Line controls retain one scheduling commitment and one material run per order."""
import json

from flask import abort, jsonify, render_template, request, url_for
from sqlalchemy import case, func, or_, select, cast, String, literal
from sqlalchemy.orm import joinedload

from ...core.timezone import utcnow
from ...extensions import db
from ...independent.models import LifeCustomerOrder as Customer
from ..items.models import Item
from . import bp, production as ops, production_orders as runs, production_workspace as view
from .common import audit, can, require, scope, work_scope, work_for
from .master_models import ProductionLine as Line
from .models import Work, Schedule
from .production_models import Batch, BatchAllocation, QualityCheck
from .production_order_models import ProductionOrder as Order
from .planning_models import LineBlock, Slot
from .direct_models import DirectOrder, DirectOutput
from .direct import load_order

def _source(order):
    return select(order.id.label('id'), order.line_id, order.status, order.parked_at,
        order.clock_stop, order.created_at,
        ((literal('D') if order == DirectOrder else literal('')) + cast(order.id,String)).label('key'))


def _queue_rows(term='', *, line_search=False):
    """Combine only authorized keys for counting, sorting and limiting before hydration."""
    sales = _source(Order).join(Work, Work.id == Order.work_id).where(work_scope())
    direct = _source(DirectOrder).where(scope(DirectOrder.line_id))
    if term:
        lines = select(Line.id).where(Line.name.icontains(term,autoescape=True))
        sales = _search(sales.join(Item, Work.item_id == Item.id), term, Order.line_id.in_(lines) if line_search else False)
        direct = direct.join(Item, DirectOrder.item_id == Item.id).where(or_(
            Item.item_name.icontains(term,autoescape=True), Item.item_code.icontains(term,autoescape=True),
            ('PRD-D' + cast(DirectOrder.id,String)).icontains(term,autoescape=True),
            literal('Direct Production').icontains(term,autoescape=True), DirectOrder.line_id.in_(lines) if line_search else False))
    return sales.union_all(direct).subquery('authorized_production').c


def _live(c):
    return (c.status == 'RUNNING') & c.parked_at.is_(None)


def _queue(c):
    return (c.status == 'PENDING') | c.parked_at.is_not(None)


def _sort(c):
    return func.coalesce(c.parked_at, c.created_at)


def _order_query():
    return select(Order).join(Work, Work.id == Order.work_id).join(Item, Work.item_id == Item.id).where(
        work_scope()).options(joinedload(Order.work).joinedload(Work.item).joinedload(Item.uom),
                              joinedload(Order.schedule), joinedload(Order.line))


def _get(key, edit=False):
    if str(key).startswith('D'):
        return load_order(str(key)[1:],edit)
    return runs._order(key,edit)


def _hydrate(keys):
    sales = [int(key) for key in keys if not key.startswith('D')]
    direct = [int(key[1:]) for key in keys if key.startswith('D')]
    found = {}
    if sales:
        found.update((str(o.id),o) for o in db.session.scalars(_order_query().where(Order.id.in_(sales))))
    if direct:
        found.update((o.key,o) for o in db.session.scalars(select(DirectOrder).where(
            DirectOrder.id.in_(direct),scope(DirectOrder.line_id)).options(
            joinedload(DirectOrder.bom),joinedload(DirectOrder.item).joinedload(Item.uom),joinedload(DirectOrder.line))))
    return [found[k] for k in keys if k in found]


def _customers(works):
    ids = {w.po_id for w in works if w is not None}
    return dict(db.session.execute(select(Customer.purchase_order_id, Customer.customer_order_reference)
                                   .where(Customer.purchase_order_id.in_(ids))).all()) if ids else {}


def _search(q, term, additional=False):
    if not term:
        return q
    oid = term.upper().removeprefix('PRD-')
    return q.where(or_(additional, Item.item_name.icontains(term,autoescape=True), Item.item_code.icontains(term,autoescape=True),
        Work.item_line_reference.icontains(term,autoescape=True), Work.po_id.in_(select(Customer.purchase_order_id).where(
            Customer.customer_order_reference.icontains(term,autoescape=True))),
        Order.id == int(oid) if oid.isdecimal() and len(oid)<20 and int(oid)<2**63 else False))


def _row(o, refs=None):
    full = refs is None
    data = view._order_data(o,full)
    if isinstance(o, DirectOrder):
        data['customerRef'] = 'Direct Production'
    elif not full:
        data['customerRef'] = refs.get(o.work.po_id) or o.work.item_line_reference
    elif not data['customerRef']:
        data['customerRef'] = o.work.item_line_reference
    state = 'QUEUED' if o.parked_at else 'PAUSED' if o.clock_stop else o.status
    if o.status == 'RUNNING' and not o.parked_at and not o.clock_stop and full:
        run = db.session.get(Batch,o.run_batch_id)
        if run and run.status == 'PAUSED':
            state = 'PAUSED'
    data.update(status=state, stopped=view._time(o.clock_stop), idleMs=str(o.idle_ms or 0),
        slot=str(o.slot_id or ''), editable=can('production',edit=True,line_id=o.line_id),
        draft=(json.loads(o.draft_text) if full and o.draft_text else bool(o.draft_text)))
    return data


def _paginate(q, size=10):
    return db.paginate(q,page=max(1,request.args.get('page',1,type=int)),per_page=size,error_out=False)


def _batch_list(quality, line_id, term, newest, selected=None):
    q=select(Batch).join(Item).where(ops.visible_batches('quality' if quality else 'production'),
        ~Batch.is_run,Batch.status=='COMPLETED',Batch.produced_qty>0)
    if line_id:
        q=q.where(Batch.line_id==line_id)
    if term:
        refs=select(BatchAllocation.batch_id).join(Work, Work.id==BatchAllocation.work_id).where(or_(
            Work.item_line_reference.icontains(term,autoescape=True),Work.po_id.in_(select(Customer.purchase_order_id)
            .where(Customer.customer_order_reference.icontains(term,autoescape=True)))))
        key=term.upper().removeprefix('PRD-')
        q=q.where(or_(Batch.batch_number.icontains(term,autoescape=True),Item.item_name.icontains(term,autoescape=True),
            Item.item_code.icontains(term,autoescape=True),Batch.id.in_(refs),
            Batch.direct_output.has(or_(('PRD-D' + cast(DirectOutput.order_id,String)).icontains(term,autoescape=True),
                literal('Direct Production').icontains(term,autoescape=True))),
            Batch.production_order_id==int(key) if key.isdecimal() and len(key)<20 and int(key)<2**63 else False))
    left=Batch.produced_qty-Batch.released_qty-Batch.rejected_qty
    count,total=db.session.execute(q.with_only_columns(func.count(Batch.id),func.coalesce(func.sum(left),0)).where(left>0)).one()
    held=Batch.held | Batch.checks.any((QualityCheck.status=='FAILED') | QualityCheck.inspection_hold.is_(True)) | (Batch.exp_date<=ops.today())
    eligible=view._quality_criteria(1)['REVIEW']
    ready=eligible & ~held & ~Batch.checks.any(QualityCheck.status!='PASSED') & ((Batch.expected_release_date==None)|(Batch.expected_release_date<=ops.today()))
    for name in ops.STANDARD:
        ready &= Batch.checks.any(func.lower(QualityCheck.name)==name.lower())
    state=request.args.get('filter','all')
    if quality:
        q=q.where({'pending':left>0,'ready':(left>0)&ready,'hold':(left>0)&held,'released':Batch.released_qty>0,
                   'rejected':Batch.rejected_qty>0}.get(state, True))
    p=_paginate(q.options(*view._batch_options()).order_by(Batch.id.desc() if newest else Batch.id.asc()),20 if quality else 10)
    rows=view._batch_page(p.items)
    refs=_customers(a.work for b in p.items for a in b.allocations)
    for r,b in zip(rows,p.items):
        r['customerRef']='Direct Production' if b.direct_output else ' · '.join(dict.fromkeys(refs.get(a.work.po_id) or a.work.item_line_reference for a in b.allocations))
        r['qa']['checks']=[dict(name=c.name,status=ops.inspection_state(c)) for c in b.checks]
    detail=None
    if quality:
        if selected:
            b=ops.read_batch(selected,ops.QA)
            if b.is_run or b.status!='COMPLETED' or b.produced_qty<=0: abort(404)
        else:
            b=next((b for b in p.items if b.quarantine_qty),p.items[0] if p.items else None)
        detail=view._batch_data(b,True) if b else None
    return dict(rows=rows,detail=detail,count=count,total=int(total),pager=view._pagination(p))


def page_data(mode, selected=None):
    term=request.args.get('q','').strip()[:120]
    newest=request.args.get('reverse')=='1'
    if mode=='quality':
        require(ops.QA)
        return dict(mode=mode,production=can('production'),quality=True,
            **_batch_list(True,request.args.get('line_id',type=int),term,not newest,selected or request.args.get('batch_id') or request.args.get('selected')))
    require('production')
    lines=list(db.session.scalars(select(Line).where(Line.active,scope(Line.id)).order_by(Line.name)))
    sel=selected or request.args.get('order_id') or request.args.get('selected')
    order=_get(sel) if sel else None
    lid=order.line_id if order else request.args.get('line_id',type=int) or (lines[0].id if lines else None)
    if lid and lid not in [l.id for l in lines]:abort(403)
    panel=request.args.get('panel','queue')
    if panel not in ('queue','history','materials','batches'):abort(400)
    c = _queue_rows()
    counts={k:(n,live,stop) for k,n,live,stop in db.session.execute(select(c.line_id,
        func.count().filter(_queue(c)),func.count().filter(_live(c)),func.count().filter(_live(c) & c.clock_stop.is_not(None)))
        .group_by(c.line_id))}
    q=select(c.key).where(c.line_id==lid)
    active=db.session.scalar(q.where(_live(c)))
    waiting=db.session.scalar(q.where(_queue(c)).order_by(_sort(c),c.id,c.key).limit(1))
    running = _get(active) if active else None
    next_order = _get(waiting) if waiting else None
    focus=running or next_order
    quality=can(ops.QA)
    pending=Batch.produced_qty>Batch.released_qty+Batch.rejected_qty
    result=dict(mode=mode,quality=quality,production=True,line=str(lid or ''),panel=panel,
        lines=[dict(id=str(l.id),name=l.name,counts=counts.get(l.id,(0,0,0))) for l in lines],
        directAllowed=bool(lid and can('production',edit=True,line_id=lid)),
        editable=bool(lid and runs.can_book_production(lid)),queueCount=sum(counts.get(lid,(0,0,0))[:2]),
        batchCount=db.session.scalar(select(func.count(Batch.id)).where(ops.visible_batches('production'),Batch.line_id==lid,
          ~Batch.is_run,Batch.status=='COMPLETED',Batch.produced_qty>0)),
        count=db.session.scalar(select(func.count(Batch.id)).where(ops.visible_batches('quality'),~Batch.is_run,
          Batch.status=='COMPLETED',pending)) if quality else 0,
        focus=_row(focus) if focus else None,selected=_row(order) if order and order!=focus else None,
        next=_row(next_order,_customers([next_order.work])) if running and next_order else None)
    if panel=='batches':
        batches=_batch_list(False,lid,term,not newest)
        result.update(rows=batches['rows'],pager=batches['pager'])
    else:
        if term:
            c=_queue_rows(term)
            q=select(c.key).where(c.line_id==lid)
        if panel=='history':
            q=q.where(c.status!='PENDING').order_by(c.created_at if newest else c.created_at.desc(),c.id,c.key)
        else:
            q=q.where(_queue(c) | _live(c)).order_by(_live(c).desc(),_sort(c).desc() if newest else _sort(c),
                c.id.desc() if newest else c.id, c.key)
        p=_paginate(q)
        p.items=_hydrate(p.items)
        refs=_customers(o.work for o in p.items)
        result.update(rows=[_row(o,refs) for o in p.items],pager=view._pagination(p))
    return result


def studio(mode, selected):
    return render_template('flow/studio.html',title='Quarantine' if mode=='quality' else 'Production',
        data=page_data(mode,selected))


@bp.get('/production/studio/<mode>')
def studio_read(mode):
    if mode=='order':
        return jsonify(_row(_get(request.args.get('id'))))
    if mode in ('production','quality'):
        return jsonify(page_data(mode))
    if mode not in ('eligible','waiting'):abort(404)
    lid=request.args.get('line_id',type=int)
    if not lid:abort(400)
    require('production',edit=True,line_id=lid)
    term=request.args.get('q','').strip()[:120]
    if mode=='waiting':
        c=_queue_rows(term)
        p=_paginate(select(c.key).where(c.line_id==lid,_queue(c)).order_by(_sort(c),c.id,c.key),30)
        p.items=_hydrate(p.items)
        refs=_customers(o.work for o in p.items)
        return jsonify(rows=[_row(o,refs) for o in p.items],pager=view._pagination(p))
    q=select(Schedule).join(Work,Work.id==Schedule.work_id).join(Item,Item.id==Work.item_id).where(
        work_scope(),Work.line_id==lid,Schedule.status=='APPROVED',Work.status=='CONFIRMED',Work.bom_id.is_not(None),
        Item.is_active,Work.error.is_(None) | (Work.error==''))
    if term:
        q=q.where(or_(Work.item_line_reference.icontains(term,autoescape=True),Item.item_name.icontains(term,autoescape=True),
            Work.po_id.in_(select(Customer.purchase_order_id).where(Customer.customer_order_reference.icontains(term,autoescape=True)))))
    p=_paginate(q.order_by(Schedule.due_date,Schedule.id),30)
    works={w.id:w for w in db.session.scalars(select(Work).where(Work.id.in_([s.work_id for s in p.items])).options(joinedload(Work.item)))}
    refs=_customers(works.values())
    rows=[]
    available=runs.available_schedules(p.items)
    for s in p.items:
        w=works[s.work_id]
        remaining=available.get(s.id,0)
        if remaining:
            rows.append(dict(id=str(s.id),item=w.item.item_name,child=w.item_line_reference,customerRef=refs.get(w.po_id) or w.item_line_reference,
                qty=remaining,due=str(s.due_date),bom=str(w.bom_id),manual=url_for('flow.production_booking',schedule_id=s.id)))
    return jsonify(rows=rows,pager=view._pagination(p))


def _locked(key, rev):
    order=_get(key, True)
    if order.revision!=ops._whole(rev,minimum=1):
        raise ValueError('The production order changed. Refresh before continuing.')
    return order


def _change(o, verb, reason=''):
    now=utcnow()
    run=db.session.scalar(select(Batch).where(Batch.id==o.run_batch_id,Batch.is_run,
        Batch.production_order_id==(None if isinstance(o,DirectOrder) else o.id)).with_for_update())
    if not run or o.status!='RUNNING':
        raise ValueError('Select an unfinished production run.')
    work=runs._run_source(o)
    before=dict(state=run.status,queued=bool(o.parked_at))
    if verb in ('pause','return'):
        if o.parked_at or (verb=='pause' and run.status!='RUNNING'):
            raise ValueError('This order is no longer running.')
        o.clock_stop=o.clock_stop or now
        if verb=='return':
            # Close only the physical line occupancy interval. This header has no
            # output. The original order, run identity and material issues survive.
            o.parked_at=now
            run.status='COMPLETED'
            run.completed_at=now
        else:
            run.status='PAUSED'
    elif verb=='resume':
        if not o.parked_at and run.status!='PAUSED':
            raise ValueError('The line state changed.')
        if (o.work_id and (work.status!='CONFIRMED' or work.error)) or not work.item.is_active or not work.line.active:
            raise ValueError('Review the work order before resuming.')
        if db.session.scalar(select(Batch.id).where(Batch.line_id==o.line_id,Batch.id!=run.id,
                Batch.status.in_(['RUNNING','PAUSED'])).limit(1)):
            raise ValueError('The line is occupied.')
        if db.session.scalar(select(LineBlock.id).where(LineBlock.line_id==o.line_id,LineBlock.active,
                LineBlock.start_at<=now,LineBlock.end_at>now).limit(1)):
            raise ValueError('The production line is unavailable now.')
        if db.session.scalar(select(Slot.id).where(Slot.line_id==o.line_id,Slot.id!=(o.slot_id or 0),
                Slot.status.in_(['CONFIRMED','RUNNING']),Slot.start_at<=now,Slot.end_at>now).limit(1)):
            raise ValueError('Another production slot occupies the line.')
        if o.clock_stop:
            o.idle_ms=(o.idle_ms or 0)+max(0,round((now-o.clock_stop).total_seconds()*1000))
        o.clock_stop=o.parked_at=run.completed_at=None
        run.status='RUNNING'
    o.revision+=1
    db.session.flush()
    audit({'pause':'Production paused','return':'Returned to queue','resume':'Production resumed'}[verb],
          o,before,dict(state=run.status,queued=bool(o.parked_at),balance=str(o.remaining)),reason,
          work_id=o.work_id,line_id=o.line_id)


@bp.post('/production/studio')
def studio_write():
    data=request.get_json()
    if not isinstance(data,dict):abort(400)
    verb=data.get('action')
    if verb=='decision':
        require('release',edit=True)
    else:
        require('production',edit=True)
    ops.serialize()  # Acquire the normal flow lock before either side of a switch.
    result={}
    if verb=='book':
        entries=data.get('orders')
        if not isinstance(entries,list) or not 1<=len(entries)<=50 or any(not isinstance(e,dict) for e in entries):
            raise ValueError('Choose approved schedules.')
        if len({str(e.get('schedule_id')) for e in entries})!=len(entries):
            raise ValueError('Select each schedule once.')
        ids=[]
        for entry in entries:
            new=runs.book(entry)
            if str(new.line_id)!=str(data.get('line_id')):abort(403)
            ids.append(str(new.id))
        result['ids']=ids
    elif verb=='decision':
        key=runs.idempotency_key(data.get('request_key'))
        b=ops.read_batch(data.get('batch_id'),'release',True,data.get('revision'))
        if not b.quarantine_qty or data.get('verified') is not True:
            raise ValueError('Verify the quality decision.')
        plus=ops._whole(data.get('release'),b.quarantine_qty)
        releasing=plus > 0
        minus=ops._whole(data.get('reject'),b.quarantine_qty-plus)
        if (data.get('mode') not in ('release','reject') or not (plus or minus)
                or bool(plus) != (data.get('mode')=='release')):
            raise ValueError('Choose a valid release or rejection quantity.')
        # Issue a single current authorization and spend it in this transaction.
        # Replace unspent authorizations without altering any previous usage.
        ops._invalidate_approval(b,'Replaced by explicit stock decision')
        parts=b.allocations if b.slot_id or b.production_order_id else [b]
        fields=dict(remarks=ops._text(data.get('remarks')),verified=True)
        for part in parts:
            suffix='_'+str(part.id) if part is not b else ''
            balance=part.produced_qty-part.released_qty-part.rejected_qty
            n=min(plus,balance)
            m=min(minus,balance-n)
            fields['release'+suffix]=str(n)
            fields['reject'+suffix]=str(m)
            plus-=n
            minus-=m
        if plus or minus:raise ValueError('Review the current allocation balances.')
        def post(step):
            payload=dict(fields,step=step,request_key=runs._digest([key,step]),revision=b.revision)
            ops.decide(b,payload)
            db.session.flush()
        if releasing:
            post('approve')
            for field in fields:
                if field.startswith('reject'): fields[field]='0'
            post('release')
        else:
            post('reject')
        result.update(batch_id=str(b.id),remaining=b.quarantine_qty)
    else:
        o=_locked(data.get('id'),data.get('revision'))
        reason=ops._text(data.get('remarks'),required=False)
        if verb in ('pause','resume','return'):
            _change(o,verb,reason)
        elif verb=='start':
            if o.status!='PENDING' and not o.parked_at:
                raise ValueError('The selected order has already started.')
            if data.get('outgoing'):
                prior=_locked(data['outgoing'],data.get('outgoing_revision'))
                if prior.line_id!=o.line_id or runs._key(prior)==runs._key(o):abort(403)
                _change(prior,'return','Switch to PRD-'+runs._key(o))
            if o.parked_at:
                _change(o,'resume',reason)
            else:
                runs._start(o,data)
        elif verb in ('draft','complete'):
            if o.clock_stop or o.parked_at or o.status!='RUNNING' or db.session.get(Batch,o.run_batch_id).status!='RUNNING':
                raise ValueError('Resume the order before updating production.')
            if verb=='draft':
                draft=data.get('draft')
                if not isinstance(draft,dict) or not isinstance(draft.get('batches'),list) or not 1<=len(draft['batches'])<=50 or len(json.dumps(draft))>65536:
                    raise ValueError('Check the draft quantities and batch rows.')
                if any(not isinstance(row,dict) for row in draft['batches']) or not isinstance(draft.get('manual',{}),dict):
                    raise ValueError('Check the draft batches and materials.')
                o.draft_text=json.dumps(draft)
                o.revision+=1
                audit('Production draft saved',o,after=dict(rows=len(draft['batches'])),work_id=o.work_id,line_id=o.line_id)
            else:
                c=runs._complete(o,data)
                db.session.flush()
                recorded = Batch.direct_output.has(DirectOutput.completion_id==c.id) if isinstance(o,DirectOrder) else Batch.completion_id==c.id
                result['batches']=[dict(id=str(b.id),batch=b.batch_number,qty=b.produced_qty,location='FG-QUARANTINE')
                    for b in db.session.scalars(select(Batch).where(recorded,Batch.produced_qty>0).order_by(Batch.id))]
                if data.get('park') and o.remaining:
                    _change(o,'return',reason)
        elif verb=='cancel' and o.status=='PENDING':
            runs._cancel(o,data)
        else:abort(400)
        if o.work_id and verb in ('complete','cancel','start'):
            from .sales import sync_sales_quantities
            sync_sales_quantities([o.work_id])
        result.update(id=runs._key(o),revision=o.revision)
    db.session.commit()
    return jsonify(ok=True,**result)

