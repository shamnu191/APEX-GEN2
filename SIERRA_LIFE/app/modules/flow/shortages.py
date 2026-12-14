"""Planning demand and explicitly reviewed, local supplier request submission."""
from collections import defaultdict
from hashlib import sha256
from secrets import token_hex
import json

from flask import request, render_template, url_for, redirect, flash, current_app, abort
from itsdangerous import URLSafeTimedSerializer, BadSignature
from sqlalchemy import select, func, exists, or_, literal, union_all, tuple_
from sqlalchemy.orm import joinedload

from ...extensions import db
from ...core.timezone import utcnow
from ...core.references import reserve_serial_references
from ...core.measures import quantity_text
from ..suppliers.models import Supplier
from . import bp
from .common import require, can, page, work_scope, audit, tr
from .materials import (Requirement,Work,Item,PO,Line,RawRequest,Coverage,RawLot,Receipt,actor,
                        reconcile,_lock,eligible_lot_quantities,measure,pending)
from .models import Child, Schedule
from .master_models import ProductionLine


class ProcurementSubmission(db.Model):
    __tablename__='flow_procurement_submission'
    id=db.Column(db.BigInteger,db.Identity(),primary_key=True)
    actor_id=db.Column(db.BigInteger,db.ForeignKey('users.id'),nullable=False)
    key=db.Column(db.String(64),unique=True,nullable=False)
    payload_hash=db.Column(db.String(64),nullable=False)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=utcnow)
    result=db.Column(db.JSON,nullable=False)


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key,salt='flow-procurement-0311')


def _query(args, *, refresh_scope=False):
    q=select(Requirement).join(Work,Work.id==Requirement.work_id).join(Item,Item.id==Requirement.material_id)
    q=q.join(PO,PO.id==Work.po_id).outerjoin(Child,Child.id==Work.child_id)
    q=q.where(work_scope())
    if not refresh_scope:
        q=q.where(Requirement.required>0,Requirement.customer_id.is_(None))
    if args.get('demand')!='all':
        q=q.where(Work.confirmed>0)
    term=str(args.get('q') or '').strip()[:120]
    if term:
        q=q.where(or_(Item.item_code.icontains(term,autoescape=True),Item.item_name.icontains(term,autoescape=True),
                      PO.po_ref.icontains(term,autoescape=True),Child.reference.icontains(term,autoescape=True),
                      Requirement.supplier.has(Supplier.name.icontains(term,autoescape=True))))
    for key,column in [('work_id',Work.id),('line_id',Work.line_id),('material_id',Requirement.material_id),('supplier_id',Requirement.supplier_id)]:
        value=str(args.get(key) or '')
        if value:
            if len(value)>19 or not value.isascii() or not value.isdigit() or not 0<int(value)<2**63:
                # Never broaden a malformed filtered bulk request into all authorized demand.
                return q.where(False)
            q=q.where(column==int(value))
    return q


def _rows(args, ids,limit=2001, *, per_material=None):
    query=_query(args).where(Requirement.material_id.in_(ids))
    if per_material:
        # Limit each material separately so demand for one material cannot hide all other sources.
        ranked=query.with_only_columns(Requirement.id,func.row_number().over(
            partition_by=Requirement.material_id,
            order_by=(Requirement.due_date.asc().nullslast(),Requirement.id)).label('rn')).subquery()
        query=select(Requirement).where(Requirement.id.in_(select(ranked.c.id).where(ranked.c.rn<=per_material)))
    return list(db.session.scalars(query
        .options(joinedload(Requirement.material).joinedload(Item.uom),joinedload(Requirement.supplier),
                 joinedload(Requirement.work).joinedload(Work.child),joinedload(Requirement.work).joinedload(Work.po_line),
                 joinedload(Requirement.work).joinedload(Work.item).joinedload(Item.uom))
        .order_by(Requirement.due_date.asc().nullslast(),Requirement.id).limit(limit)))


