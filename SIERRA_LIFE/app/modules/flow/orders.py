"""Route authenticated customer lines before acceptance; preserve immutable schedules."""
from collections import defaultdict
from datetime import date

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import joinedload, selectinload

from ...core.timezone import utcnow, business_today
from ...extensions import db
from ...independent.models import LifeCustomerOrder
from ..items.models import Item
from ..items.units import clean_name, match_values
from ..procurement.models import (PurchaseOrder as PO, PurchaseOrderLine as POL,
    PurchaseOrderCancellationAction as Cancel, SupplierResponseLine, PurchaseOrderDispatch)
from . import bp, bridge, materials, planning, production, shipping
from .common import audit, can, effective_work_line, page, po_scope, require, scope, serialize, tr, work_for, work_scope
from .master_models import AlternativeLine, Bom, FactoryItem, ProductionLine
from .models import Change, Child, Schedule, Work

READ = ('orders','confirmed','planner','production','shipping','reports')
CLOSED = ('CANCELLED','REJECTED')


def _allocate_children(po, line_ids):
    children = {c.line_id:c for c in db.session.scalars(select(Child).where(Child.po_id==po.id))}
    seq = max((x.sequence for x in children.values()),default=0)
    for lid in sorted(set(line_ids)-set(children)):
        seq += 1
        children[lid] = Child(po_id=po.id,line_id=lid,sequence=seq,reference=f'{po.po_ref}-{seq}')
        db.session.add(children[lid])
    db.session.flush()
    return children


def _validate(source, item, profile, units, catalog_status=None):
    if not source or source.conflict or source.item_id != item.id:
        return 'Item identity conflict'
    if catalog_status and (catalog_status.problem or catalog_status.item_id!=item.id or not catalog_status.eligible):
        if not catalog_status.eligible:
            return 'Finished Product Inactive'
        return 'Item identity conflict'
    if not profile or profile.kind != 'FINISHED':
        return 'Finished Product Not Found'
    if not item.is_active:
        return 'Finished Product Inactive'
    # A verified customer line is a snapshot. A subsequent master rename never
    # changes its source identifier, BOM version, or historical item label.
    known=bool(source.verified and catalog_status and catalog_status.item_id==item.id)
    if not known and item.item_code != source.item_code:
        return 'Item Code Mismatch'
    if not known and clean_name(item.item_name) != clean_name(source.item_name):
        return 'Item Name Mismatch'
    matches = units.get(clean_name(source.uom),[])
    if len(matches)!=1 or not matches[0].is_active or matches[0].id != item.uom_id or item.uom_correction_required:
        return 'UOM Mismatch'
    bridge.verify(source,item.id)
    if not profile.line or not profile.line.active:
        return 'Production Line Missing'


def _work_state(w):
    return dict(ordered=w.ordered,confirmed=w.confirmed,status=w.status,error=w.error,
                pack_rate_id=w.pack_rate_id,pieces_per_unit=w.pieces_per_unit,
                bom_id=w.bom_id,line_id=w.line_id,child_id=w.child_id,priority=w.priority)


def original_order(line, source_line_id):
    number = str(line.line_number)
    return (line.added_version, 0 if number.isascii() and number.isdigit() else 1,
            int(number) if number.isascii() and number.isdigit() else 0,
            number, source_line_id or line.id)


