from functools import wraps
from io import BytesIO
from flask import Blueprint,current_app,jsonify,render_template,request,send_file,url_for
from flask_login import current_user,login_required
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError,SQLAlchemyError
from openpyxl import Workbook
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import permission_required
from SIERRA_HEALTHCARE.app.core.presentation_preferences import PreferenceConflict
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError
from . import services,queries

bp=Blueprint('delivery_notes',__name__,url_prefix='/delivery-notes',template_folder='templates')
view_required=permission_required('delivery_notes','view')
edit_required=permission_required('delivery_notes','edit')
FILTERS=('q','customer_name','area','date_from','date_to','delivery_status','po_status','invoice_status','fully_reconciled','sort','page','per_page')


@bp.after_request
def prevent_cache(response):
    response.headers['Cache-Control']='private, no-store'
    return response


def filters():return {key:request.args.get(key,'') for key in FILTERS}


def payload():
    value=request.get_json(silent=True)
    if not isinstance(value,dict):raise services.DeliveryNoteError('Provide a valid JSON form.')
    return value


def api(handler):
    @wraps(handler)
    def wrapped(*args,**kwargs):
        try:return handler(*args,**kwargs)
        except PermissionError as exc:
            db.session.rollback();return jsonify(ok=False,error=str(exc)),403
        except PreferenceConflict as exc:
            db.session.rollback();return jsonify(ok=False,error=str(exc)),409
        except (InvoiceValidationError,ValueError) as exc:
            db.session.rollback();return jsonify(ok=False,error=str(exc)),400
        except IntegrityError:
            db.session.rollback();return jsonify(ok=False,error='A selected record changed or the request conflicts with an existing reference. Review the current information before retrying.'),409
        except SQLAlchemyError:
            db.session.rollback();current_app.logger.exception('Delivery Notes data operation failed.')
            return jsonify(ok=False,error='The data service is temporarily unavailable. Your entered values have been kept; try again.'),503
    return wrapped


def card_config(value=None):
    from SIERRA_HEALTHCARE.app.core.side_cards import definition,configuration,save_configuration
    key='delivery_notes.list_notes'
    return save_configuration(current_user,key,value) if value is not None else configuration(current_user,definition(current_user,key))


def bootstrap():
    def template(endpoint,**values):return url_for(endpoint,note_id=0,**values).replace('/0','/{id}')
    selected=request.args.get('selected')
    if selected and (not selected.isascii() or not selected.isdigit()):selected=None
    return {'user_id':str(current_user.id),'today':business_today().isoformat(),'permissions':services.permissions(current_user),'filters':filters(),'selected_id':selected,
        'urls':{'home':url_for('delivery_notes.list_notes'),'list':url_for('delivery_notes.api_list'),'add':url_for('delivery_notes.add_note'),
            'detail':template('delivery_notes.api_detail'),'amend':template('delivery_notes.amend_note'),'cancel':template('delivery_notes.cancel_note'),
            'pdf':template('delivery_notes.download_pdf'),'reconcile':template('delivery_notes.reconcile_note'),
            'preview':url_for('delivery_notes.preview_note'),'create':url_for('delivery_notes.confirm_note'),
            'amend_preview':template('delivery_notes.preview_amendment'),'amend_confirm':template('delivery_notes.confirm_amendment'),
            'preferences':url_for('delivery_notes.card_preferences'),'export':url_for('delivery_notes.export_notes'),
            'orders':url_for('delivery_notes.lookup_orders'),'order_lines':url_for('delivery_notes.lookup_order_lines',order_id=0).replace('/0','/{id}'),
            'items':url_for('delivery_notes.lookup_items'),'customers':url_for('delivery_notes.lookup_customers'),
            'physical':url_for('delivery_notes.physical_sources'),'invoices':url_for('delivery_notes.lookup_invoices'),
            'invoice_lines':url_for('delivery_notes.lookup_invoice_lines',invoice_id=0).replace('/0','/{id}'),
            'connection_preview':url_for('delivery_notes.preview_connection'),'connection_confirm':url_for('delivery_notes.confirm_connection'),
            'conversion_preview':url_for('delivery_notes.preview_conversion'),'conversion_confirm':url_for('delivery_notes.confirm_conversion'),
            'invoice_check':url_for('invoices.check_number'),'invoice_home':url_for('invoices.list_invoices'),
            'transfer_prepare':url_for('customer_delivery.prepare')}}


@bp.get('')
@bp.get('/')
@login_required
@view_required
def list_notes():
    return render_template('delivery_notes/list.html',config=bootstrap())