def _details(rows):
    data=defaultdict(list)
    schedules=defaultdict(list)
    work={r.work_id:r.work for r in rows}
    for schedule in db.session.scalars(select(Schedule).where(Schedule.work_id.in_(work),
            Schedule.status.in_(('APPROVED','PENDING'))).order_by(Schedule.due_date,Schedule.id)):
        if schedule.status==('APPROVED' if work[schedule.work_id].confirmed else 'PENDING'):
            schedules[schedule.work_id].append(dict(id=str(schedule.id),date=schedule.due_date,qty=schedule.qty))
    for r in rows:
        data[r.material_id].append(dict(id=str(r.id),child=r.work.child.reference if r.work.child else str(r.work.po_id),
            line=r.work.po_line.line_number,product=r.work.item.item_name,unit=r.work.item.uom_display,date=r.due_date,schedules=schedules[r.work_id],
            stage='Approved' if r.work.confirmed else 'Proposed' if r.work.status=='PROPOSED' else 'Requested',
            required=r.required,shortage=r.shortage,remaining=r.purchase))
    return data


def _eligible_materials(args):
    return (_query(args).join(Supplier,Supplier.id==Item.supplier_id)
            .where(Supplier.is_active).with_only_columns(Requirement.material_id)
            .group_by(Requirement.material_id)
            .having(func.sum(Requirement.purchase)>0,
                    func.bool_and(Requirement.supplier_id.is_not_distinct_from(Item.supplier_id))))


def _facet(key,ref,model):
    # Show only choices represented in authorized demand after the other filters.
    args=request.args.to_dict()
    current=args.pop(key,None)
    ids=_query(args).with_only_columns(ref).distinct()
    order=[model.name,model.id]
    if current and len(current)<=19 and current.isascii() and current.isdigit() and int(current)<=9223372036854775807:
        order.insert(0,(model.id==int(current)).desc())
    return select(literal(key),model.id,model.name).where(model.id.in_(ids)).order_by(*order).limit(100)


def _material_scope(keys,material_id,customer_id):
    own={mid for mid,cid in keys if cid is None}
    customer={(mid,cid) for mid,cid in keys if cid is not None}
    scopes=[]
    if own:
        scopes.append(customer_id.is_(None) & material_id.in_(own))
    if customer:
        scopes.append(tuple_(material_id,customer_id).in_(customer))
    return or_(*scopes) if scopes else False


def _stock_totals(keys, *, bookings=True):
    """One aggregate for authorized (material ID, customer ID) pairs, without loading individual lots."""
    if not keys:
        return {}
    rows=eligible_lot_quantities({mid for mid,cid in keys})
    stock=rows.where(_material_scope(keys,Receipt.item_id,RawLot.customer_id)).cte('eligible_stock')
    grouped=(select(stock.c.item_id,stock.c.customer_id,func.sum(stock.c.quantity))
        .group_by(stock.c.item_id,stock.c.customer_id).execution_options(apex_factory_stock_projection=True))
    if bookings:
        from .production_order_models import ProductionOrder, ProductionBooking
        # Collapse pending bookings by lot before the join so overlapping orders cannot
        # multiply physical quantity. Started production has already issued the stock.
        held=(select(ProductionBooking.lot_id,func.sum(ProductionBooking.qty).label('qty'))
            .join(ProductionOrder,ProductionOrder.id==ProductionBooking.order_id)
            .join(stock,stock.c.lot_id==ProductionBooking.lot_id)
            .where(ProductionOrder.status=='PENDING').group_by(ProductionBooking.lot_id).subquery())
        grouped=grouped.outerjoin(held,held.c.lot_id==stock.c.lot_id).add_columns(func.coalesce(func.sum(held.c.qty),0))
    else:
        grouped=grouped.add_columns(literal(0))
    return {(mid,cid):(qty,reserved) for mid,cid,qty,reserved in db.session.execute(grouped)}


