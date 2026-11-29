from io import BytesIO
from math import ceil
from flask import Blueprint,render_template,request,jsonify,send_file,abort
from flask_login import current_user,login_required
from sqlalchemy import select,func
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.core.workflow_http import body,commit_result,install_errors
from SIERRA_HEALTHCARE.app.core.excel import xlsx_multi_sheet_response_bytes
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt,StockActivity
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from . import queries,services
bp=Blueprint('expired_stock',__name__,url_prefix='/inventory/expired-stock',template_folder='templates')
install_errors(bp)
@bp.before_request
@login_required
def access():
    authorize(current_user,'inventory_expired_stock')
    if request.content_length and request.content_length>2*1024*1024:abort(413)
@bp.after_request
def private(r):r.headers['Cache-Control']='private, no-store';return r

def location_rows(rid):
    result=[]
    for row in queries.locations(rid):
        result.append({'id':str(row.allocation_id),'warehouse':row.warehouse_code or '—','location':format_location_display(row.warehouse_code,row.rack,row.level,location_kind=row.location_kind,aisle_name=row.aisle_name),'physical':int(row.remaining_qty),'held':int(row.held_stock_qty),'allocated':int(row.allocated_qty),'classification':'Held Stock' if row.held_stock_qty else 'Expired Stock'})
    return result

@bp.get('/')
def index():
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    filters=request.args.to_dict();stmt=queries.lots(filters);all_rows=queries.lots(filters,status=False).order_by(None).subquery()
    counts=db.session.execute(select(func.count(),func.count().filter(all_rows.c.physical_qty>0),func.count().filter(all_rows.c.physical_qty==0)).select_from(all_rows)).one()
    total=int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())))
    pages=max(1,ceil(total/per_page));page=min(pages,max(1,request.args.get('page',1,type=int) or 1))
    rows=[dict(r) for r in db.session.execute(stmt.limit(per_page).offset((page-1)*per_page)).mappings()]
    for row in rows:row['locations']=location_rows(row['id'])
    return render_template('expired_stock/index.html',rows=rows,filters=filters,counts=counts,page=page,pages=pages,total=total,warehouses=db.session.scalars(select(Warehouse).order_by(Warehouse.warehouse_code)),can_clear=module_permissions(current_user,'inventory_expired_clearance').edit)

@bp.get('/<int:receipt_id>')
def details(receipt_id):
    row=db.session.execute(queries.lots({},status=False).where(InventoryReceipt.id==receipt_id)).mappings().first()
    if row is None:abort(404)
    from SIERRA_HEALTHCARE.app.core.models import User
    history=list(db.session.execute(select(StockActivity,User.username).outerjoin(User,User.id==StockActivity.performed_by).where(StockActivity.inventory_receipt_id==receipt_id,StockActivity.activity_type=='EXPIRED_CLEARANCE').order_by(StockActivity.id.desc())))
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHoldingLine,WarehouseStockHolding,WarehouseStockHoldingPosition
    holds=db.session.execute(select(WarehouseStockHolding.id,WarehouseStockHolding.display_reference.label("holding_ref")).join(WarehouseStockHoldingLine,WarehouseStockHoldingLine.holding_id==WarehouseStockHolding.id).where(WarehouseStockHoldingLine.inventory_receipt_id==receipt_id).distinct()).all()
    return render_template('expired_stock/detail.html',row=row,locations=location_rows(receipt_id),history=history,holds=holds,can_clear=module_permissions(current_user,'inventory_expired_clearance').edit)

@bp.post('/<int:receipt_id>/clear')
def clear(receipt_id):return commit_result(services.clear_expired_stock(current_user,receipt_id,body()))

@bp.get('/export.xlsx')
def export():
    rows=[];history=[]
    for row in db.session.execute(queries.lots(request.args)).mappings():
        for loc in location_rows(row.id):rows.append((row.inventory_ref,row.item_name,row.item_code,row.nupco_code,row.batch,row.mfg_date,row.exp_date,loc['warehouse'],loc['location'],loc['physical'],loc['held'],'Pending to Clear' if row.physical_qty else 'Cleared from Warehouse',str(row.id)))
        from SIERRA_HEALTHCARE.app.core.models import User
        for a,name in db.session.execute(select(StockActivity,User.username).outerjoin(User,User.id==StockActivity.performed_by).where(StockActivity.inventory_receipt_id==row.id,StockActivity.activity_type=='EXPIRED_CLEARANCE').order_by(StockActivity.id)):
            history.append((row.inventory_ref,row.batch,a.activity_ref,a.created_at.isoformat(),name or 'System',a.quantity_out,a.reason,str(row.id)))
    content=xlsx_multi_sheet_response_bytes([{'name':'Expired Stock','headers':['Inventory Lot','Item','Item Code','NUPCO Code','Batch','MFG','EXP','Warehouse','Location','Physical Quantity','Held Stock','Clearance Status','Inventory Record ID'],'rows':rows},{'name':'Clearance History','headers':['Inventory Lot','Batch','Movement Reference','Cleared At','Cleared By','Quantity','Remarks','Inventory Record ID'],'rows':history}],report_name='Expired Stock',filters=dict(request.args))
    return send_file(content,as_attachment=True,download_name='Expired_Stock.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
