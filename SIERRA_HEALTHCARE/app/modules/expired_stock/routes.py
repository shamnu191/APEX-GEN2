from io import BytesIO
from math import ceil
from flask import Blueprint,render_template,request,jsonify,send_file,abort
from flask_login import current_user,login_required
from sqlalchemy import String,cast,select,func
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
    if request.endpoint != 'expired_stock.upload_inventory' and request.content_length and request.content_length>2*1024*1024:abort(413)
@bp.after_request
def private(r):r.headers['Cache-Control']='private, no-store';return r

def location_rows(rid):
    result=[]
    for row in queries.locations(rid):
        result.append({'id':str(row.allocation_id),'warehouse':row.warehouse_code or '—','location':format_location_display(row.warehouse_code,row.rack,row.level,location_kind=row.location_kind,aisle_name=row.aisle_name),'physical':int(row.remaining_qty),'held':int(row.held_stock_qty),'allocated':int(row.allocated_qty),'manual':row.manual,'classification':'Marked expired' if row.manual else ('Held Stock' if row.held_stock_qty else 'Expired Stock')})
    return result

@bp.get('/')
def index():
    if request.args.get('_facets')=='1':
        from SIERRA_HEALTHCARE.app.core.facets import Facet,render_facets
        return render_facets(lambda args:queries.lots(args,include_held=False),{
            'warehouse_id':Facet(query=lambda args:select(cast(Warehouse.id,String).label('value'),Warehouse.warehouse_code.label('label')))})
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    filters=request.args.to_dict();stmt=queries.lots(filters,include_held=False);all_rows=queries.lots(filters,status=False,include_held=False).order_by(None).subquery()
    counts=db.session.execute(select(func.count(),func.count().filter(all_rows.c.physical_qty>0),func.count().filter(all_rows.c.physical_qty==0)).select_from(all_rows)).one()
    total=int(counts[{'pending':1,'cleared':2}.get(filters.get('status'),0)])
    pages=max(1,ceil(total/per_page));page=min(pages,max(1,request.args.get('page',1,type=int) or 1))
    ids=list(db.session.scalars(stmt.with_only_columns(InventoryReceipt.id,maintain_column_froms=True).limit(per_page).offset((page-1)*per_page)))
    rows=[dict(r) for r in db.session.execute(queries.lots(filters,receipt_ids=ids)).mappings()] if ids else []
    selected_warehouse=request.args.get('warehouse_id',type=int)
    return render_template('expired_stock/index.html',can_import=module_permissions(current_user,'inventory').edit,rows=rows,filters=filters,counts=counts,page=page,pages=pages,total=total,warehouses=db.session.scalars(select(Warehouse).where(Warehouse.id==selected_warehouse)) if selected_warehouse else [],can_clear=module_permissions(current_user,'inventory_expired_clearance').edit)

@bp.get('/<int:receipt_id>')
def details(receipt_id):
    row=db.session.execute(queries.lots({},status=False,receipt_ids=[receipt_id]).where(InventoryReceipt.id==receipt_id)).mappings().first()
    if row is None:abort(404)
    from SIERRA_HEALTHCARE.app.core.models import User
    history=list(db.session.execute(select(StockActivity,User.username).outerjoin(User,User.id==StockActivity.performed_by).where(StockActivity.inventory_receipt_id==receipt_id,StockActivity.activity_type=='EXPIRED_CLEARANCE').order_by(StockActivity.id.desc())))
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHoldingLine,WarehouseStockHolding,WarehouseStockHoldingPosition
    holds=db.session.execute(select(WarehouseStockHolding.id,WarehouseStockHolding.display_reference.label("holding_ref")).join(WarehouseStockHoldingLine,WarehouseStockHoldingLine.holding_id==WarehouseStockHolding.id).where(WarehouseStockHoldingLine.inventory_receipt_id==receipt_id).distinct()).all()
    return render_template('expired_stock/detail.html',row=row,locations=location_rows(receipt_id),history=history,holds=holds,can_clear=module_permissions(current_user,'inventory_expired_clearance').edit)

