from io import BytesIO
from math import ceil
from flask import Blueprint,render_template,request,jsonify,send_file,current_app,abort,url_for
from flask_login import current_user,login_required
from sqlalchemy import select,func,or_
from itsdangerous import URLSafeTimedSerializer,BadSignature
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.core.workflow_http import body,commit_result,install_errors
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.excel import xlsx_multi_sheet_response_bytes
from SIERRA_HEALTHCARE.app.core import presentation_preferences as preferences
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .models import ASNBooking,STATUSES
from . import services,excel,editor
from .access import require_action
bp=Blueprint('asn_booking',__name__,url_prefix='/operations/asn-booking',template_folder='templates');install_errors(bp)
@bp.before_request
@login_required
def access():
    authorize(current_user,'operations_asn')
    if request.content_length and request.content_length>8*1024*1024:abort(413)
@bp.errorhandler(403)
def permission_denied(error):
    db.session.rollback()
    endpoint=(request.endpoint or '').rsplit('.',1)[-1]
    action='creation' if endpoint in ('new','lookup','create') else 'upload' if endpoint in ('upload','upload_preview','upload_apply','template') else 'access'
    return jsonify(ok=False,message=f'You do not have ASN Booking {action} permission.',not_applied=True),403

@bp.after_request
def private(r):r.headers['Cache-Control']='private, no-store';return r

def rights():
    result={key:module_permissions(current_user,'asn_'+key).edit for key in ('create','upload','allocate','status','date','cancel','deliver')}
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.services import exact_transfer_allowed
    result['deliver']=result['deliver'] and exact_transfer_allowed(current_user) and module_permissions(current_user,'operations_booked_qty').edit
    result['upload']=result['upload'] and result['create']
    return result
def signer():return URLSafeTimedSerializer(current_app.secret_key,salt='asn-preview-0216')
def listing():
    stmt=services.visible_header_statement(current_user)
    if request.args.get('q'):stmt=stmt.where(ASNBooking.asn_number.ilike('%'+request.args['q']+'%'))
    if request.args.get('status'):stmt=stmt.where(ASNBooking.status==services.status_value(request.args['status']))
    return stmt.order_by(ASNBooking.id.asc() if request.args.get('order')=='oldest' else ASNBooking.id.desc())
@bp.get('/')
def index():
    stmt=listing();total=int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())))
    pages=max(1,ceil(total/10));page=min(pages,max(1,request.args.get('page',1,type=int) or 1))
    rows=[services.payload(current_user,r) for r in db.session.scalars(stmt.limit(10).offset((page-1)*10))]
    prefs=preferences.read(current_user,'cards','operations.asn_booking')
    return render_template('asn_booking/index.html',rows=rows,page=page,pages=pages,total=total,statuses=STATUSES,rights=rights(),prefs=prefs)
@bp.get('/new')
def new():
    require_action(current_user,'create')
    return render_template('asn_booking/new.html',statuses=STATUSES)
@bp.get('/lookup')
def lookup():
    require_action(current_user,'create')
    line=services.resolve_line(current_user,request.args.get('po_number'),request.args.get('line_number'))
    data=services.canonical.booking_line_payload(line)
    return jsonify(ok=True,line={'po_number':line.order.external_po_number,'line_number':line.line_number,'item':f'{line.item.item_name} - {line.item.item_code}','area':line.area,'available':data['remaining'],'id':str(line.id)})
@bp.get('/<int:asn_id>')
def detail(asn_id):
    permissions=rights()
    row=editor.view(current_user,services.get_header(current_user,asn_id),permissions)
    return render_template('asn_booking/detail.html',row=row,rights=permissions,statuses=STATUSES,page_navigation=None,warehouses=db.session.scalars(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code)))

@bp.post('/<int:asn_id>/update')
def update(asn_id):return commit_result(editor.update(current_user,asn_id,body()))

@bp.post('/<int:asn_id>/edit-sources')
def edit_sources(asn_id):return jsonify(ok=True,**editor.preview_sources(current_user,asn_id,body()))
@bp.get('/<int:asn_id>/preview')
def preview(asn_id):
    row=services.payload(current_user,services.get_header(current_user,asn_id));response=current_app.make_response(render_template('asn_booking/preview.html',row=row))
    response.headers['X-APEX-Preview-Record']='asn:'+str(asn_id);response.headers['X-APEX-Workspace']='healthcare';return response