@bp.get('/materials/shortages')
def shortage_report():
    require(('materials','planner','orders','reports','procurement'))
    from .material_refresh import refresh_view
    refresh_view(_query(request.args,refresh_scope=True).with_only_columns(
        Work.id,maintain_column_froms=True))
    demand=_query(request.args)
    stmt=select(Item).where(Item.id.in_(demand.with_only_columns(Requirement.material_id))).options(
        joinedload(Item.uom),joinedload(Item.supplier))
    pg=page(stmt.order_by(Item.id if request.args.get('sort')=='oldest' else Item.id.desc()))
    ids=[item.id for item in pg.items]
    facets=defaultdict(list)
    for key,ident,name in db.session.execute(union_all(_facet('line_id',Work.line_id,ProductionLine),
                                                       _facet('supplier_id',Requirement.supplier_id,Supplier))):
        facets[key].append((ident,name))
    physical=defaultdict(int)
    totals={}
    selectable=0
    if ids:
        # Aggregate pending links per source before joining. Multiple incoming orders
        # for one requirement must never multiply required or available quantities.
        sources=demand.where(Requirement.material_id.in_(ids)).with_only_columns(
            Requirement.id,Requirement.material_id,Requirement.required,Requirement.allocated,
            Requirement.shortage,Requirement.incoming,Requirement.purchase,
            Requirement.supplier_id.is_not_distinct_from(Item.supplier_id).label('matched')).cte()
        pending=(select(Coverage.requirement_id,func.sum(Coverage.qty).label('qty'))
            .where(Coverage.requirement_id.in_(select(sources.c.id)),Coverage.pending,Coverage.qty>0)
            .group_by(Coverage.requirement_id).subquery())
        count=(select(func.count()).select_from(_eligible_materials(request.args).subquery()).scalar_subquery()
               if can(('materials','planner'),edit=True) else literal(0))
        sums=(select(sources.c.material_id.label('mid'),func.count().label('source_count'),
            func.sum(sources.c.required).label('required'),func.sum(sources.c.allocated).label('allocated'),
            func.sum(sources.c.shortage).label('shortage'),func.sum(sources.c.incoming).label('incoming'),
            func.sum(sources.c.purchase).label('purchase'),func.coalesce(func.sum(pending.c.qty),0).label('requested'),
            func.bool_and(sources.c.matched).label('matched'),count.label('selectable'))
            .outerjoin(pending,pending.c.requirement_id==sources.c.id).group_by(sources.c.material_id))
        for row in db.session.execute(sums).mappings():
            totals[row.mid]=row
            selectable=row.selectable
        for (mid,_),(qty,_) in _stock_totals({(mid,None) for mid in ids},bookings=False).items():
            physical[mid]=qty
    return render_template('flow/shortages.html',pg=pg,totals=totals,physical=physical,
        details=_details(_rows(request.args,ids,per_material=10)) if ids else {},fmt=quantity_text,
        lines=facets['line_id'],suppliers=facets['supplier_id'],selectable=selectable,
        title=tr('Material Shortage Report','تقرير نقص المواد'))


@bp.post('/materials/shortages/preview')
def procurement_preview():
    require(('materials','planner'),edit=True)
    filters={k:request.form.get(k,'') for k in ('q','demand','line_id','work_id','material_id','supplier_id','sort')}
    selected=request.form.getlist('material')
    if request.form.get('all_filtered')=='yes':
        selected=list(db.session.scalars(_eligible_materials(filters).limit(501)))
    if not selected or len(selected)>500 or any(len(str(i))>19 or not str(i).isascii() or not str(i).isdigit() or not 0<int(i)<2**63 for i in selected):
        raise ValueError(tr('Select up to 500 materials within the filter.', 'اختر حتى ٥٠٠ مادة ضمن التصفية.'))
    ids=sorted({int(i) for i in selected})
    _lock()
    reconcile(material_ids=ids)
    rows=_rows(filters,ids)
    if len(rows)>2000:
        raise ValueError('Narrow the order or line filter to at most 2,000 source requirements.')
    rows=[r for r in rows if r.purchase>0 and not r.customer_id]
    if not rows:
        raise ValueError(tr('No uncovered supplier purchase demand remains.', 'لا يوجد طلب شراء غير مغطى.'))
    for r in rows:
        require(('materials','planner'),edit=True,line_id=r.work.line_id)
        if not r.supplier or not r.supplier.is_active or r.material.supplier_id!=r.supplier_id:
            raise ValueError('Supplier Setup Required. Check the selected raw material supplier.')
    snapshot=[dict(id=str(r.id),material=str(r.material_id),supplier=str(r.supplier_id),qty=str(r.purchase)) for r in rows]
    groups={}
    for r in rows:
        group=groups.setdefault(r.material_id,dict(item=r.material,supplier=r.supplier,total=0))
        group['total']+=r.purchase
    payload=dict(actor=str(actor()),filters=filters,nonce=token_hex(24),rows=snapshot)
    html=render_template('flow/_procurement_review.html' if request.headers.get('X-Apex-Material')=='review' else 'flow/procurement_preview.html',
        groups=groups,details=_details(rows),
        token=_signer().dumps(payload),fmt=quantity_text,title=tr('Review procurement request','مراجعة طلب الشراء'))
    db.session.commit()
    return html