def intake(po_id, *, retry=False, work_id=None):
    """Idempotent inside the signed inbox transaction. Never commit a peer session."""
    serialize()
    db.session.flush()
    po = db.session.scalar(select(PO).join(LifeCustomerOrder,LifeCustomerOrder.purchase_order_id==PO.id)
        .where(PO.id==po_id).with_for_update(of=PO))
    if not po or po.issued_version < 1:
        raise ValueError('Only an issued customer order can enter manufacturing.')
    sources = bridge.source_lines(po.id)
    from .catalog import CatalogState
    catalog={(r.source_instance,r.source_id):r for r in db.session.scalars(select(CatalogState).where(
        CatalogState.source_instance.in_({s.source_instance for s in sources.values()}),
        CatalogState.source_id.in_({s.source_item_id for s in sources.values()})))}
    lines = list(db.session.scalars(select(POL).where(POL.purchase_order_id==po.id,
        POL.added_version<=po.issued_version).options(joinedload(POL.item)).order_by(POL.id)))
    existing = {w.po_line_id:w for w in db.session.scalars(select(Work).where(Work.po_id==po.id)
        .with_for_update(of=Work))}
    if retry:
        lines = [p for p in lines if p.id in existing and existing[p.id].status=='SETUP']
    if work_id is not None:
        # An interactive Recheck is authorized for one Work row. Other teams'
        # SETUP siblings must not be changed as a side effect of that action.
        lines = [p for p in lines if p.id in existing and existing[p.id].id==work_id]
    if not lines:
        return []
    cancelled = dict(db.session.execute(select(Cancel.purchase_order_line_id,func.sum(Cancel.approved_cancel_qty))
        .where(Cancel.purchase_order_id==po.id).group_by(Cancel.purchase_order_line_id)).all())
    item_ids = {p.item_id for p in lines}
    items = {i.item_id:i for i in db.session.scalars(select(FactoryItem).options(joinedload(FactoryItem.line))
             .where(FactoryItem.item_id.in_(item_ids)))}
    boms = {b.item_id:b for b in db.session.scalars(select(Bom).where(Bom.status=='APPROVED',
        Bom.item_id.in_(item_ids)).options(selectinload(Bom.entries)))}
    materials_by_id = {i.item_id:i for i in db.session.scalars(select(FactoryItem).where(
        FactoryItem.item_id.in_({e.material_id for b in boms.values() for e in b.entries}),
        FactoryItem.kind=='RAW').options(joinedload(FactoryItem.item).joinedload(Item.uom)))}
    from . import order_units
    units = match_values({src.uom for src in sources.values()})
    rates = order_units.approved_rates(item_ids, units)
    # The parent is locked. Existing, closed and cancelled lines keep their
    # numbers. A schedule descendant shares its original item reference.
    last = max((w.item_sequence for w in existing.values()), default=0)
    sequences = {line.id: seq for seq, line in enumerate(
        sorted((line for line in lines if line.id not in existing), key=lambda line: original_order(
            line, getattr(sources.get(line.id), 'source_line_id', None))), last+1)}
    processed = []
    for p in lines:
        old = existing.get(p.id)
        if old and old.status in CLOSED:
            continue
        w = old or Work(po_id=po.id,po_line_id=p.id,item_id=p.item_id,
                        item_root_line_id=p.id,item_sequence=sequences[p.id],
                        item_line_reference=f'{po.po_ref}-{sequences[p.id]}',requested_qty=int(p.ordered_qty),ordered=int(p.ordered_qty),
                        confirmed=0,produced=0,status='SETUP',priority=0)
        before = _work_state(w) if old else None
        qty = int(p.ordered_qty) - int(cancelled.get(p.id,0))
        if (old and p.item_id!=w.item_id) or qty < w.confirmed:
            raise ValueError('Resolve outstanding commitments before changing this product or quantity.')
        if qty <= 0 or po.status=='CANCELLED':
            if w.confirmed or w.produced:
                raise ValueError('Customer approval is required to cancel this active commitment.')
            w.status='CANCELLED'
            w.can_produce=0
        else:
            w.ordered=qty
            profile = items.get(p.item_id)
            source=sources.get(p.id)
            status=catalog.get((source.source_instance,source.source_item_id)) if source else None
            error = _validate(source,p.item,profile,units,status)
            if w.bom_id and old and old.status!='SETUP':
                # Never replace an existing snapshot on receipt, replay, or master edits.
                if error:
                    w.error=error
                elif w.error not in ('Revision under review','Schedule line synchronization pending','Schedule line reconciliation required'):
                    w.error=None
            else:
                # Visibility follows the product's configured team even while
                # an identity, UOM or BOM issue blocks confirmation. Leaving
                # line_id empty hid these requests from assigned-line staff.
                if profile and profile.kind=='FINISHED' and profile.line and profile.line.active:
                    w.line_id=profile.line_id
                if not error:
                    error=order_units.pin(w, source, units, rates)
                if not error:
                    bom=boms.get(p.item_id)
                    if not bom or not bom.entries or not bom.approved_at:
                        error='BOM Configuration Required'
                    elif any(e.qty<=0 or e.material_id not in materials_by_id or
                          not materials_by_id[e.material_id].item.is_active or
                          not materials_by_id[e.material_id].item.uom or
                          not materials_by_id[e.material_id].item.uom.is_active or
                          materials_by_id[e.material_id].item.uom_id!=e.uom_id for e in bom.entries):
                        error='BOM Invalid or Not Approved'
                    else:
                        w.bom_id=bom.id
                w.status='SETUP' if error else 'PENDING'
                w.error=error
        processed.append((w,before))
    # Do not autoflush a line assignment before the parent has its permanent ID.
    with db.session.no_autoflush:
        children = {c.line_id:c for c in db.session.scalars(select(Child).where(Child.po_id==po.id))}
        new = sorted({w.line_id for w,_ in processed if w.line_id} - children.keys())
        seq=max((c.sequence for c in children.values()),default=0)
        for i,lid in enumerate(new,seq+1):
            children[lid]=Child(po_id=po.id,line_id=lid,sequence=i,reference=f'{po.po_ref}-{i}')
            db.session.add(children[lid])
        for w,before in processed:
            if w.line_id:
                w.child=children[w.line_id]
            if before is None:
                db.session.add(w)
    db.session.flush()
    changed=[]
    for w,before in processed:
        if before!=_work_state(w):
            changed.append(w.id)
            audit('Product setup required' if w.error else ('Order routed' if before is None else 'Order revalidated'),
                  w,before,_work_state(w),w.error,work_id=w.id,line_id=w.line_id)
    if changed:
        materials.reconcile(changed)
    return changed


