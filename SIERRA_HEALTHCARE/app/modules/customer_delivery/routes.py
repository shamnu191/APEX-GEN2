"""One temporary preparation interface for direct and allocated deliveries."""
from functools import wraps
from io import BytesIO
import json
from uuid import uuid4
from flask import Blueprint,current_app,jsonify,redirect,render_template,request,send_file,url_for
from flask_login import current_user,login_required
from sqlalchemy.exc import IntegrityError,SQLAlchemyError
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import permission_required,module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError
from . import services
from .document_lookup import DocumentLookupTimeout

bp=Blueprint('customer_delivery',__name__,url_prefix='/customer-deliveries',template_folder='templates')
view_required=permission_required('customer_delivery','view')
edit_required=permission_required('customer_delivery','edit')


def api(handler):
    @wraps(handler)
    def wrapped(*args,**kwargs):
        try:return handler(*args,**kwargs)
        except DocumentLookupTimeout as exc:
            db.session.rollback();return jsonify(ok=False,error=str(exc),retryable=True),504
        except PermissionError as exc:
            db.session.rollback();return jsonify(ok=False,error=str(exc)),403
        except (InvoiceValidationError,ValueError) as exc:
            db.session.rollback();return jsonify(ok=False,error=str(exc)),400
        except IntegrityError:
            db.session.rollback();return jsonify(ok=False,error='The source or stock changed. Review the current delivery before confirming again.'),409
        except SQLAlchemyError:
            db.session.rollback();current_app.logger.warning('Customer delivery database operation was interrupted.')
            return jsonify(ok=False,error='The delivery service is temporarily unavailable. Check confirmation status before retrying.'),503
    return wrapped


def payload():
    value=request.get_json(silent=True)
    if not isinstance(value,dict):raise services.CustomerDeliveryError('Provide a valid delivery form.')
    return value


@bp.after_request
def no_cache(response):
    response.headers['Cache-Control']='private, no-store'
    return response


@bp.get('/prepare')
@login_required
@view_required
@api
def prepare():
    context={key:request.args.get(key) for key in ('booking_header_id','request_id','holding_id','holding_scope') if request.args.get(key)}
    actual_context=services._context(current_user,context)
    connected_sources=services.connected_booking_sources(current_user,context=actual_context)
    initial=None
    if request.args.get('source_id'):initial={'kind':request.args.get('source_kind','INVOICE'),'id':request.args['source_id']}
    elif request.args.get('invoice_id'):initial={'kind':'INVOICE','id':request.args['invoice_id']}
    if initial:services._load_sources(current_user,[initial])
    config={'mode':'BOOKING' if context.get('booking_header_id') or context.get('request_id') else 'DIRECT',
        'request_key':uuid4().hex,'business_today':business_today().isoformat(),'initial_source':initial,
        'connected_sources':connected_sources,**context,
        **services._delivery_context_metadata(actual_context),
        'create_invoice_url':url_for('invoices.add_invoice',**{k:v for k,v in context.items() if k in ('booking_header_id','request_id')}) if module_permissions(current_user,'invoices').edit else False,
        'create_delivery_note_url':url_for('delivery_notes.add_note',**{k:v for k,v in context.items() if k in ('booking_header_id','request_id')}) if module_permissions(current_user,'delivery_notes').edit else False,
        'urls':{'data':url_for('customer_delivery.source_data'),'source_data':url_for('customer_delivery.source_data'),
            'sources':url_for('customer_delivery.sources'),'document_data':url_for('customer_delivery.document_data'),'stock':url_for('customer_delivery.stock'),
            'summary_pdf':url_for('customer_delivery.summary_pdf'),'send':url_for('customer_delivery.confirm'),'outcome':url_for('customer_delivery.confirm_outcome'),
            'details':url_for('transfer_out.list_transfers')}}
    return render_template('customer_delivery/prepare.html',response_config=config)


@bp.get('/api/sources')
@login_required
@view_required
@api
def sources():return jsonify(services.source_candidates(current_user,request.args))


@bp.post('/api/document-data')
@login_required
@view_required
@api
def document_data():return jsonify(services.document_data(current_user,payload()))


@bp.post('/api/source-data')
@login_required
@view_required
@api
def source_data():return jsonify(services.source_data(current_user,payload()))


@bp.get('/api/stock')
@login_required
@view_required
@api
def stock():
    values=request.args.to_dict()
    try:values['sources']=json.loads(values.get('sources','[]'))
    except (ValueError,TypeError):raise services.CustomerDeliveryError('Select source documents before stock.') from None
    return jsonify(services.stock_data(current_user,values))