@bp.post('/materials/shortages/submit')
def procurement_submit():
    require(('materials','planner'),edit=True)
    try:
        payload=_signer().loads(request.form.get('review',''),max_age=900)
    except BadSignature:
        raise ValueError('The review expired. Review current shortages again.') from None
    if payload.get('actor')!=str(actor()):
        abort(403)
    reason=request.form.get('reason','').strip()
    if not reason or len(reason)>500:
        raise ValueError('Enter a procurement request reason up to 500 characters.')
    qty={str(mid):str(measure(request.form.get('qty-'+str(mid),'0'),zero=True)) for mid in {r['material'] for r in payload['rows']}}
    fingerprint=sha256(json.dumps([payload,qty,reason],sort_keys=True).encode()).hexdigest()
    key=sha256((str(actor())+'|'+payload['nonce']).encode()).hexdigest()
    _lock()
    prior=db.session.scalar(select(ProcurementSubmission).where(ProcurementSubmission.key==key))
    if prior:
        if prior.payload_hash!=fingerprint:
            raise ValueError('This review already created a different request.')
        if request.headers.get('X-Apex-Material')=='submit':
            return {'ok':True,'message':tr('Procurement request already recorded.','تم تسجيل طلب الشراء مسبقاً.')}
        flash(tr('Procurement request already recorded.','تم تسجيل طلب الشراء مسبقاً.'),'success')
        return redirect(url_for('flow.shortage_report',**payload['filters']))
    ids={int(r['material']) for r in payload['rows']}
    reconcile(material_ids=ids)
    fresh={str(r.id):r for r in _rows(payload['filters'],ids)}
    rows=[]
    balances={int(mid):measure(n,zero=True) for mid,n in qty.items()}
    for entry in payload['rows']:
        r=fresh.get(entry['id'])
        if not r or str(r.material_id)!=entry['material'] or str(r.supplier_id)!=entry['supplier'] or r.purchase!=measure(entry['qty']):
            raise ValueError('Demand or incoming supply changed. Review the latest requirement.')
        require(('materials','planner'),edit=True,line_id=r.work.line_id)
        if not r.supplier or not r.supplier.is_active or r.customer_id or r.supplier_id!=r.material.supplier_id:
            raise ValueError('Check the supplier and demand source.')
        take=min(balances[r.material_id],r.purchase)
        if take:
            rows.append((r,take))
            balances[r.material_id]-=take
    if any(balances.values()) or not rows:
        raise ValueError('Use a positive quantity within the reviewed requirement.')
    result=_submit_rows(rows,reason)
    db.session.add(ProcurementSubmission(actor_id=actor(),key=key,payload_hash=fingerprint,result=result))
    reconcile(material_ids=ids)
    db.session.commit()
    if request.headers.get('X-Apex-Material')=='submit':
        return {'ok':True,'message':tr('Procurement request recorded.','تم تسجيل طلب الشراء.')}
    flash(tr('Procurement request recorded.','تم تسجيل طلب الشراء.'),'success')
    return redirect(url_for('flow.shortage_report',**payload['filters']))


