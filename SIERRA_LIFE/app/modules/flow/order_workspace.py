"""PO windows share the authorized work projection, never the purchasing queue."""
from collections import defaultdict
from decimal import Decimal, localcontext
from flask import render_template, request, url_for
from flask_login import current_user
from sqlalchemy import case, exists, func, literal, or_, select, union_all
from sqlalchemy.orm import joinedload

from ...core.pagination import Page
from ...core.security import module_permissions
from ...extensions import db
from ...independent.models import LifeCustomer, LifeCustomerOrder, LifeReceiptAcknowledgement as Ack
from ..items.models import Item, MeasurementUnit
from ..operations.models import OperationsOrder, OperationsOrderLine
from ..procurement.models import PurchaseOrder as PO, PurchaseOrderLine as POL
from . import view_context
from .common import can, effective_work_line, po_scope, work_scope, tr, profile, unscoped_master
from .master_models import ProductionLine, BomEntry
from .models import Child, Schedule, Work
from .production_models import Batch, BatchAllocation
from .production_order_models import ProductionOrder
from .sales import SalesLink
from .orders import _options, filtered
from .order_review import ff_review


def _window(stmt, page_key, size_key, *, scalars=False, first_match=None):
    size=max(1,min(request.args.get(size_key,10,type=int),100))
    source=stmt.order_by(None).subquery()
    counts=select(func.count()).select_from(source)
    if first_match is not None:
        counts=counts.add_columns(func.count().filter(source.c.po_line_id<first_match))
    selected=request.args.get('selected',type=int) if page_key=='page' else None
    if selected and 0<selected<=9223372036854775807:
        before=source.c.header<selected if request.args.get('sort')=='oldest' else source.c.header>selected
        counts=counts.add_columns(func.count().filter(before),func.bool_or(source.c.header==selected))
    totals=db.session.execute(counts).one()
    count=totals[0]
    initial=1+totals[1]//size if first_match is not None else 1
    # Keep the selected card in view if another user adds an order.
    requested=1+totals[1]//size if len(totals)==3 and totals[2] else request.args.get(page_key,initial,type=int)
    number=min(max(1,requested),max(1,(count+size-1)//size))
    rows=db.session.execute(stmt.limit(size).offset((number-1)*size))
    return Page(list(rows.scalars() if scalars else rows.mappings()),number,size,count)


def _url(**changes):
    args=request.args.to_dict()
    args.pop('_ff_window',None)
    for key,value in changes.items():
        if value is None:args.pop(key,None)
        else:args[key]=value
    return url_for(request.endpoint,**args)


def _sales_scope():
    return (select(Work).join(SalesLink,SalesLink.po_id==Work.po_id)
        .join(OperationsOrderLine,OperationsOrderLine.id==Work.sales_line_id)
        .where(OperationsOrderLine.operations_order_id==SalesLink.sales_order_id,
               Work.confirmed>0,work_scope()))


def _matches(sales,queue,exclude=None):
    if not sales:
        return filtered(queue,exclude=exclude).order_by(None)
    q=_sales_scope()
    args=request.args
    for name,column in [('po_id',SalesLink.sales_order_id),('work_id',Work.id),
                        ('line_id',Work.line_id),('item_id',Work.item_id)]:
        if name!=exclude and args.get(name,type=int):
            q=q.where(column==args.get(name,type=int))
    if exclude!='status':
        condition={'open':OperationsOrderLine.remaining>0,
                   'booked':OperationsOrderLine.remaining==0,
                   'shortage':Work.material_status.in_(('SHORTAGE','PARTIAL','INCOMING')),
                   'review':Work.status=='PROPOSED'}.get(args.get('status'))
        if condition is not None:q=q.where(condition)
    term=args.get('q','').strip()[:120]
    if term:
        q=(q.join(Item,Item.id==Work.item_id).outerjoin(Child,Child.id==Work.child_id)
           .join(OperationsOrder,OperationsOrder.id==SalesLink.sales_order_id)
           .join(LifeCustomerOrder,LifeCustomerOrder.purchase_order_id==Work.po_id)
           .join(LifeCustomer,LifeCustomer.id==LifeCustomerOrder.customer_id)
           .where(or_(*(col.icontains(term,autoescape=True) for col in
               (Item.item_name,Item.item_code,Work.item_line_reference,OperationsOrder.external_po_number,
                OperationsOrder.operations_ref,LifeCustomerOrder.customer_order_reference,LifeCustomer.name)))))
    return q


def _cards(sales,queue):
    q=_matches(sales,queue)
    key=SalesLink.sales_order_id if sales else Work.po_id
    matches=q.with_only_columns(key.label('header'),Work.po_id.label('source'),literal(False).label('legacy'),maintain_column_froms=True)
    if not sales:
        from .request_queue import legacy_requests
        previous=legacy_requests(queue).with_only_columns(PO.id.label('header'),PO.id.label('source'),
            literal(True).label('legacy'),maintain_column_froms=True)
        ids=union_all(matches.distinct(),previous).subquery()
    else:ids=matches.distinct().subquery()
    base=(select(ids.c.header,ids.c.source,ids.c.legacy,LifeCustomerOrder.customer_order_reference.label('customer_ref'),
                LifeCustomer.name.label('customer'),PO.po_ref.label('reference'),PO.planned_etd.label('requested'))
        .select_from(ids).join(PO,PO.id==ids.c.source)
        .join(LifeCustomerOrder,LifeCustomerOrder.purchase_order_id==ids.c.source)
        .join(LifeCustomer,LifeCustomer.id==LifeCustomerOrder.customer_id))
    if sales:
        base=base.join(OperationsOrder,OperationsOrder.id==ids.c.header).add_columns(
            OperationsOrder.operations_ref.label('internal_ref'))
    return _window(base.order_by(ids.c.header if request.args.get('sort')=='oldest' else ids.c.header.desc()),'page','size')


def _legacy_references(ids):
    # Pre-Flow historical requests contain no Work. The legacy scope admits
    # only parents with every issued line authorized. Use the same original
    # signed source ordering as intake, independent of sorting or pagination.
    from .bridge import SourceLine
    from .orders import original_order
    lines = defaultdict(list)
    for row in db.session.execute(select(POL.id, POL.purchase_order_id, POL.added_version,
            POL.line_number, PO.po_ref, SourceLine.source_line_id)
            .join(PO, PO.id == POL.purchase_order_id)
            .outerjoin(SourceLine, SourceLine.po_line_id == POL.id)
            .where(PO.id.in_(ids), POL.added_version <= PO.issued_version).order_by(POL.id)):
        lines[row.purchase_order_id].append(row)
    return {pid: {line.id: f'{line.po_ref}-{seq}' for seq,line in enumerate(
        sorted(rows, key=lambda line: original_order(line, line.source_line_id)), 1)}
        for pid,rows in lines.items()}


def _summary(sales,queue,ids,legacy_ids=()):
    # Aggregate all authorized lines for the visible parent IDs, including lines
    # outside the preview window. Search determines parents, not their balances.
    if not ids:return {}
    stmt=_sales_scope() if sales else select(Work).where(work_scope())
    if not sales and queue=='requests':stmt=stmt.where(Work.status.in_(('PENDING','SETUP','PROPOSED')))
    from sqlalchemy.dialects.postgresql import aggregate_order_by
    cols=[Work.po_id,func.array_agg(aggregate_order_by(Work.item_line_reference,Work.item_sequence)).label('refs'),
          func.count().label('count'),func.min(Work.due_date).label('due'),
          func.count(func.distinct(effective_work_line())).label('teams'),func.min(ProductionLine.name).label('team'),
          func.bool_or(Work.status=='SETUP').label('setup'),func.bool_or(Work.status=='PROPOSED').label('review'),
          func.bool_or(Work.status=='PENDING').label('pending'),func.bool_or(Work.produced>0).label('started'),
          func.bool_and(Work.produced>=Work.confirmed).label('produced'),
          func.bool_or(Work.material_status.in_(('PARTIAL','SHORTAGE','INCOMING'))).label('shortage')]
    if sales:
        good=(select(Ack.purchase_order_line_id,func.sum(Ack.good).label('qty'))
            .where(Ack.purchase_order_id.in_(ids)).group_by(Ack.purchase_order_line_id).subquery())
        stmt=stmt.outerjoin(good,good.c.purchase_order_line_id==Work.po_line_id)
        cols.extend([func.bool_and(func.coalesce(good.c.qty,0)>=Work.confirmed).label('received'),
                     func.bool_or(OperationsOrderLine.booked>0).label('booked'),
                     func.bool_or(OperationsOrderLine.delivered>0).label('dispatched')])
    q=(stmt.outerjoin(ProductionLine,ProductionLine.id==effective_work_line()).where(Work.po_id.in_(ids))
        .with_only_columns(*cols,maintain_column_froms=True).group_by(Work.po_id))
    result={}
    for row in db.session.execute(q).mappings():
        status=tr('Setup required','الإعداد مطلوب') if row.setup else (
            tr('Review','مراجعة') if row.pending else tr('With Healthcare','لدى الرعاية الصحية') if row.review else tr('History','السجل'))
        if sales:
            if row.review:status=tr('Revision pending','بانتظار التعديل')
            elif row.received:status=tr('Received','تم الاستلام')
            elif row.dispatched:status=tr('Delivery','التسليم')
            elif row.produced:status=tr('Produced','تم الإنتاج')
            elif row.started or row.booked:status=tr('In progress','قيد التنفيذ')
            elif row.shortage:status=tr('Materials needed','مواد مطلوبة')
            else:status=tr('Confirmed','مؤكد')
        result[row.po_id]={**row, "refs":tuple(dict.fromkeys(row.refs)), "status":status}
    if legacy_ids:
        from ..factory.queries import order_summaries
        legacy_refs=_legacy_references(legacy_ids)
        for po_id,values in order_summaries(current_user,legacy_ids).items():
            mapping=legacy_refs.get(po_id,{})
            result[po_id]=dict(refs=tuple(mapping.values()),mapping=mapping,status=values.get('current_status_label') or tr('Review','مراجعة'),
                count=values.get('item_count',0),due=values.get('earliest_eta'),teams=0,team=None,
                shortage=bool(values.get('shortfall_lines')),legacy=True)
    return result


def _cycle(pid):
    # Each source is reduced to work ID first, avoiding any schedule × batch
    # multiplication. Totals remain separate for different order units.
    scope=_sales_scope().where(Work.po_id==pid).with_only_columns(
        Work.id,Work.item_id,Work.po_line_id,Work.confirmed,maintain_column_froms=True).cte('authorized_lines')
    a=BatchAllocation
    lots=(select(a.work_id,func.sum(a.produced_qty-a.released_qty-a.rejected_qty).label('quarantine'),
                 func.sum(a.released_qty-a.dispatched_qty).label('released'),func.sum(a.dispatched_qty).label('sent'))
          .join(Batch,Batch.id==a.batch_id).where(a.work_id.in_(select(scope.c.id)),Batch.status=='COMPLETED',~Batch.is_run)
          .group_by(a.work_id).subquery())
    o=ProductionOrder
    remaining=o.qty-o.produced_qty-o.loss_qty
    orders=(select(o.work_id,func.sum(case((o.status=='PENDING',remaining),else_=0)).label('pending'),
                   func.sum(case((o.status=='RUNNING',remaining),else_=0)).label('running'))
            .where(o.work_id.in_(select(scope.c.id)),o.status.in_(['PENDING','RUNNING'])).group_by(o.work_id).subquery())
    ack=(select(Ack.purchase_order_line_id,func.sum(Ack.received).label('received')).where(Ack.purchase_order_id==pid,
                Ack.purchase_order_line_id.in_(select(scope.c.po_line_id))).group_by(Ack.purchase_order_line_id).subquery())
    def total(c):return func.sum(func.coalesce(c,0))
    query=(select(MeasurementUnit,func.sum(scope.c.confirmed),total(orders.c.pending),total(orders.c.running),
                 total(lots.c.quarantine),total(lots.c.released),total(lots.c.sent),total(ack.c.received))
        .select_from(scope).join(Item,Item.id==scope.c.item_id).outerjoin(MeasurementUnit,MeasurementUnit.id==Item.uom_id)
        .outerjoin(orders,orders.c.work_id==scope.c.id).outerjoin(lots,lots.c.work_id==scope.c.id)
        .outerjoin(ack,ack.c.purchase_order_line_id==scope.c.po_line_id).group_by(MeasurementUnit.id).order_by(MeasurementUnit.id))
    return [dict(unit=row[0].display if row[0] else '—',values=[int(i) for i in row[1:8]])
            for row in db.session.execute(query)]


def _sales_rows(rows):
    from .customer_progress import details
    from .planning_models import Slot,SlotPart
    ids=[w.id for w in rows]
    if not ids:return {}
    schedules=defaultdict(list)
    for s in db.session.scalars(select(Schedule).where(Schedule.work_id.in_(ids),
                Schedule.status=='APPROVED').order_by(Schedule.due_date,Schedule.id)):
        schedules[s.work_id].append(s)
    execution,progress,batches,unknown=details(ids)
    from .shipping import available_by_work
    available_dispatch=available_by_work([wid for wid in ids if len(schedules[wid])==1 and
        execution[wid]['released']>execution[wid]['ready']+execution[wid]['dispatched']])
    legacy=set(db.session.scalars(select(BatchAllocation.work_id).where(
        BatchAllocation.work_id.in_(ids),BatchAllocation.schedule_id.is_(None)).distinct()))
    legacy.update(db.session.scalars(select(SlotPart.work_id).join(Slot).where(SlotPart.work_id.in_(ids),
        Slot.status.in_(['CONFIRMED','RUNNING']),~exists(select(ProductionOrder.id).where(ProductionOrder.slot_id==Slot.id)))))
    line_totals={wid:(int(added),int(left)) for wid,added,left in db.session.execute(
        select(Work.id,OperationsOrderLine.booked,OperationsOrderLine.remaining)
        .join(OperationsOrderLine,OperationsOrderLine.id==Work.sales_line_id).where(Work.id.in_(ids)))}
    from .material_models import Requirement
    materials=defaultdict(list)
    for req,per_piece in db.session.execute(select(Requirement,BomEntry.qty)
        .join(Work,Work.id==Requirement.work_id)
        .join(BomEntry,db.and_(BomEntry.bom_id==Work.bom_id,BomEntry.material_id==Requirement.material_id))
        .where(Requirement.work_id.in_(ids),Requirement.bom_id==Work.bom_id)
        .options(joinedload(Requirement.material).joinedload(Item.uom)).order_by(Requirement.id)):
        materials[req.work_id].append((req,per_piece))
    results={}
    for w in rows:
        used,left=line_totals[w.id]
        result=results[w.id]=dict(added=used,remaining=left,coverage=min(left,w.can_produce),
            schedules=[],batches=batches[w.id],legacy=w.id in legacy)
        # Distribute the one planning allowance chronologically. A second
        # schedule cannot claim the whole line's eligible raw stock again.
        allowance={r.id:r.allocated for r,_ in materials[w.id]}
        available=result['coverage']
        for s in schedules[w.id]:
            added=int(progress[s.id]['booked'])
            due=max(0,s.qty-added)
            covered=min(due,available)
            available-=covered
            needs=[]
            with localcontext() as ctx:
                ctx.prec=64
                for r,qty in materials[w.id]:
                    required=qty*w.pieces_per_unit*due
                    eligible=min(required,allowance[r.id])
                    allowance[r.id]-=eligible
                    needs.append(dict(id=r.id,name=r.material.item_name,code=r.material.item_code,
                        unit=r.material.uom_display,required=required,available=eligible,shortage=required-eligible))
            stages=dict(progress[s.id])
            stages['available_dispatch']=available_dispatch.get(w.id,0) if len(schedules[w.id])==1 else None
            if w.id in unknown:stages['received']=None
            result['schedules'].append(dict(id=s.id,qty=s.qty,date=s.due_date,added=added,remaining=due,
                coverage=covered,materials=needs,progress=stages))
    return results


def _number(value):
    text=format(value,'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def order_workspace(sales=False,queue='requests'):
    from .material_refresh import refresh_view
    # A lightweight affected-material clock query is all an unchanged view
    # performs. Exclude derived shortage/status filters until demand is current.
    refresh_view(_matches(sales,queue,exclude='status').with_only_columns(
        Work.id,maintain_column_froms=True))
    cards=_cards(sales,queue)
    selected=request.args.get('selected',type=int)
    active=next((r for r in cards.items if r.header==selected),cards.items[0] if cards.items else None)
    summaries=_summary(sales,queue,[r.source for r in cards.items],[r.source for r in cards.items if r.legacy])
    # Filter options come from visible matches only. Omit the current line
    # filter itself so users can change it without first clearing the form.
    line_ids=_matches(sales,queue,exclude='line_id').with_only_columns(effective_work_line(),maintain_column_froms=True)
    if not sales:
        from .request_queue import legacy_requests
        from .master_models import FactoryItem
        previous=legacy_requests(queue,exclude='line_id').with_only_columns(PO.id,maintain_column_froms=True)
        old_lines=select(FactoryItem.line_id).join(POL,POL.item_id==FactoryItem.item_id).where(
            POL.purchase_order_id.in_(previous)).distinct()
        line_ids=union_all(line_ids,old_lines)
    lines=db.session.execute(select(ProductionLine.id,ProductionLine.name).where(
        ProductionLine.id.in_(line_ids)).order_by(ProductionLine.name)).all()
    rows=Page([],1,10,0)
    cycle=[]
    review={}
    legacy_rows=[]
    legacy_prepare=False
    # Only master-data editors receive this non-identifying setup warning. No
    # parent reference, item, quantity or count leaks to unassigned operators.
    setup_required=False
    if not sales and unscoped_master():
        configured=effective_work_line()
        setup_required=bool(db.session.scalar(select(exists(select(Work.id).where(
            Work.status=='SETUP',Work.po_id.in_(po_scope()),or_(configured.is_(None),
                ~configured.in_(select(ProductionLine.id).where(ProductionLine.active))))))))
    if active and active.legacy:
        from ..factory.queries import line_statement,line_payloads
        from ..factory.routing import authorized_factory_po
        po=authorized_factory_po(current_user,active.source)
        from .request_queue import can_route_unanswered
        legacy_prepare=can('orders',True) and can_route_unanswered(active.source)
        query=line_statement(current_user,active.source)
        rows=_window(query,'item_page','item_size',scalars=True)
        legacy_rows=line_payloads(current_user,po,rows.items)
    elif active:
        query=_sales_scope() if sales else select(Work).where(work_scope())
        if not sales and queue=='requests':query=query.where(Work.status.in_(('SETUP','PROPOSED','PENDING')))
        query=query.where(Work.po_id==active.source)
        if sales:query=query.where(SalesLink.sales_order_id==active.header)
        # Locate a deep-linked line within the authorized, unfiltered PO. The
        # rank is counted along with the item total, without loading all IDs.
        first_match=None
        if 'item_page' not in request.args and any(request.args.get(k) for k in
                ('q','work_id','item_id','line_id','child_id','status','risk')):
            first_match=(_matches(sales,queue).where(Work.po_id==active.source)
                .with_only_columns(func.min(Work.po_line_id),maintain_column_froms=True)
                .order_by(None).correlate(None).scalar_subquery())
        rows=_window(query.options(*_options(),joinedload(Work.po).joinedload(PO.supplier_response),
            joinedload(Work.po).joinedload(PO.life_customer_order).joinedload(LifeCustomerOrder.customer))
            .order_by(Work.po_line_id),'item_page','item_size',scalars=True,first_match=first_match)
        if sales:
            cycle=_cycle(active.source)
            review=_sales_rows(rows.items)
        else:review=ff_review(rows.items)
    line_receipts={}
    if active and not active.legacy and rows.items:
        line_receipts={line_id:int(total) for line_id,total in db.session.execute(
            select(Ack.purchase_order_line_id,func.sum(Ack.received))
            .where(Ack.purchase_order_id==active.source,
                   Ack.purchase_order_line_id.in_([w.po_line_id for w in rows.items]))
            .group_by(Ack.purchase_order_line_id))}
    layout=getattr(profile(),'layout',None) or {}
    fields=layout.get('sales_cards' if sales else 'cards',['customer','code'])
    name='flow/sales.html' if sales else 'flow/orders.html'
    if request.args.get('_ff_window')=='orders' and request.headers.get('X-Requested-With')=='XMLHttpRequest':name='flow/_po_window.html'
    # Operations also serves the older manual order list. Its generic card,
    # sort and filter installers must never mount over this scoped PO window.
    return render_template(name,**view_context(),card_fields=fields,format_amount=_number,line_receipts=line_receipts,
        side_card_configuration=None,queue_sort_config=None,module_section_configuration=None,
        compact_module_navigation=None,
        title=tr('Sales Orders','أوامر البيع') if sales else tr('Review PO Request','مراجعة طلب الشراء'),
        sales=sales,queue=queue,cards=cards,rows=rows,active=active,summaries=summaries,
        review=review,cycle=cycle,lines=lines,link=_url,endpoint=request.endpoint,legacy_rows=legacy_rows,legacy_prepare=legacy_prepare,
        setup_required=setup_required,
        other_sales=sales and module_permissions(current_user,'operations_order_tracking').view)