@bp.post('/api/summary-pdf')
@login_required
@view_required
@api
def summary_pdf():
    data=services.delivery_summary(current_user,payload())
    from html import escape
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph,SimpleDocTemplate,Spacer,Table,TableStyle
    out=BytesIO();styles=getSampleStyleSheet();story=[]
    para=lambda value:Paragraph(escape(str(value or '')),styles['BodyText'])
    story.extend([Paragraph('Customer Delivery Summary',styles['Title']),para(data['customer_name']),para(data['destination']),
        para('Transfer Out Date: '+data['transfer_date'])])
    scheduled=data['scheduled_delivery']
    if scheduled['mode']=='RANGE':scheduled_label=scheduled['from']+' to '+scheduled['to']
    else:scheduled_label=', '.join(scheduled['dates']) or 'Not recorded'
    if data.get('booking_reference') or data.get('asn_id') or scheduled['dates']:
        story.append(para('Scheduled Delivery Date: '+scheduled_label))
    if data.get('asn_number'):story.append(para('ASN Number: '+data['asn_number']))
    if data.get('invoice_numbers'):story.append(para('Invoice Number: '+', '.join(data['invoice_numbers'])))
    story.append(Spacer(1,14))
    for index,group in enumerate(data['groups'],1):
        story.append(Paragraph(f'Group {index} · {group["method"].title()}',styles['Heading2']))
        table=[[para('Source Item / Document Line'),para('Coverage')]]
        for row in group['coverage']:table.append([para(f'{row["item_name"]} · {row["source_kind"]} {row["document_id"]}, line {row["line_id"]}'),para(row['qty'])])
        t=Table(table,colWidths=[430,85],repeatRows=1);t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#e8eef4')),('VALIGN',(0,0),(-1,-1),'TOP'),('GRID',(0,0),(-1,-1),.25,colors.lightgrey)]));story.append(t)
        story.append(Spacer(1,8));table=[[para('Actual Item / Batch / Location'),para('Physical Qty')]]
        for row in group['stock']:table.append([para(f'{row["item_name"]} · {row["batch"]} · {row["location"]} · EXP {row["exp_date"]}'),para(row['qty'])])
        t=Table(table,colWidths=[430,85],repeatRows=1);t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#e8eef4')),('VALIGN',(0,0),(-1,-1),'TOP'),('GRID',(0,0),(-1,-1),.25,colors.lightgrey)]));story.append(t)
        if group['reason']:story.append(para('Reason: '+group['reason']))
    if data['remarks']:story.extend([Spacer(1,12),para(data['remarks'])])
    SimpleDocTemplate(out,pagesize=A4,leftMargin=40,rightMargin=40,topMargin=40,bottomMargin=40).build(story);out.seek(0)
    return send_file(out,mimetype='application/pdf',as_attachment=True,download_name='Customer_Delivery_Summary.pdf')


@bp.post('/api/confirm/outcome')
@login_required
@edit_required
@api
def confirm_outcome():
    from SIERRA_HEALTHCARE.app.core.workflow_actions import action_outcome, authorize
    from .queries import authorized_transfer
    authorize(current_user,'transfer_out',edit=True)
    status,result=action_outcome(current_user,'customer_delivery_confirm',payload())
    if status!='confirmed':
        return jsonify(ok=True,status=status)
    ids=[str(i) for i in result.get('transfer_ids',[])]
    if not ids:
        return jsonify(ok=True,status='pending')
    for key in ids:
        authorized_transfer(current_user,int(key))
    return jsonify(ok=True,status=status,transfer_ids=ids,
                   redirect_url=url_for('customer_delivery.details',transfer_id=int(ids[0])))


@bp.post('/api/confirm')
@login_required
@edit_required
@api
def confirm():
    from sqlalchemy import text
    db.session.execute(text("SET LOCAL lock_timeout='4s'"))
    db.session.execute(text("SET LOCAL statement_timeout='15s'"))
    result=services.confirm_delivery(current_user,payload(),commit=False)
    if result.get('transfer_ids'):result['redirect_url']=url_for('customer_delivery.details',transfer_id=int(result['transfer_ids'][0]))
    db.session.commit()
    return jsonify(result)


@bp.get('/transfers/<int:transfer_id>')
@login_required
@view_required
@api
def details(transfer_id):
    from .queries import authorized_transfer
    authorized_transfer(current_user,transfer_id)
    return redirect(url_for('transfer_out.list_transfers',open_transfer=transfer_id))


