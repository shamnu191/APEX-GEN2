"""Read-only Factory reports use the same predicates for screens and streamed exports."""
from datetime import datetime
from decimal import Decimal
from tempfile import SpooledTemporaryFile
from flask import abort, jsonify, render_template, request, send_file, url_for
from sqlalchemy import String, cast, func, or_, select, case
from sqlalchemy.orm import aliased

from ...core.models import AuditEvent
from ...core.timezone import business_today, to_business_tz
from ...extensions import db
from ...independent.models import LifeCustomerOrder, LifeReceiptAcknowledgement
from ..items.models import Item
from ..procurement.models import PurchaseOrder as PO, PurchaseOrderLine as POL
from ..procurement.ready_models import ReadyToShipLine
from . import bp
from .common import can, require, scope, tr, work_scope
from .master_models import ProductionLine
from .models import Child, Schedule, Work
from .orders import lines_for_user
from .production import visible_batches
from .production_models import Batch, BatchAllocation, ProductionEvent, QualityCheck, QualityDecision
from .shipping_models import Load,LoadLine
from .shipping import progress as shipping_progress

REPORTS = {
    'orders':('Orders & outstanding','الطلبات والمتبقي'),
    'schedules':('Confirmed and proposed dates','المواعيد المؤكدة والمقترحة'),
    'batches':('Production & quarantine','الإنتاج والحجر'),
    'allocation':('Batch traceability','تتبع الدفعات'),
    'events':('Incidents and downtime','الحوادث والتوقف'),
    'checks':('Tests and evidence','الفحوصات والأدلة'),
    'release':('Quality decisions','قرارات الجودة'),
    'shipping':('Shipments & discrepancies','الشحنات والفروقات'),
    'audit':('Change history','سجل التغييرات'),
}


