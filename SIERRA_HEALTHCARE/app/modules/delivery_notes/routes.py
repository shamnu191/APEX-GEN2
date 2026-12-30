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
from SIERRA_HEALTHCARE.app.modules.customer_delivery.document_lookup import DocumentLookupTimeout

bp=Blueprint('delivery_notes',__name__,url_prefix='/delivery-notes',template_folder='templates')
view_required=permission_required('delivery_notes','view')
edit_required=permission_required('delivery_notes','edit')
FILTERS=('q','customer_name','area','date_from','date_to','delivery_status','po_status','invoice_status','fully_reconciled','sort','page','per_page')


@bp.after_request
def prevent_cache(response):
    response.headers['Cache-Control']='private, no-store'
    return response


def filters():return {key:request.args.get(key,'') for key in FILTERS}


def selected_note_ids():
    values=[value for value in request.args.get('note_ids','').split(',') if value]
    if len(values)>100:raise services.DeliveryNoteError('Select at most 100 Delivery Notes.')
    return [services.integer(value,'Delivery Note ID') for value in values]


def payload():
    value=request.get_json(silent=True)
    if not isinstance(value,dict):raise services.DeliveryNoteError('Provide a valid JSON form.')
    return value


def api(handler):
    @wraps(handler)
    def wrapped(*args,**kwargs):
        try:return handler(*args,**kwargs)
        except DocumentLookupTimeout as exc:
            db.session.rollback();return jsonify(ok=False,error=str(exc),retryable=True),504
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
            'summary':url_for('delivery_notes.api_summary'),'history':template('delivery_notes.api_history'),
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
            'connection_context':template('delivery_notes.connection_context'),
            'po_connection_context':url_for('delivery_notes.po_connection_context',connection_id=0).replace('/0','/{id}'),
            'po_correction_preview':url_for('delivery_notes.preview_po_correction'),'po_correction_confirm':url_for('delivery_notes.confirm_po_correction'),
            'correction_preview':url_for('delivery_notes.preview_correction'),'correction_confirm':url_for('delivery_notes.confirm_correction'),
            'eligible_notes':url_for('delivery_notes.lookup_eligible_notes'),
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
    if mode=='PO' and request.args.get('po_connection_id'):
        from .po_corrections import context as po_context
        if po_context(current_user,request.args['po_connection_id'])['connection']['delivery_note_id']!=str(note_id):
            raise services.DeliveryNoteError('The selected PO connection belongs to another Delivery Note.')
    if not note['actions'][action] and not (mode=='INVOICE' and request.args.get('connection_key') and note['actions']['manage_connections']) and not (mode=='PO' and request.args.get('po_connection_id') and note['po_connections']):raise services.DeliveryNoteError('No eligible delivered quantities are available for this action.')
    return render_template('delivery_notes/reconcile.html',config={**bootstrap(),'mode':mode,'note':note,'connection_key':request.args.get('connection_key')})


@bp.get('/api')
@login_required
@view_required
@api
def api_list():return jsonify(ok=True,**queries.list_data(current_user,filters()),preferences=card_config())


@bp.get('/api/summary')
@login_required
@view_required
@api
def api_summary():return jsonify(ok=True,**queries.summary_data(current_user,filters()))


@bp.get('/api/<int:note_id>/history')
@login_required
@view_required
@api
def api_history(note_id):return jsonify(ok=True,**queries.history_data(current_user,note_id,before=request.args.get('before')))


@bp.get('/api/<int:note_id>')
@login_required
@view_required
@api
def api_detail(note_id):return jsonify(ok=True,note=queries.detail(current_user,note_id,include_history=False,include_proof=True))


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
def lookup_orders():return jsonify(ok=True,**queries.orders(current_user,request.args.get('q',''),request.args.get('page',1),request.args.get('per_page',10)))


@bp.get('/lookup/orders/<int:order_id>/lines')
@login_required
@view_required
@api
def lookup_order_lines(order_id):
    from contextlib import nullcontext
    from .po_corrections import lookup_scope
    scope=lookup_scope(current_user,request.args['po_connection_id'],note_ids=selected_note_ids()) if request.args.get('po_connection_id') else nullcontext()
    with scope:
        return jsonify(ok=True,**queries.order_lines(current_user,order_id,request.args.get('booking_header_id'),
            query=request.args.get('q',''),page=request.args.get('page',1),per_page=request.args.get('per_page',10),financial=request.args.get('financial')=='1',
            method=request.args.get('method'),note_ids=selected_note_ids(),source_stage=request.args.get('source_stage')))