@bp.get('/add')
@login_required
@edit_required
def add_note():
    return render_template('delivery_notes/editor.html',config={**bootstrap(),'mode':'create','note':None})


@bp.get('/<int:note_id>/amend')
@login_required
@edit_required
@api
def amend_note(note_id):
    data=queries.detail(current_user,note_id)
    if not data['actions']['amend']:raise services.DeliveryNoteError('This Delivery Note cannot be amended.')
    return render_template('delivery_notes/editor.html',config={**bootstrap(),'mode':'amend','note':data})


@bp.get('/<int:note_id>/reconcile')
@login_required
@view_required
@api
def reconcile_note(note_id):
    services.authorize_notes(current_user,reconcile=True)
    note=queries.detail(current_user,note_id);mode=request.args.get('mode','')
    if mode not in ('PO','INVOICE','CONVERT'):raise services.DeliveryNoteError('Choose Connect PO, Connect Invoice or Convert to Invoice from the Delivery Note.')
    action={'PO':'connect_po','INVOICE':'connect_invoice','CONVERT':'convert_invoice'}[mode]
    if not note['actions'][action]:raise services.DeliveryNoteError('No eligible delivered quantities are available for this action.')
    return render_template('delivery_notes/reconcile.html',config={**bootstrap(),'mode':mode,'note':note})


@bp.get('/api')
@login_required
@view_required
@api
def api_list():return jsonify(ok=True,**queries.list_data(current_user,filters()),preferences=card_config())


@bp.get('/api/<int:note_id>')
@login_required
@view_required
@api
def api_detail(note_id):return jsonify(ok=True,note=queries.detail(current_user,note_id))


@bp.route('/api/preferences',methods=['GET','POST'])
@login_required
@view_required
@api
def card_preferences():
    data=card_config(payload() if request.method=='POST' else None)
    if request.method=='POST':db.session.commit()
    return jsonify(ok=True,preferences=data)


@bp.get('/lookup/orders')
@login_required
@view_required
@api
def lookup_orders():return jsonify(ok=True,results=queries.orders(current_user,request.args.get('q','')))


@bp.get('/lookup/orders/<int:order_id>/lines')
@login_required
@view_required
@api
def lookup_order_lines(order_id):
    result=queries.order_lines(current_user,order_id,request.args.get('booking_header_id'))
    if request.args.get('financial')=='1':
        authorize(current_user,'invoices',edit=True)
        from SIERRA_HEALTHCARE.app.modules.invoices.manual import _line_statement,_options,_fingerprint
        from SIERRA_HEALTHCARE.app.modules.invoices.services import canonical_financial_snapshot
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
        from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
        lookup={str(line.id):line for line in db.session.scalars(_line_statement(current_user).where(OperationsOrderLine.operations_order_id == order_id).options(*_options()))}
        for row in result['results']:
            try:
                source=lookup[row['operations_line_id']];finance=canonical_financial_snapshot(source,1)
                row.update(currency=finance['currency'],net_unit_price=None if scope_for_user(current_user).restricted else str(finance['net_unit_price']),
                    vat_rate=None if scope_for_user(current_user).restricted else str(finance['vat_rate']),source_fingerprint=_fingerprint(source))
            except InvoiceValidationError as exc:row['financial_error']=str(exc)
    return jsonify(ok=True,**result)


@bp.get('/lookup/items')
@login_required
@view_required
@api
def lookup_items():return jsonify(ok=True,**queries.items(current_user,request.args.get('q',''),request.args.get('page',1)))


@bp.get('/lookup/customers')
@login_required
@view_required
@api
def lookup_customers():return jsonify(ok=True,results=queries.customers(current_user,request.args.get('q','')))


@bp.get('/lookup/invoices')
@login_required
@view_required
@api
def lookup_invoices():
    authorize(current_user,'invoices')
    return jsonify(ok=True,results=queries.invoice_candidates(current_user,request.args.get('q','')))


@bp.get('/lookup/invoices/<int:invoice_id>/lines')
@login_required
@view_required
@api
def lookup_invoice_lines(invoice_id):return jsonify(ok=True,results=queries.invoice_lines(current_user,invoice_id))


@bp.get('/api/physical')
@login_required
@view_required
@api
def physical_sources():
    services.authorize_notes(current_user,reconcile=True)
    raw=request.args.get('note_ids','').split(',')
    if not 1<=len(raw)<=100:raise services.DeliveryNoteError('Select between 1 and 100 Delivery Notes.')
    ids=[services.integer(value,'Delivery Note ID') for value in raw]
    return jsonify(ok=True,results=queries.physical_sources(current_user,ids))