def query(kind):
    line=ProductionLine
    if kind in ('orders','shipping','schedules','allocation'):
        cols=[Work.id,PO.po_ref,LifeCustomerOrder.customer_order_reference,Child.reference,line.name,
            POL.line_number,Item.item_code,Item.item_name]
        headings=['ID','Factory PO','Customer PO','Child','Line','PO line','Code','Product']
        q=(select(*cols).select_from(Work).join(PO,PO.id==Work.po_id).join(LifeCustomerOrder,
            LifeCustomerOrder.purchase_order_id==PO.id).join(POL,POL.id==Work.po_line_id).join(Item,Item.id==Work.item_id)
            .outerjoin(Child,Child.id==Work.child_id).outerjoin(line,line.id==Work.line_id).where(work_scope()))
        terms=cols[1:]
        if kind=='orders':
            a=BatchAllocation
            def total(column):
                return select(func.coalesce(func.sum(column),0)).where(a.work_id==Work.id).correlate(Work).scalar_subquery()
            state=Work.status
            headings+=['Response','Ordered','Confirmed','Unconfirmed','Requested','Earliest','Materials','Can produce',
                'Produced','Quarantine','Released','Ready','Dispatched','Received','Resolved','Pending delivery','Discrepancy','Setup error']
            q=q.add_columns(state,Work.ordered,Work.confirmed,Work.ordered-Work.confirmed,PO.planned_etd,Work.due_date,
                Work.material_status,Work.can_produce,total(a.produced_qty),total(a.produced_qty-a.released_qty-a.rejected_qty),
                total(a.released_qty),total(a.ready_qty),total(a.dispatched_qty),Work.error)
            if request.args.get('late'):
                q=q.where(Work.due_date<business_today(),Work.confirmed>Work.produced)
            sort=Work.id
        elif kind=='schedules':
            state=Schedule.status
            headings+=['Schedule ID','Qty','Requested','Scheduled','Status','Revision']
            q=q.join(Schedule,Schedule.work_id==Work.id).add_columns(Schedule.id,Schedule.qty,PO.planned_etd,
                Schedule.due_date,Schedule.status,Schedule.change_id)
            sort=Schedule.id
        elif kind=='allocation':
            a=BatchAllocation
            state=Batch.status
            headings+=['Batch','BOM ID','Planned','Produced','Released','Rejected','Ready','Dispatched']
            q=q.join(a,a.work_id==Work.id).join(Batch,Batch.id==a.batch_id).where(visible_batches()).add_columns(
                Batch.batch_number,a.bom_id,a.planned_qty,a.produced_qty,a.released_qty,a.rejected_qty,a.ready_qty,a.dispatched_qty)
            terms=terms+[Batch.batch_number]
            sort=a.id
        else:
            l=LoadLine
            ack=LifeReceiptAcknowledgement
            def arrival(column):
                return select(func.coalesce(func.sum(column),0)).where(ack.dispatch_id==Load.dispatch_id,
                    ack.purchase_order_line_id==Work.po_line_id,ack.dispatch_line_id.is_not(None)).correlate(Work,Load).scalar_subquery()
            headings+=['Load ID','Approval','Planned','ETA','Destination','Qty','Dispatch ID','Received','Damage',
                       'Missing','Disputed','Rejected','Issue','Settlement','Resolution']
            state=Load.approval
            q=q.join(l,l.work_id==Work.id).join(Load,Load.id==l.load_id).join(ReadyToShipLine,
                ReadyToShipLine.id==l.ready_line_id).add_columns(Load.id,state,Load.planned,Load.eta,Load.destination,
                ReadyToShipLine.staged_qty,Load.dispatch_id,arrival(ack.received),arrival(ack.damage),
                func.greatest(l.missing,arrival(ack.accounted-ack.received)),l.disputed,l.rejected,l.issue,Load.settlement,Load.resolution)
            terms=terms+[Load.destination,Load.settlement]
            sort=l.id
    elif kind=='audit':
        a=AuditEvent
        q=select(a.id,a.created_at,a.actor_id,a.action,a.entity_type,a.entity_id,a.reference,
            a.event_metadata['reason'].astext,a.event_metadata['before'],a.event_metadata['after']).where(a.module=='FactoryFlow')
        legal=select(cast(Work.id,String)).where(work_scope())
        allowed=a.event_metadata['work_id'].astext.in_(legal)
        assigned_lines=select(cast(line.id,String)).where(scope(line.id))
        allowed=or_(allowed,db.and_(a.event_metadata['work_id'].astext.is_(None),
                                   a.event_metadata['line_id'].astext.in_(assigned_lines)))
        q=q.where(allowed)
        headings=['ID','When','Actor ID','Event','Record','Record ID','Work','Reason','Previous','New']
        terms=[a.action,a.entity_type,a.reference,a.event_metadata['reason'].astext]
        state=a.action
        sort=a.id
    else:
        from .direct_models import DirectOutput, DirectOrder
        b=Batch
        q=select(b.id,line.name,Item.item_code,Item.item_name,b.batch_number).select_from(b).join(
            line,line.id==b.line_id).join(Item,Item.id==b.item_id).where(visible_batches())
        headings=['ID','Line','Code','Product','Batch']
        terms=[line.name,Item.item_code,Item.item_name,b.batch_number]
        state=b.status
        sort=b.id
        if kind=='batches':
            headings+=['Status','Start','End','MFG','EXP','Planned','Produced','Loss','Quarantine','Hold','Released','Rejected','Estimated release']
            q=q.add_columns(b.status,b.started_at,b.completed_at,b.mfg_date,b.exp_date,b.planned_qty,b.produced_qty,b.loss_qty,
                b.produced_qty-b.released_qty-b.rejected_qty,b.held,b.released_qty,b.rejected_qty,b.expected_release_date)
        elif kind=='events':
            e=ProductionEvent
            headings+=['Event','Minutes','Notes','Operator ID','When']
            q=q.join(e,e.batch_id==b.id).add_columns(e.action,e.downtime_minutes,e.remarks,e.actor_id,e.created_at)
            state=e.action
            terms=terms+[e.action,e.remarks]
            sort=e.id
        elif kind=='checks':
            c=QualityCheck
            headings+=['Test','Status','Result','Evidence required','Document ID','Actor ID','When']
            q=q.join(c,c.batch_id==b.id).add_columns(c.name,c.status,c.result,c.evidence_required,c.document_id,c.checked_by,c.checked_at)
            terms=terms+[c.name]
            state=c.status
            sort=c.id
        elif kind=='release':
            d=QualityDecision
            headings+=['Decision ID','Released','Rejected','Remaining','Verified','Approver ID','When','Remarks']
            q=q.join(d,d.batch_id==b.id).add_columns(d.id,d.released_qty,d.rejected_qty,d.remaining_qty,d.verified,d.approver_id,d.created_at,d.remarks)
            sort=d.id
        direct_id=func.coalesce(DirectOutput.order_id,DirectOrder.id)
        reference=case((direct_id.is_not(None),'PRD-D'+cast(direct_id,String)+' · Direct Production'),
            (b.production_order_id.is_not(None),'PRD-'+cast(b.production_order_id,String)),
            (b.slot_id.is_not(None),'BATCH-'+cast(b.id,String)),else_='Opening stock')
        q=(q.outerjoin(DirectOutput,DirectOutput.batch_id==b.id)
             .outerjoin(DirectOrder,DirectOrder.run_batch_id==b.id).add_columns(reference))
        headings.append('Production reference')
        terms.append(reference)
    kw=request.args.get('q','').strip()[:160]
    if kw:
        q=q.where(or_(*(term.icontains(kw,autoescape=True) for term in terms)))
    if request.args.get('line_id',type=int) and kind!='audit':
        q=q.where(line.id==request.args.get('line_id',type=int))
    if request.args.get('status'):
        q=q.where(state==request.args['status'][:64])
    return headings,q.order_by(sort if request.args.get('sort')=='oldest' else sort.desc())