def revalidate(item_id=None):
    db.session.flush()
    q=select(Work.po_id).where(Work.status=='SETUP')
    if item_id:
        q=q.where(Work.item_id.in_(item_id) if isinstance(item_id,(list,tuple,set)) else Work.item_id==item_id)
    for po_id in db.session.scalars(q.distinct().order_by(Work.po_id)):
        intake(po_id,retry=True)


def _valid_amount(w, qty):
    from .catalog import can_configure
    if not 0<=qty<=9223372036854775807 or w.po.document_version!=w.po.issued_version:
        raise ValueError('Review the current issued quantity and PO revision.')
    from .production_orders import committed_schedule_qty
    booked=sum(committed_schedule_qty(list(db.session.scalars(select(Schedule.id).where(Schedule.work_id==w.id)))).values())
    if max(w.produced+planning.committed_qty(w.id), booked)>qty:
        raise ValueError('Replan reserved capacity first. Completed production cannot be cancelled.')
    if qty==0:
        return # Rejection does not require a manufacturable BOM.
    if w.status in CLOSED or w.error or not w.line or not w.line.active or not can_configure(w.item_id) or not w.bom_id:
        raise ValueError('Review product, line and BOM setup before confirmation.')
    if not w.bom.approved_at or w.bom.status not in ('APPROVED','RETIRED'):
        raise ValueError('BOM Configuration Required')
    if not db.session.scalar(select(bridge.SourceLine.id).where(
            bridge.SourceLine.po_line_id==w.po_line_id,bridge.SourceLine.item_id==w.item_id,
            bridge.SourceLine.verified.is_(True))):
        raise ValueError('Verify the signed item identity before manufacturing.')