@bp.post('/api/preview')
@login_required
@edit_required
@api
def preview_note():return jsonify(ok=True,**services.preview(current_user,payload()))


@bp.post('/api/create')
@login_required
@edit_required
@api
def confirm_note():
    result=services.create(current_user,payload());db.session.commit()
    return jsonify(ok=True,**result,url=url_for('delivery_notes.list_notes',selected=result['delivery_note_id']))


@bp.post('/api/<int:note_id>/amend/preview')
@login_required
@edit_required
@api
def preview_amendment(note_id):return jsonify(ok=True,**services.amendment_preview(current_user,note_id,payload()))


@bp.post('/api/<int:note_id>/amend/confirm')
@login_required
@edit_required
@api
def confirm_amendment(note_id):
    result=services.amend(current_user,note_id,payload());db.session.commit()
    return jsonify(ok=True,**result,url=url_for('delivery_notes.list_notes',selected=note_id))


@bp.post('/api/<int:note_id>/cancel')
@login_required
@edit_required
@api
def cancel_note(note_id):
    result=services.cancel(current_user,note_id,payload());db.session.commit();return jsonify(ok=True,**result)


def connection_target(value):
    target=value.get('target')
    if target not in ('PO','INVOICE'):raise services.DeliveryNoteError('Choose a PO or Invoice connection.')
    return target


@bp.post('/api/connections/preview')
@login_required
@view_required
@api
def preview_connection():
    services.authorize_notes(current_user,reconcile=True)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import reconciliation_preview
    value=payload();return jsonify(ok=True,**reconciliation_preview(current_user,value,target=connection_target(value),purpose='CONNECT'))


@bp.post('/api/connections/confirm')
@login_required
@view_required
@api
def confirm_connection():
    services.authorize_notes(current_user,reconcile=True)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import reconcile_delivery_notes
    value=payload();result=reconcile_delivery_notes(current_user,value,target=connection_target(value),purpose='CONNECT');db.session.commit()
    return jsonify(ok=True,result=result)


@bp.post('/api/conversion/preview')
@login_required
@view_required
@api
def preview_conversion():
    from .conversion import preview
    return jsonify(ok=True,**preview(current_user,payload()))


@bp.post('/api/conversion/confirm')
@login_required
@view_required
@api
def confirm_conversion():
    from .conversion import create
    result=create(current_user,payload());db.session.commit()
    return jsonify(ok=True,**result,url=url_for('invoices.list_invoices',selected=result['invoice_id']))


@bp.get('/<int:note_id>/pdf')
@login_required
@view_required
@api
def download_pdf(note_id):
    from .pdf import load_document,render,filename
    data=load_document(current_user,note_id)
    return send_file(BytesIO(render(data,current_app.config)),mimetype='application/pdf',as_attachment=True,download_name=filename(data))


@bp.get('/export.xlsx')
@login_required
@view_required
@api
def export_notes():
    services.authorize_notes(current_user,export=True)
    stmt=queries.filtered_statement(current_user,filters());rows=list(db.session.execute(stmt.limit(50001)))
    if len(rows)>50000:raise services.DeliveryNoteError('Narrow the filters to export up to 50,000 Delivery Notes at once.')
    workbook=Workbook();sheet=workbook.active;sheet.title='Delivery Notes'
    columns=[('note_ref','Delivery Note Number'),('note_date','Delivery Note Date'),('customer_name','Customer / Facility'),('area','Area'),('destination','Delivery Destination'),
        ('total_qty','Current Qty'),('delivered_qty','Delivered Coverage'),('pending_qty','Pending Delivery'),('physical_qty','Net Physical Qty'),('uninvoiced_physical_qty','Uninvoiced Physical Qty'),
        ('delivery_label','Delivery Status'),('po_label','PO Status'),('invoice_label','Invoice Status'),('remarks','Remarks')]
    sheet.append([label for key,label in columns])
    for row in rows:
        data=queries._card(row)
        # Prevent formula interpretation of external references and remarks.
        sheet.append([("'"+str(data[key]) if isinstance(data[key],str) and data[key][:1] in ('=','+','-','@') else data[key]) for key,label in columns])
    sheet.freeze_panes='A2';sheet.auto_filter.ref=sheet.dimensions
    for column in sheet.columns:sheet.column_dimensions[column[0].column_letter].width=min(45,max(16,len(str(column[0].value))+2))
    output=BytesIO();workbook.save(output);output.seek(0)
    return send_file(output,mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',as_attachment=True,download_name='Delivery_Notes_'+business_today().isoformat()+'.xlsx')