def _submit_rows(rows,reason):
    grouped=defaultdict(list)
    source_details={d['id']:d for details in _details([r for r,_ in rows]).values() for d in details}
    for r,q in rows:
        grouped[r.supplier_id,r.material_id].append((r,q))
    existing={}
    suppliers={sid for sid,_ in grouped}
    parents={}
    for po,line,tag in db.session.execute(select(PO,Line,RawRequest).join(Line,Line.purchase_order_id==PO.id)
            .join(RawRequest,RawRequest.po_line_id==Line.id).where(PO.supplier_id.in_(suppliers),
            ~RawRequest.retired,PO.issued_version==0,PO.status.in_(('DRAFT','EMAIL_FAILED')))
            .order_by(PO.id,Line.id).with_for_update(of=(PO,Line,RawRequest))):
        if pending(po):
            parents.setdefault(po.supplier_id,po)
            existing.setdefault((po.supplier_id,line.item_id),(line,tag))
    missing=sorted(suppliers-parents.keys())
    vendors={supplier.id:supplier for supplier in db.session.scalars(select(Supplier)
        .where(Supplier.id.in_(missing)).order_by(Supplier.id).with_for_update(read=True))}
    for sid,reference in zip(missing,reserve_serial_references('PO',len(missing))):
        supplier=vendors.get(sid)
        if not supplier or not supplier.is_active:
            raise ValueError('Supplier is no longer active.')
        po=PO(po_ref=reference,supplier_id=sid,supplier_name_snapshot=supplier.name[:255],
              supplier_email_snapshot=supplier.email or '',created_by=actor(),remarks=reason)
        db.session.add(po);parents[sid]=po
    db.session.flush()
    result=[]
    links={(link.requirement_id,link.po_line_id):link for link in db.session.scalars(select(Coverage)
        .where(Coverage.requirement_id.in_([r.id for r,_ in rows])))}
    for key,parts in grouped.items():
        total=sum(q for _,q in parts)
        if key in existing:
            line,tag=existing[key]
            line.ordered_qty+=total
        else:
            line=Line(purchase_order_id=parents[key[0]].id,item_id=key[1],ordered_qty=total)
            db.session.add(line);db.session.flush()
            tag=RawRequest(po_line_id=line.id,retired=False)
            db.session.add(tag)
        for r,q in parts:
            link=links.get((r.id,line.id))
            if not link:
                link=Coverage(requirement_id=r.id,po_line_id=line.id,qty=0,pending=True);db.session.add(link)
                links[r.id,line.id]=link
            link.qty+=q
        audit('Reviewed procurement request submitted',line,after=dict(quantity=str(total),
            sources=[dict(requirement=str(r.id),work=str(r.work_id),po_line=str(r.work.po_line_id),
                qty=str(q),date=str(r.due_date or ''),
                schedules=source_details[str(r.id)]['schedules']) for r,q in parts]),reason=reason)
        result.append(dict(po=str(line.purchase_order_id),line=str(line.id),qty=str(total)))
    db.session.flush()
    return result


def work_breakdown(work_ids):
    """Bounded requirements followed by grouped stock/booking and planning queries."""
    ids=list(dict.fromkeys(int(i) for i in work_ids))
    if len(ids)>100:
        raise ValueError('Load at most 100 order rows at once.')
    requirements=list(db.session.scalars(select(Requirement).join(Work,Work.id==Requirement.work_id)
        .where(Requirement.work_id.in_(ids),work_scope(),Requirement.required>0)
        .options(joinedload(Requirement.material).joinedload(Item.uom)).order_by(Requirement.id)))
    result=defaultdict(list)
    if not requirements:
        return result
    keys={(r.material_id,r.customer_id) for r in requirements}
    stock=_stock_totals(keys)
    planned={(mid,cid):qty for mid,cid,qty in db.session.execute(select(Requirement.material_id,
        Requirement.customer_id,func.sum(Requirement.allocated)).where(
            _material_scope(keys,Requirement.material_id,Requirement.customer_id),Requirement.required>0)
        .group_by(Requirement.material_id,Requirement.customer_id))}
    for r in requirements:
        key=r.material_id,r.customer_id
        physical,held=stock.get(key,(0,0))
        result[r.work_id].append(dict(id=str(r.id),material_id=str(r.material_id),
            code=r.material.item_code,material=r.material.item_name,name=r.material.item_name,
            uom=r.material.uom_display,required=r.required,usable=physical,
            committed_elsewhere=max(0,planned.get(key,0)-r.allocated)+held,hard_booked=held,
            available_for_order=r.allocated,shortage=r.shortage,incoming=r.incoming))
    return result