@bp.post('/api/coverage-adjustment')
@login_required
@edit_required
@api
def coverage_adjustment():
    result=services.adjust_replacement_return_coverage(current_user,payload())
    db.session.commit();return jsonify(result)


@bp.get('/connections/context')
@login_required
@api
def connection_context():
    from .reconciliation import context
    return jsonify(ok=True,context=context(current_user,request.args.get('scope'),request.args.get('scope_id')))


@bp.get('/connections/invoices')
@login_required
@api
def connection_invoice_candidates():
    from .reconciliation import invoice_candidates
    return jsonify(invoice_candidates(current_user,request.args.get('q',''),request.args.get('page',1),request.args.get('per_page',10)))


@bp.get('/connections/invoices/<int:invoice_id>/lines')
@login_required
@api
def connection_invoice_lines(invoice_id):
    from .reconciliation import invoice_lines
    return jsonify(ok=True,results=invoice_lines(current_user,invoice_id,request.args.get('scope'),request.args.get('scope_id'),request.args.get('connection_key')))


@bp.post('/connections/preview')
@login_required
@api
def connection_preview():
    from .reconciliation import preview
    return jsonify(ok=True,**preview(current_user,payload()))


@bp.post('/connections/confirm')
@login_required
@api
def connection_confirm():
    from .reconciliation import confirm,context
    from .services import integer
    value=payload();listing_before={};aggregate_before=None;affected_notes=[]
    is_note=str(value.get('scope')).upper()=='DELIVERY_NOTE'
    filters=value.get('view_filters') or {}
    if not isinstance(filters,dict):raise InvoiceValidationError('Provide the current Delivery Note filters.')
    visible=value.get('visible_ids') or []
    if not isinstance(visible,list) or len(visible)>500:raise InvoiceValidationError('Provide the visible Delivery Note IDs.')
    visible_ids={integer(identity,'Delivery Note ID') for identity in visible}
    def capture_before(plan):
        nonlocal aggregate_before,affected_notes
        if not is_note:return
        from SIERRA_HEALTHCARE.app.modules.delivery_notes.queries import listing_state,listing_aggregate_state
        affected_notes=list(plan['affected_note_ids'])
        displayed=visible_ids or {int(value['scope_id'])}
        for identity in affected_notes:
            if identity in displayed:listing_before[identity]=listing_state(current_user,identity,filters)
        aggregate_before=listing_aggregate_state(current_user,affected_notes,filters)
    result=confirm(current_user,value,capture_before=capture_before)
    response={'ok':True,'result':result,'context':context(current_user,value.get('scope'),value.get('scope_id')),
        'replayed':bool(result.get('replayed')),
        **{key:result.get(key,[]) for key in ('affected_invoice_ids','affected_note_ids','affected_transfer_ids')}}
    if is_note:
        from SIERRA_HEALTHCARE.app.modules.delivery_notes.queries import detail,listing_state,listing_aggregate_state
        response['note']=detail(current_user,int(value['scope_id']))
        if response['replayed']:
            displayed=visible_ids or {int(value['scope_id'])}
            affected={int(identity) for identity in result.get('affected_note_ids',[])} | {int(value['scope_id'])}
            response['note_listings']=[]
            for identity in sorted(affected & displayed):
                fresh=listing_state(current_user,identity,filters)
                response['note_listings'].append({'id':str(identity),'previous_card':fresh['card'],
                    'card':fresh['card'],'matched_before':fresh['matches'],'matches':fresh['matches']})
            # A retried success may be the first response the browser receives.
            # Rebuild counts only for that explicit retry; do not repeat deltas.
            response['note_listing_absolute']=listing_aggregate_state(current_user,None,filters)
        if aggregate_before is not None:
            response['note_listings']=[]
            for identity,previous in listing_before.items():
                revised=listing_state(current_user,identity,filters)
                response['note_listings'].append({'id':str(identity),'previous_card':previous['card'],
                    'card':revised['card'],'matched_before':previous['matches'],'matches':revised['matches']})
            response['note_aggregate_updates']={'before':aggregate_before,
                'after':listing_aggregate_state(current_user,affected_notes,filters)}
    elif str(value.get('scope')).upper()=='TRANSFER_OUT':
        from SIERRA_HEALTHCARE.app.modules.transfer_out.routes import _detail_payload
        from .queries import authorized_transfer
        transfer=authorized_transfer(current_user,int(value['scope_id']))
        response['transfer']=_detail_payload(transfer,can_return=module_permissions(current_user,'transfer_return').edit)
    db.session.commit()
    return jsonify(response)