def confirm(w, rows, reason='', kind='CONFIRM'):
    """Each revision describes the complete replacement schedule, never a delta."""
    if kind not in ('CONFIRM','REJECT','CANCEL') or w.status=='PROPOSED':
        raise ValueError('Resolve the existing proposal before submitting another response.')
    if (kind=='REJECT' and w.confirmed) or (kind=='CANCEL' and not w.confirmed):
        raise ValueError('Only an existing confirmation can be cancelled.')
    if kind=='CONFIRM' and w.confirmed:
        kind='REVISE'
    reason=reason.strip()
    if len(reason)>2000:
        raise ValueError('Remarks must be at most 2,000 characters.')
    if kind in ('CANCEL','REJECT'):
        rows=[]
    elif not rows or len(rows)>120 or len({d for q,d in rows})!=len(rows) or any(
            type(q)!=int or q<=0 or d<business_today() for q,d in rows):
        if rows and all(q==0 for q,d in rows):
            kind='CANCEL' if w.confirmed else 'REJECT';rows=[]
        else:
            raise ValueError('Provide distinct current or future dates with positive whole quantities.')
    total=sum(q for q,d in rows)
    _valid_amount(w,total)
    requested=w.po.order_planned_etd
    review=(total!=w.requested_qty or kind!='CONFIRM' or (requested and any(d!=requested for q,d in rows)))
    if kind in ('REJECT','CANCEL','REVISE') and not reason:
        raise ValueError('Enter a reason for this rejection, cancellation or revision.')
    change=Change(work_id=w.id,actor_id=current_user.id,kind=kind,status='PENDING',
                  original_qty=w.confirmed,proposed_qty=total,reason=reason)
    change.schedules=[Schedule(work_id=w.id,qty=q,due_date=d,status='PENDING') for q,d in sorted(rows,key=lambda x:x[1])]
    db.session.add(change)
    previous=_work_state(w)
    w.status='PROPOSED'
    db.session.flush()
    audit('Customer approval requested' if (review or reason) and kind!='REJECT' else 'Order response recorded',
          change,previous,dict(quantity=total,dates=[(q,d.isoformat()) for q,d in rows]),reason,
          work_id=w.id,line_id=w.line_id)
    if not review:
        decide(change.id,True,reason,'Factory #'+str(current_user.id))
    else:
        materials.reconcile([w.id])
    return change


def decide(change_id, approved, reason, actor, *, schedule_plan=None, peer=None, event_id=None):
    serialize()
    c=db.session.scalar(select(Change).where(Change.id==change_id).with_for_update())
    if not c or c.status!='PENDING' or type(approved)!=bool:
        raise ValueError('This proposal is no longer pending.')
    w=db.session.scalar(select(Work).where(Work.id==c.work_id).with_for_update())
    if w.status!='PROPOSED' or w.confirmed!=c.original_qty:
        raise ValueError('The original commitment has changed.')
    previous=_work_state(w)
    if approved:
        _valid_amount(w,c.proposed_qty)
        if sum(s.qty for s in c.schedules)!=c.proposed_qty:
            raise ValueError('Schedule quantities have changed.')
        from .production_orders import validate_schedule_revision, committed_schedule_qty, assigned_schedule_qty
        validate_schedule_revision(w.id, [(s.qty,s.due_date) for s in c.schedules])
        schedule_ids=list(db.session.scalars(select(Schedule.id).where(Schedule.work_id==w.id)))
        occupied=committed_schedule_qty(schedule_ids)
        for sid,quantity in assigned_schedule_qty(schedule_ids).items():
            occupied[sid]=int(occupied.get(sid,0))+int(quantity)
        previous_schedules={s.due_date:s for s in db.session.scalars(select(Schedule).where(Schedule.work_id==w.id,Schedule.status=='APPROVED').with_for_update())}
        for proposed in c.schedules:
            old=previous_schedules.pop(proposed.due_date,None)
            if old and old.qty==proposed.qty:
                proposed.status='REPLACED'
            elif old:
                if occupied.get(old.id,0):raise ValueError('Cancel unstarted production before revising a booked schedule.')
                old.status='REPLACED'
        for old in previous_schedules.values():old.status='REPLACED'
        w.confirmed=c.proposed_qty
        w.due_date=min((s.due_date for s in c.schedules),default=None)
    c.status='APPROVED' if approved else 'REJECTED'
    c.decision_reason=(reason or '')[:2000]
    c.decided_by=str(actor)[:255]
    c.decided_at=utcnow()
    for s in c.schedules:
        if s.status!='REPLACED':s.status=c.status
    w.status=('CANCELLED' if c.kind=='CANCEL' else 'REJECTED') if approved and not w.confirmed else (
        'CONFIRMED' if w.confirmed else 'PENDING')
    db.session.flush()
    if approved:
        if schedule_plan is not None:
            from .schedule_lines import apply
            apply(w.po,schedule_plan,peer,event_id)
        else:
            from .schedule_lines import pending
            pending(w)
            bridge.sync_confirmation(w.po_id)
            from .sales import ensure_sales
            ensure_sales(w.po_id)
    materials.reconcile([w.id])
    audit('Proposal '+c.status.lower(),c,previous,{**_work_state(w),'decision_by':c.decided_by},reason,
        work_id=w.id,line_id=w.line_id)