def _value(x):
    if isinstance(x,datetime):
        return to_business_tz(x).strftime('%Y-%m-%d %H:%M')
    return '' if x is None else str(x)


def _records(stmt,kind):
    # Resolve accepted missing quantities only while the signed receipt digest
    # still matches. The shipping projection handles stale settlements as issues.
    stream=db.session.execute(stmt.execution_options(yield_per=150))
    for block in stream.partitions(150):
        if kind!='orders':
            yield from block
            continue
        balances=shipping_progress([r[0] for r in block if r[-2] or r[-3]])
        for r in block:
            line=balances.get(r[0],{})
            received=line.get('received',0)
            resolved=line.get('resolved',0)
            remaining=0 if r[8] in ('REJECTED','CANCELLED') else max(r[9]-received-resolved,0)
            yield (*r[:-3],line.get('ready',0),r[-2],received,resolved,remaining,
                   bool(line.get('discrepancy')),r[-1])


def excel(headings,stmt,kind):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font,PatternFill
    book=Workbook(write_only=True)
    def sheet():
        s=book.create_sheet()
        s.freeze_panes='B2'
        for i,title in enumerate(headings):
            from openpyxl.utils import get_column_letter
            s.column_dimensions[get_column_letter(i+1)].width=34 if title in ('Product','New','Previous','Notes') else max(15,len(title)+4)
        cells=[]
        for name in headings:
            c=WriteOnlyCell(s,name)
            c.font=Font(color='FFFFFF',bold=True)
            c.fill=PatternFill('solid',fgColor='006C68')
            cells.append(c)
        s.append(cells)
        return s
    s=sheet()
    for n,row in enumerate(_records(stmt,kind),1):
        if n%1000000==0:
            s=sheet()
        cells=[]
        for col,v in zip(headings,row):
            c=WriteOnlyCell(s,_value(v)[:32767])
            c.data_type='s'
            # SUM(BIGINT) returns Decimal on PostgreSQL. Use Excel numbers
            # for exact small quantities and retain long IDs as text.
            if col not in {'Work','Revision','PO line'} and 'ID' not in col:
                if type(v)==int and len(str(abs(v)))<=15:
                    c.value=v
                elif isinstance(v,Decimal) and v.is_finite() and len(v.as_tuple().digits)<=15 and v.adjusted()<15:
                    c.value=v
            cells.append(c)
        s.append(cells)
    f=SpooledTemporaryFile(max_size=1024*1024)
    book.save(f)
    f.seek(0)
    return send_file(f,download_name='Sierra-Life-'+kind+'.xlsx',as_attachment=True,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@bp.get('/reports')
def reports():
    require('reports')
    kind=request.args.get('kind','orders')
    if kind not in REPORTS:
        abort(404)
    if request.args.get('export') == 'xlsx':
        from apex_runtime.report_filters import validate
        validate(ids=('line_id',), fields=('size','status','export'),
                 choices={'kind': tuple(REPORTS), 'sort': ('newest','oldest'), 'late': ('1',)})
        if request.args.get('action_required'):
            abort(400, description='Action Required is unavailable for this report. Reapply Search.')
    headings,stmt=query(kind)
    if kind=='orders':
        from .material_refresh import refresh_view
        refresh_view(stmt.with_only_columns(Work.id,maintain_column_froms=True))
    if request.args.get('export')=='xlsx':
        return excel(headings,stmt,kind)
    size=max(1,min(request.args.get('size',10,type=int),100))
    number=max(1,request.args.get('page',1,type=int))
    total=db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows=[[_value(value) for value in row] for row in _records(stmt.offset((number-1)*size).limit(size),kind)]
    if request.args.get('format')=='json':
        return jsonify(columns=headings,rows=rows,total=total,page=number)
    args={k:v for k,v in request.args.items() if k not in ('page','export')}
    layout_headers = [(h.lower().replace(' ', '_'), h) for h in headings]
    return render_template('flow/reports.html',headings=headings,rows=rows,lines=lines_for_user(),kind=kind,
        layout_headers=layout_headers,translations=AR,
        options=REPORTS,total=total,number=number,size=size,download=url_for('flow.reports',export='xlsx',**args))



AR={
 'ID':'المعرّف','Factory PO':'طلب المصنع','Customer PO':'طلب العميل','Child':'طلب الخط','Line':'الخط','PO line':'رقم البند',
 'Code':'الرمز','Product':'المنتج','Response':'الرد','Ordered':'المطلوب','Confirmed':'المؤكد','Unconfirmed':'غير مؤكد',
 'Requested':'التاريخ المطلوب','Earliest':'أقرب موعد','Materials':'المواد','Can produce':'يمكن إنتاجه','Produced':'المنتج فعلياً',
 'Quarantine':'الحجر','Released':'المفرج عنه','Ready':'الجاهز','Dispatched':'المرسل','Received':'المستلم','Resolved':'المسوّى',
 'Pending delivery':'المتبقي للتسليم','Setup error':'مشكلة الإعداد','Discrepancy':'فروقات','Schedule ID':'معرّف الموعد','Qty':'الكمية',
 'Scheduled':'المجدول','Status':'الحالة','Revision':'المراجعة','Batch':'الدفعة','BOM ID':'معرّف التركيبة','Planned':'المخطط',
 'Rejected':'المرفوض','Load ID':'معرّف الشحنة','Approval':'الموافقة','ETA':'الوصول المتوقع','Destination':'الوجهة','Dispatch ID':'معرّف الإرسال',
 'Damage':'التالف','Missing':'الناقص','Disputed':'المتنازع عليه','Issue':'المشكلة','Settlement':'التسوية','Resolution':'الحل',
 'When':'التاريخ والوقت','Actor ID':'معرّف المستخدم','Event':'الحدث','Record':'السجل','Record ID':'رقم السجل','Work':'أمر العمل',
 'Reason':'السبب','Previous':'السابق','New':'الجديد','Start':'البداية','End':'النهاية','MFG':'تاريخ التصنيع','EXP':'تاريخ الانتهاء',
 'Loss':'الفاقد','Hold':'حجز','Estimated release':'الإفراج المتوقع','Minutes':'دقائق','Notes':'الملاحظات','Operator ID':'معرّف المشغّل',
 'Test':'الفحص','Result':'النتيجة','Evidence required':'يتطلب إثباتاً','Document ID':'معرّف المستند','Decision ID':'معرّف القرار',
 'Remaining':'المتبقي','Verified':'تم التحقق','Approver ID':'معرّف المعتمد','Remarks':'الملاحظات'}
