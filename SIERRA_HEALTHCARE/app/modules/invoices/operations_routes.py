"""Existing Invoice blueprint endpoints for the Operations register."""
from flask import jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from SIERRA_HEALTHCARE.app.core.security import permission_required, module_permissions
from SIERRA_HEALTHCARE.app.core.presentation_preferences import PreferenceConflict
from SIERRA_HEALTHCARE.app.extensions import db
from . import operations_services as service
from .services import InvoiceValidationError

FILTER_KEYS=('action_required','sublist','q','operation_type','area','facility','date_from','date_to','gr_status','workflow_status','payment_status','cancellation_status','queue','sort','page','per_page','status','missing','receipt','currency','selected')


def filters():
    result={key:request.args.get(key,'') for key in FILTER_KEYS}
    if not result['payment_status'] and request.args.get('paid') in ('yes','no'):
        result['payment_status']='PAID' if request.args['paid']=='yes' else 'UNPAID'
    if 'asn' in request.args and request.args.get('asn')=='' and not result['missing']:
        result['missing']='asn'
    return result


def preferences(sublist,payload=None):
    from SIERRA_HEALTHCARE.app.core.side_cards import definition,configuration,save_configuration
    key='invoices.list_invoices' if sublist=='all' else 'invoices.'+sublist
    if payload is not None:return save_configuration(current_user,key,payload)
    return configuration(current_user,definition(current_user,key))


def bootstrap(sublist='all',full_view=False):
    sublist=service.normalize_sublist(sublist)
    selected=request.args.get('selected') or request.args.get('invoice_id') or request.args.get('selected_invoice')
    if selected and not str(selected).isdigit():selected=None
    return {'sublist':sublist,'full_view':full_view,'selected_id':selected,'user_id':str(current_user.id),
        'operations':[dict(op,url=url_for('invoices.'+key)) for key,op in service.OPERATION_BY_KEY.items()],
        'permissions':service.permissions(current_user),'filters':filters(),
        'urls':{'list':url_for('invoices.api_list'),'preferences':url_for('invoices.api_preferences'),
            'view_preferences':url_for('invoices.api_view_preferences'),
            'export':url_for('invoices.export_invoices'),'detail_template':url_for('invoices.api_detail',invoice_id=0).replace('/0/','/{id}/'),
            **{key+'_template':url_for('invoices.api_'+key,invoice_id=0).replace('/0/','/{id}/') for key in ('gr','workflow','remarks','cancellations','review')},
            'remark_remove_template':url_for('invoices.api_remark_remove',invoice_id=0,remark_id=1).replace('/0/','/{id}/').replace('/1/remove','/{remark_id}/remove'),
            'add':url_for('invoices.add_invoice'),'bulk':url_for('invoices.bulk_entry'),'all':url_for('invoices.list_invoices')}}


def render_register(sublist=None):
    sublist=service.normalize_sublist(sublist or request.args.get('sublist'))
    full_view=request.endpoint=='invoices.full_view' or request.args.get('view')=='full'
    return render_template('invoices/list.html',invoice_workspace_bootstrap=bootstrap(sublist,full_view),
        invoice_permissions=module_permissions(current_user,'invoices'),money_hidden=service.permissions(current_user)['money_hidden'],
        filters=filters(),full_view=full_view),200,{'Cache-Control':'no-store, private'}


def register_routes(bp):
    view=permission_required('invoices','view')
    for key,_,_ in service.OPERATIONS:
        def sublist_view(_key=key):return render_register(_key)
        bp.add_url_rule('/'+key.replace('_','-'),endpoint=key,view_func=login_required(view(sublist_view)),methods=['GET'])

    def fail(exc,status):
        db.session.rollback()
        return jsonify(ok=False,error=str(exc)),status

    @bp.get('/api/list')
    @login_required
    @view
    def api_list():
        try:
            data=service.list_data(current_user,filters());data['preferences']=preferences(service.normalize_sublist(request.args.get('sublist')))
            return jsonify(data),200,{'Cache-Control':'no-store, private'}
        except InvoiceValidationError as exc:return fail(exc,400)
        except PermissionError as exc:return fail(exc,403)

    @bp.get('/<int:invoice_id>/api')
    @login_required
    @view
    def api_detail(invoice_id):
        try:return jsonify(ok=True,invoice=service.detail_data(current_user,invoice_id,request.args.get('sublist','all'))),200,{'Cache-Control':'no-store, private'}
        except InvoiceValidationError as exc:return fail(exc,400)
        except PermissionError as exc:return fail(exc,403)

    @bp.route('/api/preferences',methods=['GET','POST'])
    @login_required
    @view
    def api_preferences():
        try:
            sublist=service.normalize_sublist(request.args.get('sublist'))
            config=preferences(sublist,request.get_json(silent=True) if request.method=='POST' else None)
            if request.method=='POST':db.session.commit()
            return jsonify(ok=True,preferences=config)
        except PreferenceConflict as exc:return fail(exc,409)
        except (InvoiceValidationError,ValueError) as exc:return fail(exc,400)

    @bp.route('/api/view-preferences',methods=['GET','POST'])
    @login_required
    @view
    def api_view_preferences():
        from .view_preferences import configuration
        try:
            sublist=service.normalize_sublist(request.args.get('sublist'))
            data=configuration(current_user,sublist,request.get_json(silent=True) if request.method=='POST' else None)
            if request.method=='POST':db.session.commit()
            return jsonify(ok=True,preferences=data)
        except PreferenceConflict as exc:return fail(exc,409)
        except (InvoiceValidationError,ValueError) as exc:return fail(exc,400)

    def mutation(handler,invoice_id):
        payload=request.get_json(silent=True)
        if not isinstance(payload,dict):return fail(InvoiceValidationError('A valid JSON form is required.'),400)
        try:
            sublist=service.normalize_sublist(payload.get('sublist') or request.args.get('sublist','all'))
            invoice=handler(current_user,invoice_id,payload)
            db.session.commit()
            data=service.detail_data(current_user,invoice_id,sublist)
            return jsonify(ok=True,message='Saved successfully.',invoice=data,version=int(invoice.workflow_version))
        except PermissionError as exc:return fail(exc,403)
        except InvoiceValidationError as exc:return fail(exc,400)
        except IntegrityError:return fail(InvoiceValidationError('The record changed concurrently or conflicts with an existing reference. Refresh the preview before retrying.'),409)
        except Exception:
            db.session.rollback();raise

    @bp.post('/<int:invoice_id>/gr')
    @login_required
    @view
    def api_gr(invoice_id):return mutation(service.update_gr,invoice_id)

    @bp.post('/<int:invoice_id>/workflow')
    @login_required
    @view
    def api_workflow(invoice_id):return mutation(service.update_workflow,invoice_id)

    @bp.post('/<int:invoice_id>/remarks')
    @login_required
    @view
    def api_remarks(invoice_id):return mutation(service.add_remark,invoice_id)

    @bp.post('/<int:invoice_id>/remarks/<int:remark_id>/remove')
    @login_required
    @view
    def api_remark_remove(invoice_id,remark_id):
        return mutation(lambda user,identity,payload:service.remove_remark(user,identity,remark_id,payload),invoice_id)

    @bp.post('/<int:invoice_id>/cancellations')
    @login_required
    @view
    def api_cancellations(invoice_id):return mutation(service.cancel_invoice,invoice_id)

    @bp.post('/<int:invoice_id>/review')
    @login_required
    @view
    def api_review(invoice_id):return mutation(service.review_invoice,invoice_id)