def _options():
    return (joinedload(Work.po),joinedload(Work.item).joinedload(Item.uom),joinedload(Work.child),joinedload(Work.line),
            joinedload(Work.po_line),joinedload(Work.bom))


def filtered(queue,exclude=None):
    q=select(Work).join(PO,PO.id==Work.po_id).join(Item,Item.id==Work.item_id).outerjoin(Child,Child.id==Work.child_id)
    q=q.where(work_scope())
    if queue=='requests':
        q=q.where(Work.status.in_(['PENDING','SETUP','PROPOSED']))
    elif queue=='confirmed':
        q=q.where(Work.confirmed>0)
    keyword=request.args.get('q','').strip()[:120]
    if keyword:
        q=q.where(or_(*(x.icontains(keyword,autoescape=True) for x in
            (PO.po_ref,Work.item_line_reference,Item.item_code,Item.item_name)), PO.id.in_(select(
                LifeCustomerOrder.purchase_order_id).where(LifeCustomerOrder.customer_order_reference.icontains(keyword,autoescape=True)))))
    for field in ('po_id','line_id','child_id','item_id'):
        if field!=exclude and request.args.get(field,type=int):
            column=effective_work_line() if field=='line_id' else getattr(Work,field)
            q=q.where(column==request.args.get(field,type=int))
    if exclude!='status' and request.args.get('status'):
        q=q.where(Work.status==request.args['status'])
    if exclude!='status' and request.args.get('risk'):
        q=q.where(Work.status.not_in(CLOSED),Work.ordered>Work.produced,
                  or_(Work.due_date<business_today(),Work.material_status.in_(['SHORTAGE','PARTIAL','SUPPLIER_SETUP','INCOMING'])))
    return q.order_by(Work.id if request.args.get('sort')=='oldest' else Work.id.desc())


def lines_for_user():
    return list(db.session.scalars(select(ProductionLine).where(scope(ProductionLine.id)).order_by(ProductionLine.name)))


def order_list(queue):
    require(READ)
    from .order_workspace import order_workspace
    return order_workspace(queue=queue)


@bp.get('/orders')
def orders():
    if request.args.get('queue')=='confirmed':
        return redirect(url_for('operations.order_tracking'))
    return order_list(request.args.get('queue','requests'))


@bp.post('/orders/<int:po_id>/prepare-review')
def prepare_request(po_id):
    """Open an unanswered imported request in the current review workflow."""
    require('orders',True)
    from ..factory.routing import authorized_factory_po
    from .request_queue import can_route_unanswered
    # The shared POST guard owns the FactoryFlow advisory lock. This parent
    # lock also serializes older Factory response routes on the same PO.
    po=authorized_factory_po(current_user,po_id,edit=True,lock=True)
    if db.session.scalar(select(Work.id).where(Work.po_id==po.id).limit(1)):
        return redirect(url_for('factory.order_requests',selected=po.id),303)
    if not can_route_unanswered(po.id):
        raise ValueError('This request already has a response or commitment. Review its existing order details.')
    if not intake(po.id):
        raise ValueError('No issued customer lines are available for review.')
    audit('Customer request prepared for review',po,
        reason='Opened from Review PO Request; existing authenticated customer identities retained.')
    bridge.publish(po.id)
    db.session.commit()
    return redirect(url_for('factory.order_requests',selected=po.id),303)


@bp.get('/orders/<int:work_id>')
def order_detail(work_id):
    require(READ)
    w=work_for(work_id)
    from .material_refresh import ensure_current
    ensure_current([w.id],commit=True)
    history=list(db.session.scalars(select(Change).where(db.or_(Change.work_id==w.id,
        Change.id.in_(select(Schedule.change_id).where(Schedule.work_id==w.id))))
        .options(selectinload(Change.schedules)).order_by(Change.id.desc()).limit(50)))
    return render_template('flow/detail.html',w=w,history=history,
        src=db.session.scalar(select(bridge.SourceLine).where(bridge.SourceLine.po_line_id==w.po_line_id)),
        ship=shipping.progress([w.id])[w.id],prod=production.progress([w.id]).get(w.id,{}),
        today=business_today(),editable=can(('confirmed' if w.confirmed else 'orders'),True,w.line_id))