@bp.get('/lookup/items')
@login_required
@view_required
@api
def lookup_items():return jsonify(ok=True,**queries.items(current_user,request.args.get('q',''),request.args.get('page',1),request.args.get('per_page',10)))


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
    ids=[services.integer(value,'Delivery Note ID') for value in request.args.get('note_ids','').split(',') if value]
    if len(ids)>100: raise services.DeliveryNoteError('Select at most 100 Delivery Notes.')
    return jsonify(queries.invoice_candidates(current_user,request.args.get('q',''),request.args.get('page',1),request.args.get('per_page',10),
        method=request.args.get('method'),note_ids=ids,connection_key=request.args.get('connection_key')))


@bp.get('/lookup/invoices/<int:invoice_id>/lines')
@login_required
@view_required
@api
def lookup_invoice_lines(invoice_id):
    return jsonify(ok=True,**queries.invoice_lines(current_user,invoice_id,note_id=request.args.get('note_id'),connection_key=request.args.get('connection_key'),
        query=request.args.get('q',''),page=request.args.get('page',1),per_page=request.args.get('per_page',10),method=request.args.get('method'),note_ids=selected_note_ids()))


@bp.get('/api/physical')
@login_required
@view_required
@api
def physical_sources():
    services.authorize_notes(current_user,reconcile=True)
    raw=request.args.get('note_ids','').split(',')
    if not 1<=len(raw)<=100:raise services.DeliveryNoteError('Select between 1 and 100 Delivery Notes.')
    ids=[services.integer(value,'Delivery Note ID') for value in raw]
    return jsonify(ok=True,results=queries.physical_sources(current_user,ids),planned_sources=queries.planned_sources(current_user,ids))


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


@bp.get('/lookup/eligible-notes')
@login_required
@view_required
@api
def lookup_eligible_notes():
    return jsonify(ok=True,**queries.eligible_notes(current_user,request.args.get('q',''),request.args.get('page',1),request.args.get('per_page',10)))


@bp.get('/api/<int:note_id>/connections')
@login_required
@view_required
@api
def connection_context(note_id):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import context
    services.authorize_notes(current_user,reconcile=True)
    result=context(current_user,'DELIVERY_NOTE',note_id)
    return jsonify(ok=True,context=result,**result)


@bp.post('/api/connections/corrections/preview')
@login_required
@view_required
@api
def preview_correction():
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import preview
    services.authorize_notes(current_user,reconcile=True)
    value=payload()
    if value.get('scope')!='DELIVERY_NOTE': raise services.DeliveryNoteError('Choose an actual Delivery Note connection.')
    return jsonify(ok=True,**preview(current_user,value))


@bp.post('/api/connections/corrections/confirm')
@login_required
@view_required
@api
def confirm_correction():
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import confirm
    services.authorize_notes(current_user,reconcile=True)
    value=payload()
    if value.get('scope')!='DELIVERY_NOTE': raise services.DeliveryNoteError('Choose an actual Delivery Note connection.')
    result=confirm(current_user,value); db.session.commit()
    return jsonify(ok=True,**result)


@bp.get('/api/po-connections/<int:connection_id>')
@login_required
@view_required
@api
def po_connection_context(connection_id):
    from .po_corrections import context
    value=context(current_user,connection_id)
    return jsonify(ok=True,context=value,**value)


@bp.post('/api/po-connections/corrections/preview')
@login_required
@view_required
@api
def preview_po_correction():
    from .po_corrections import preview
    return jsonify(ok=True,**preview(current_user,payload()))


@bp.post('/api/po-connections/corrections/confirm')
@login_required
@view_required
@api
def confirm_po_correction():
    from .po_corrections import confirm
    value=confirm(current_user,payload());db.session.commit()
    return jsonify(ok=True,**value,url=url_for('delivery_notes.list_notes',selected=value['delivery_note_id']))