@bp.post('/<int:receipt_id>/clear')
def clear(receipt_id):return commit_result(services.clear_expired_stock(current_user,receipt_id,body()))

@bp.get('/<int:receipt_id>/locations')
def location_details(receipt_id):
    if db.session.execute(queries.lots({},status=False,receipt_ids=[receipt_id],include_held=False)).first() is None:abort(404)
    return render_template('expired_stock/_locations.html',receipt_id=receipt_id,locations=location_rows(receipt_id))

@bp.get('/export.xlsx')
def export():
    from SIERRA_HEALTHCARE.app.core.models import User
    filters=dict(request.args)
    def stock_rows():
        parent_result=db.session.execute(queries.lots(filters,include_held=False).execution_options(stream_results=True)).mappings()
        for batch in parent_result.partitions(200):
            parents={row.id:row for row in batch}
            for loc in queries.locations(receipt_ids=list(parents)):
                row=parents[loc.receipt_id]
                label=format_location_display(loc.warehouse_code,loc.rack,loc.level,location_kind=loc.location_kind,aisle_name=loc.aisle_name)
                yield (row.inventory_ref,row.item_name,row.item_code,row.nupco_code,row.batch,row.mfg_date,row.exp_date,
                    loc.warehouse_code or '—',label,int(loc.remaining_qty),int(loc.held_stock_qty),
                    'Pending to Clear' if row.physical_qty else 'Cleared from Warehouse',str(row.id))
    def history_rows():
        members=queries.lots(filters,include_held=False).order_by(None).subquery('expired_export_members')
        statement=(select(StockActivity,User.username,members.c.inventory_ref,members.c.batch)
            .join(members,members.c.id==StockActivity.inventory_receipt_id)
            .outerjoin(User,User.id==StockActivity.performed_by)
            .where(StockActivity.activity_type=='EXPIRED_CLEARANCE')
            .order_by(members.c.exp_date,members.c.id,StockActivity.id))
        for activity,name,reference,batch in db.session.execute(statement.execution_options(stream_results=True)).yield_per(200):
            yield (reference,batch,activity.activity_ref,activity.created_at.isoformat(),name or 'System',activity.quantity_out,activity.reason,str(activity.inventory_receipt_id))
    rows=stock_rows();history=history_rows()
    content=xlsx_multi_sheet_response_bytes([{'name':'Expired Stock','headers':['Inventory Lot','Item','Item Code','NUPCO Code','Batch','MFG','EXP','Warehouse','Location','Physical Quantity','Held Stock','Clearance Status','Inventory Record ID'],'rows':rows},{'name':'Clearance History','headers':['Inventory Lot','Batch','Movement Reference','Cleared At','Cleared By','Quantity','Remarks','Inventory Record ID'],'rows':history}],report_name='Expired Stock',filters=dict(request.args))
    return send_file(content,as_attachment=True,download_name='Expired_Stock.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

# The same Inventory endpoints retain their edit/view decorators and form
# checks. This blueprint also authorizes Expired Stock on every request.
from ..inventory import routes as _inventory
for _path, _view, _methods in (
    ("/template.xlsx", _inventory.download_template, ["GET"]),
    ("/upload", _inventory.upload_inventory, ["GET", "POST"]),
    ("/upload/preview/<token>", _inventory.upload_preview, ["GET"]),
    ("/upload/preview/<token>/groups/<int:group_id>/locations", _inventory.upload_preview_locations, ["GET"]),
    ("/upload/confirm", _inventory.confirm_upload, ["POST"]),
):
    bp.add_url_rule(_path, view_func=_view, methods=_methods)

from . import classify

@bp.get('/add')
def add():
    classify.permission(current_user)
    return render_template('expired_stock/add.html')

@bp.get('/positions')
def positions():
    return jsonify(ok=True,**classify.search(current_user,request.args))

@bp.post('/review')
def review():
    return jsonify(ok=True,**classify.preview(current_user,body()))

@bp.post('/classify')
def classify_selected():
    from flask import url_for
    result=classify.confirm(current_user,body())
    return commit_result({**result,'url':url_for('expired_stock.index',status='pending')})