@bp.post('/orders/<int:work_id>')
def respond(work_id):
    w=work_for(work_id,True)
    data=request.get_json() if request.is_json else request.form
    if request.is_json and not isinstance(data,dict):
        raise ValueError('An order response object is required.')
    action=data.get('action','CONFIRM')
    if str(data.get('version',''))!=w.updated_at.isoformat():
        raise ValueError('Order changed. Reload the order to review the latest balance.')
    reason=str(data.get('reason','')).strip()
    if action=='retry':
        require(('orders','planner','masters'),True,w.line_id)
        intake(w.po_id,retry=w.status=='SETUP',work_id=w.id)
    elif action in ('reroute','priority'):
        require('planner',True,w.line_id)
        before=_work_state(w)
        if action=='priority':
            w.priority=int(data['priority'])
            if not 0<=w.priority<=100 or not reason or w.status in CLOSED:
                raise ValueError('Enter priority 0–100 with a reason for an active order.')
        else:
            lid=int(data['line_id'])
            require('planner',True,lid)
            allowed=db.session.scalar(select(FactoryItem.line_id).where(FactoryItem.item_id==w.item_id))
            alt=db.session.scalar(select(AlternativeLine.id).where(AlternativeLine.item_id==w.item_id,
                AlternativeLine.line_id==lid,AlternativeLine.active))
            if not reason or w.status!='PENDING' or not (allowed==lid or alt) or not db.session.get(ProductionLine,lid).active:
                raise ValueError('Choose an eligible active line before confirmation and enter a reason.')
            w.child=_allocate_children(w.po,[lid])[lid]
            w.line_id=lid
        db.session.flush()
        materials.reconcile([w.id])
        audit('Order planning changed',w,before,_work_state(w),reason,work_id=w.id,line_id=w.line_id)
    else:
        require(('confirmed' if w.confirmed else 'orders'),True,w.line_id)
        if request.is_json:
            entries=data.get('schedules') or []
            if not isinstance(entries,list) or len(entries)>120 or any(not isinstance(s,dict) or
                    'qty' not in s or not isinstance(s.get('date'),str) for s in entries):
                raise ValueError('Each proposed schedule must include a quantity and date.')
            quantities=[int(str(s['qty'])) for s in entries]
            rows=[(q,date.fromisoformat(s['date']) if q else business_today()) for q,s in zip(quantities,entries)] if action=='CONFIRM' else []
        else:
            values=request.form.getlist('qty')
            dates=request.form.getlist('date')
            rows=[(int(q),date.fromisoformat(d) if int(q) else business_today()) for q,d in zip(values,dates,strict=True)] if action=='CONFIRM' else []
        confirm(w,rows,reason,action)
    db.session.commit()
    if request.is_json:
        return jsonify(ok=True,work_id=str(work_id),status=w.status,confirmed=str(w.confirmed))
    flash(tr('Order response saved.','تم حفظ الرد.'),'success')
    return redirect(url_for('flow.order_detail',work_id=w.id))


@bp.route('/initialize',methods=['GET','POST'])
def initialize():
    require('admin',request.method=='POST')
    from ..factory.routing import factory_parent_conditions
    q=select(PO).where(PO.id.in_(po_scope()),PO.issued_version>0,PO.status.in_(['OPEN','WAITING_SUPPLIER_REVIEW']),
        *factory_parent_conditions(current_user),
        ~PO.id.in_(select(Work.po_id)), ~PO.id.in_(select(PurchaseOrderDispatch.purchase_order_id).where(
            PurchaseOrderDispatch.purchase_order_id.is_not(None))),~PO.id.in_(select(POL.purchase_order_id).join(
                SupplierResponseLine,SupplierResponseLine.purchase_order_line_id==POL.id)))
    if request.method=='POST':
        po=db.session.scalar(q.where(PO.id==request.form.get('id',type=int)).with_for_update(of=PO))
        reason=request.form.get('reason','').strip()
        if not po or not reason or not request.form.get('reviewed'):
            raise ValueError('Review the outstanding legacy order and enter a reason.')
        if not intake(po.id):
            raise ValueError('No issued lines are available.')
        audit('Legacy order initialized',po,reason=reason)
        db.session.commit()
        return redirect(url_for('flow.orders',po_id=po.id))
    return render_template('flow/initialize.html',result=page(q.order_by(PO.id.desc())))

