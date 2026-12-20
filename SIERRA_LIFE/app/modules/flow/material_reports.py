"""Stream exact filtered supervisor reports using the same ID sets as each list."""
from decimal import Decimal
from tempfile import SpooledTemporaryFile
from flask import send_file, request
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select, func, and_, case
from ...extensions import db
from ...independent.models import LifeCustomerOrder
from ..items.models import MeasurementUnit
from ..procurement.models import SupplierResponseLine as Response
from ..suppliers.models import Supplier
from .common import require
from .materials import (today, Requirement, MaterialUsage, RawLot, RawRequest,
    Coverage, PO, Line, Work, Item, Receipt, Position)
from .master_models import ProductionLine, Bom
from .models import Child
from .production_models import Batch

def _order(column):
    return column.asc() if request.args.get('sort')=='oldest' else column.desc()

def _book(title,headers,query):
    wb=Workbook(write_only=True)
    out=SpooledTemporaryFile(max_size=4*1024*1024)
    headers=headers.split('|')
    def start(index):
        ws=wb.create_sheet(title+(' '+str(index) if index>1 else ''))
        ws.sheet_view.rightToLeft=False
        ws.freeze_panes='C2'
        for i,label in enumerate(headers,1):
            ws.column_dimensions[get_column_letter(i)].width=max(15,min(len(label)+6,36))
        row=[]
        for h in headers:
            c=WriteOnlyCell(ws,h)
            c.font=Font(bold=True,color='FFFFFF')
            c.fill=PatternFill('solid',fgColor='006D68')
            row.append(c)
        ws.append(row)
        return ws
    ws=start(1)
    try:
        rows=db.session.execute(query.execution_options(yield_per=500))
        for n,values in enumerate(rows):
            if n and n%1000000==0:
                ws=start(1+n//1000000)
            cells=[]
            for h,value in zip(headers,values,strict=True):
                if value is not None and h.endswith(' ID'):
                    value=str(value)
                if isinstance(value,Decimal) and len(value.normalize().as_tuple().digits)>15:
                    value=format(value,'f')
                if isinstance(value,int) and abs(value)>=10**15:
                    value=str(value)
                if isinstance(value,str):
                    cell=WriteOnlyCell(ws,ILLEGAL_CHARACTERS_RE.sub('',value)[:32760])
                    cell.data_type='s'
                    cells.append(cell)
                else:
                    cells.append(value)
            ws.append(cells)
        wb.save(out)
        out.seek(0)
        result=send_file(out,download_name='Life_'+title.replace(' ','_')+'_'+str(today())+'.xlsx',
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',as_attachment=True)
        result.headers['Cache-Control']='private, no-store'
        return result
    except Exception:
        out.close()
        raise

def need_report(stmt):
    require(('materials','reports','planner'))
    r=Requirement
    ids=stmt.with_only_columns(r.id)
    q=(select(r.id,r.work_id,LifeCustomerOrder.customer_order_reference,Child.reference,Line.line_number,
            ProductionLine.name,Bom.version,r.material_id,Item.item_code,Item.item_name,MeasurementUnit.display_label,
            r.required,r.allocated,r.shortage,r.incoming,r.purchase,r.state,r.due_date,r.arrival,
            r.supplier_id,Supplier.name,r.customer_id,r.promised_qty,r.promised_date,r.owner_id,r.notes)
        .select_from(r).join(Work,Work.id==r.work_id).join(Child,Child.id==Work.child_id)
        .join(LifeCustomerOrder,LifeCustomerOrder.purchase_order_id==Work.po_id)
        .join(Line,Line.id==Work.po_line_id).join(ProductionLine,ProductionLine.id==Work.line_id)
        .join(Item,Item.id==r.material_id).join(Bom,Bom.id==r.bom_id)
        .outerjoin(MeasurementUnit,MeasurementUnit.id==Item.uom_id)
        .outerjoin(Supplier,Supplier.id==r.supplier_id).where(r.id.in_(ids)).order_by(_order(Requirement.id)))
    return _book('Material requirements',
        'Requirement ID|Work ID|Customer PO|Child order|PO line|Line|BOM version|Material ID|Code|Material name|Unit|Required|Allocated|Shortage|Covered incoming|Additional purchase|Readiness|Due|Expected arrival|Supplier ID|Supplier|Customer ID|Other promised supply|Promised arrival|Owner ID|Notes',q)

def supply_report(stmt):
    require(('procurement','materials','reports'))
    ids=stmt.with_only_columns(Line.id).order_by(None).cte('report_supply')
    totals=(select(Receipt.purchase_order_line_id,func.sum(Receipt.received_qty).label('qty'))
        .where(Receipt.purchase_order_line_id.in_(select(ids.c.id))).group_by(Receipt.purchase_order_line_id).subquery())
    received=func.coalesce(totals.c.qty,0)
    q=(select(PO.id,PO.po_ref,PO.status,PO.supplier_id,PO.supplier_name_snapshot,Line.id,Line.line_number,
            Item.item_code,Item.item_name,MeasurementUnit.display_label,Line.ordered_qty,Response.approved_qty,
            Response.eta,received,func.coalesce(Response.approved_qty,Line.ordered_qty)-received,RawRequest.surplus)
        .select_from(Line).join(PO,PO.id==Line.purchase_order_id).join(Item,Item.id==Line.item_id)
        .outerjoin(MeasurementUnit,MeasurementUnit.id==Item.uom_id).outerjoin(RawRequest,RawRequest.po_line_id==Line.id)
        .outerjoin(totals,totals.c.purchase_order_line_id==Line.id)
        .outerjoin(Response,and_(Response.purchase_order_line_id==Line.id,Response.response_recorded))
        .where(Line.id.in_(select(ids.c.id))).order_by(_order(Line.id)))
    return _book('Incoming materials',
        'PO ID|Purchase order|Status|Supplier ID|Supplier|PO line ID|Line|Code|Material name|Unit|Ordered|Confirmed|Expected arrival|Received|Outstanding|Review surplus',q)

def usage_rows():
    """The register and streaming workbook share exactly the same material issues."""
    from sqlalchemy import cast, literal, or_, String
    from .common import scope, work_scope
    from .direct_models import DirectOrder, DirectUsage
    from .material_routes import _arg

    def source(u, direct):
        label = 'PRD-D' + cast(DirectOrder.id, String) + ' · Direct Production' if direct else Child.reference
        usage_key = ('D' + cast(u.id, String)) if direct else cast(u.id,String)
        q = (select(usage_key.label('key'), u.batch_id, Batch.batch_number, Batch.mfg_date, Batch.exp_date,
            (literal(None) if direct else u.work_id).label('work_id'), label.label('reference'),
            (literal(None) if direct else LifeCustomerOrder.customer_order_reference).label('customer'),
            (literal(None) if direct else Line.line_number).label('line_number'), u.material_id, Item.item_code,
            Item.item_name, MeasurementUnit.display_label, RawLot.id.label('lot_id'), Receipt.batch,
            Receipt.inventory_ref, u.expected, u.issued, u.consumed, u.returned, u.loss,
            case((u.settled,u.consumed-u.expected),else_=None).label('variance'),
            case((u.settled,'Settled'),else_='Issued').label('state'), u.id.label('usage_id'))
            .select_from(u).join(Batch,Batch.id==u.batch_id).join(Item,Item.id==u.material_id)
            .outerjoin(MeasurementUnit,MeasurementUnit.id==Item.uom_id).join(RawLot,RawLot.id==u.lot_id)
            .join(Position,Position.id==RawLot.allocation_id).join(Receipt,Receipt.id==Position.receipt_id))
        if direct:
            q=q.join(DirectOrder,DirectOrder.run_batch_id==u.batch_id).where(scope(DirectOrder.line_id))
        else:
            q=(q.join(Work,Work.id==u.work_id).join(Child,Child.id==Work.child_id)
                .outerjoin(LifeCustomerOrder,LifeCustomerOrder.purchase_order_id==Work.po_id)
                .join(Line,Line.id==Work.po_line_id).where(work_scope()))
        if _arg('work_id'):
            q=q.where(False if direct else u.work_id==_arg('work_id'))
        if _arg('material_id'):
            q=q.where(u.material_id==_arg('material_id'))
        if request.args.get('state')=='variance':
            q=q.where(u.settled,or_(u.expected!=u.consumed,u.loss>0))
        elif request.args.get('state')=='issued':
            q=q.where(~u.settled)
        elif request.args.get('state')=='settled':
            q=q.where(u.settled)
        term=request.args.get('q','').strip()[:150]
        if term:
            q=q.where(or_(*(c.icontains(term,autoescape=True) for c in
                 (label,Batch.batch_number,Item.item_code,Item.item_name,Receipt.batch,Receipt.inventory_ref))))
        return q
    return source(MaterialUsage, False).union_all(source(DirectUsage, True)).subquery('production_issues')


def usage_report(rows):
    require(('materials','planner','reports','production','quality'))
    q=select(*list(rows.c)[:-1]).order_by(_order(rows.c.usage_id), rows.c.key)
    return _book('Material usage',
        'Usage ID|Batch ID|Production batch|MFG|EXP|Work ID|Child order|Customer PO|PO line|Material ID|Code|Material name|Unit|Lot ID|Source lot|Receipt|Expected|Issued|Consumed|Returned|Loss|Variance|State',q)