@bp.post('/create')
def create():return commit_result(services.create_asns(current_user,body()))
@bp.post('/<int:asn_id>/date')
def date(asn_id):return commit_result(services.change(current_user,asn_id,body(),'date'))
@bp.post('/<int:asn_id>/status')
def status(asn_id):return commit_result(services.change(current_user,asn_id,body(),'status'))
@bp.post('/<int:asn_id>/allocate')
def allocate(asn_id):return commit_result(services.allocate(current_user,asn_id,body()))
@bp.get('/<int:asn_id>/sources')
def sources(asn_id):
    require_action(current_user,'allocate');asn=services.get_header(current_user,asn_id)
    bid=request.args.get('booking_id',type=int);booking=next((b for b in services.visible_bookings(current_user,asn.id) if b.id==bid),None)
    if booking is None:raise PermissionError('Booking line is outside your authorized scope.')
    if asn.status not in ('Approved','Not Delivered') or booking.status!='AWAITING_DELIVERY':raise ValueError('Only an open ASN line may select stock.')
    services.validate_asn_line(booking.operations_entry)
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.queries import source_rows,serialize_source
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.rules import fefo_proposal
    wid=services.whole(request.args.get('warehouse_id'),'Warehouse');rows=source_rows(wid,[booking.item_id]);remaining=int(booking.booked_qty)-services.allocation_total(booking)
    proposed,shortfall=fefo_proposal(rows,remaining) if remaining>0 else ([],0)
    page=max(1,request.args.get('page',1,type=int) or 1)
    return jsonify(ok=True,rows=[serialize_source(r) for r in rows[(page-1)*10:page*10]],page=page,pages=max(1,ceil(len(rows)/10)),remaining=remaining,available=sum(int(r['available_qty']) for r in rows),proposal=[serialize_source(r) for r in proposed],shortfall=shortfall)
@bp.get('/template.xlsx')
def template():
    require_action(current_user,'upload')
    return send_file(BytesIO(excel.template()),as_attachment=True,download_name='ASN_Booking_Template.xlsx')
@bp.get('/upload')
def upload():
    require_action(current_user,'upload');return render_template('asn_booking/upload.html')
@bp.post('/upload/preview')
def upload_preview():
    require_action(current_user,'upload')
    file=request.files.get('file')
    if not file:raise ValueError('Choose the ASN Excel workbook.')
    rows=excel.parse(file.read(5*1024*1024+1));groups,results=services.validate_rows(current_user,rows,action='upload')
    valid=bool(results) and all(r['ok'] for r in results)
    token=signer().dumps({'actor':current_user.id,'rows':rows}) if valid else None
    return jsonify(ok=True,rows=results,asn_count=len(groups),valid=valid,token=token)
@bp.post('/upload/apply')
def upload_apply():
    require_action(current_user,'upload');data=body()
    try:saved,issued=signer().loads(data.get('token',''),return_timestamp=True)
    except BadSignature:raise ValueError('Import preview was changed. Upload and preview again.') from None
    from SIERRA_HEALTHCARE.app.core.timezone import utcnow
    if (utcnow()-issued).total_seconds()>1800:
        from SIERRA_HEALTHCARE.app.core.workflow_actions import HealthcareWorkflowAction
        previous=db.session.scalar(select(HealthcareWorkflowAction.id).where(HealthcareWorkflowAction.actor_id==current_user.id,HealthcareWorkflowAction.request_key==str(data.get('request_key')),HealthcareWorkflowAction.kind=='asn_import'))
        if previous is None:raise ValueError('Import preview expired. Upload and preview again.')
        # Existing results may be recovered after the preview window; create_asns
        # still verifies the exact original payload hash before replaying.
    if saved.get('actor')!=current_user.id:raise PermissionError('This import preview belongs to another user.')
    return commit_result(services.create_asns(current_user,{'rows':saved['rows'],'request_key':data.get('request_key')},imported=True))
@bp.post('/preferences')
def save_preferences():
    data=body();fields=data.get('fields',[]);widths=data.get('widths',[])
    if not isinstance(fields,list) or len(fields)>3 or len(set(fields))!=len(fields) or not set(fields)<={'delivery_date','item_count','po_references','booked','allocated'}:raise ValueError('Choose up to three distinct card fields.')
    if len(widths)!=len(fields) or any(type(w) is not int or not 70<=w<=300 for w in widths):raise ValueError('Field widths must be 70–300 pixels.')
    result=preferences.save(current_user,'cards','operations.asn_booking',{'fields':fields,'widths':widths,'reference':bool(data.get('reference'))},data.get('version',0))
    return commit_result(result)
@bp.get('/export.xlsx')
def export():
    rows=[]
    for asn in db.session.scalars(listing()):
        p=services.payload(current_user,asn)
        for l in p['lines']:rows.append((p['asn_number'],p['status'],l['po_number'],l['line_number'],l['item'],l['area'],l['booked'],l['allocated'],l['remaining'],p['delivery_date'] or 'Not Scheduled'))
    content=xlsx_multi_sheet_response_bytes([{'name':'ASN Booking','headers':['ASN Number','ASN Status','PO Number','Line Number','Item','Area','Booked Quantity','Allocated','Remaining to Allocate','Delivery Date'],'rows':rows}],report_name='ASN Booking',filters=dict(request.args))
    return send_file(content,as_attachment=True,download_name='ASN_Bookings.xlsx')
