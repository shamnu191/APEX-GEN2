from math import ceil
from contextlib import ExitStack
from tempfile import SpooledTemporaryFile
import pickle
from flask import Blueprint,current_app,render_template,request,send_file,url_for
from flask_login import current_user,login_required
from sqlalchemy import String,cast,func,select
from sqlalchemy.orm import Session
from SIERRA_HEALTHCARE.app.core.report_snapshot import report_snapshot
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.core.workflow_http import install_errors
from SIERRA_HEALTHCARE.app.core.excel import xlsx_multi_sheet_response_bytes
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from . import queries

bp=Blueprint('item_commitments',__name__,url_prefix='/inventory/item-booked-hold',template_folder='templates')
install_errors(bp)

@bp.before_request
@login_required
def access():authorize(current_user,'inventory_booked_hold_report')

@bp.after_request
def private(response):
    response.headers['Cache-Control']='private, no-store';return response

@bp.context_processor
def report_navigation():
    return {'page_navigation': {'kind': 'main', 'list_url': url_for('item_commitments.index'),
        'back_url': url_for('auth.module_hub', module_key='inventory'), 'label': 'Inventory',
        'workspace': 'healthcare', 'endpoint': request.endpoint}}

@bp.get('/')
def index():
    if request.args.get('_facets')=='1':
        from SIERRA_HEALTHCARE.app.core.facets import Facet,render_facets
        return render_facets(lambda args:queries.item_ids_statement(current_user,queries.filters(args)),{
            'warehouse_id':Facet(query=lambda args:select(cast(Warehouse.id,String).label('value'),Warehouse.warehouse_code.label('label')))})
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    f=queries.filters(request.args);stmt=queries.item_ids_statement(current_user,f)
    total=int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())))
    pages=max(1,ceil(total/per_page));page=min(pages,max(1,request.args.get('page',1,type=int) or 1))
    ids=list(db.session.scalars(stmt.limit(per_page).offset((page-1)*per_page)))
    rows=list(db.session.execute(queries.item_statement(current_user,f,item_ids=ids)).mappings()) if ids else []
    return render_template('item_commitments/index.html',rows=rows,filters=f,page=page,pages=pages,total=total,
        statuses=queries.STATUSES,warehouses=db.session.scalars(select(Warehouse).where(Warehouse.id==int(f['warehouse_id']))) if f['warehouse_id'] else [])

@bp.get('/<int:item_id>/preview')
def preview(item_id):
    with report_snapshot() as connection, Session(bind=connection) as report_session:
        row=queries.details(current_user,item_id,queries.filters(request.args),session=report_session,include_history=False)
    response=current_app.make_response(render_template('item_commitments/preview.html',r=row))
    response.headers['X-APEX-Preview-Record']='item:'+str(item_id);response.headers['X-APEX-Workspace']='healthcare'
    return response

@bp.get('/<int:item_id>/holdings/<int:holding_id>/history')
def holding_history(item_id,holding_id):
    with report_snapshot() as connection, Session(bind=connection) as report_session:
        rows=queries.holding_history(current_user,item_id,holding_id,queries.filters(request.args),session=report_session)
    return render_template('item_commitments/_holding_history.html',rows=rows,holding_id=holding_id)

class _ExportRows:
    """Bounded temporary row spool preserves Excel scalar types across sheets."""
    def __init__(self,stack):
        self.file=stack.enter_context(SpooledTemporaryFile(max_size=256*1024,mode='w+b'))
    def append(self,row):pickle.dump(row,self.file,protocol=pickle.HIGHEST_PROTOCOL)
    def __iter__(self):
        self.file.seek(0)
        while True:
            try:yield pickle.load(self.file)
            except EOFError:return


@bp.get('/export.xlsx')
def export():
    with ExitStack() as stack:
        f=queries.filters(request.args)
        totals,bookings,book_sources,holdings,hold_sources,history=(_ExportRows(stack) for _ in range(6))
        with report_snapshot() as connection, Session(bind=connection) as report_session:
            for item in report_session.execute(queries.item_statement(current_user,f).execution_options(yield_per=100)).mappings():
                r=queries.details(current_user,item.item_id,f,session=report_session)
                identity=(r['item_id'],r['item_name'],r['item_code'],r['nupco_code'])
                totals.append((*identity,r['booked'],r['current_held'],r['available'],r['physical'],r['expired_held']))
                for ref in r['bookings']:
                    for line in ref['lines']:
                        bookings.append((*identity,ref['id'],ref['reference'],line['booking_id'],line['po'],line['line'],
                            line['booked'],line['allocated'],line['status'],line['creator'],line['created_at'],line['delivery_date'] or 'Not Scheduled'))
                        for source in line['sources']:
                            book_sources.append((*identity,ref['reference'],line['booking_id'],line['po'],line['line'],
                                source['source_id'],source['item'],source['batch'],source['mfg'],source['exp'],source['location'],source['quantity'],
                                'Expired' if source['expired'] else 'Unexpired'))
                for ref in r['holdings']:
                    holdings.append((*identity,ref['kind'],ref['id'],ref['reference'],ref['original'],ref['held'],ref['status'],ref['creator'],ref['created_at']))
                    for source in ref['sources']:
                        hold_sources.append((*identity,ref['reference'],source['position_id'],source['source_id'],source['batch'],source['mfg'],source['exp'],
                            source['original_location'],source['location'],source['quantity'],'Expired' if source['expired'] else 'Unexpired'))
                    for action in ref['history']:history.append((*identity,ref['reference'],action['action'],action['quantity'],action['creator'],action['date'],action['reason']))
        ids=['Item ID','Item Name','Item Code','NUPCO Code']
        sheets=[{'name':'Item Totals','headers':ids+['Booked Quantity','Held Stock','Eligible Available','Physical On Hand','Expired Held Commitments'],'rows':totals},
            {'name':'Booking References','headers':ids+['Parent ID','Booking / ASN Reference','Booking Line ID','PO Number','Line Number','Booked Quantity','Allocated Quantity','Status','Booked By','Created At','Delivery Date'],'rows':bookings},
            {'name':'Booking Sources','headers':ids+['Reference','Booking Line ID','PO Number','Line Number','Source ID','Actual Item','Batch','MFG','EXP','Location','Allocated Source Quantity','Expiry State'],'rows':book_sources},
            {'name':'Holding References','headers':ids+['Origin Type','Owner ID','Holding / DRQ Reference','Original Quantity','Remaining Held','Status','Held By','Created At'],'rows':holdings},
            {'name':'Holding Sources','headers':ids+['Reference','Position ID','Source ID','Batch','MFG','EXP','Original Location','Current Location','Held Source Quantity','Expiry State'],'rows':hold_sources},
            {'name':'Holding History','headers':ids+['Reference','Action','Quantity','Actor','Date','Reason'],'rows':history}]
        return send_file(xlsx_multi_sheet_response_bytes(sheets,report_name='Item Booked/Hold Report',filters=f),
            as_attachment=True,download_name='Item_Booked_Hold_Report.xlsx')
