"""Existing Invoice blueprint endpoints for the Operations register."""
from time import perf_counter
from flask import current_app, jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from SIERRA_HEALTHCARE.app.core.security import permission_required, module_permissions
from SIERRA_HEALTHCARE.app.core.presentation_preferences import PreferenceConflict
from SIERRA_HEALTHCARE.app.extensions import db
from . import operations_services as service
from .services import InvoiceValidationError

FILTER_KEYS=('action_required','sublist','q','operation_type','po_number','area','facility','facility_name','date_from','date_to','cancelled_from','cancelled_to','cancelled_by','cancelled_status','gr_status','workflow_status','next_action','next_action_key','payment_status','cancellation_status','delivery_status','queue','sort','page','per_page','status','missing','receipt','currency','selected','view','option_kind','option_q')
MUTATION_CONTEXT_KEYS=frozenset(('sublist','view_filters','visible_ids'))


def valid_filter_context(supplied):
    from SIERRA_HEALTHCARE.app.core.register_choices import FIELDS
    return isinstance(supplied, dict) and all(
        isinstance(value, (str, int, float, type(None))) or
        (key in FIELDS and isinstance(value, list) and all(isinstance(v, str) for v in value))
        for key, value in supplied.items())


def filters():
    result={key:request.args.get(key,'') for key in FILTER_KEYS}
    from SIERRA_HEALTHCARE.app.core.register_choices import multivalues
    result.update(multivalues(request.args))
    if not result['payment_status'] and request.args.get('paid') in ('yes','no'):
        result['payment_status']='PAID' if request.args['paid']=='yes' else 'UNPAID'
    if 'asn' in request.args and request.args.get('asn')=='' and not result['missing']:
        result['missing']='asn'
    return result


def preferences(sublist,payload=None):
    from SIERRA_HEALTHCARE.app.core.side_cards import definition,configuration,save_configuration
    key='invoices.list_invoices' if sublist in ('all','mixed') else 'invoices.'+sublist
    if payload is not None:return save_configuration(current_user,key,payload)
    return configuration(current_user,definition(current_user,key))


def bootstrap(sublist='all',full_view=False,detail_id=None):
    sublist=service.normalize_sublist(sublist)
    selected=str(detail_id) if detail_id is not None else request.args.get('selected') or request.args.get('invoice_id') or request.args.get('selected_invoice')
    if selected and not str(selected).isdigit():selected=None
    from SIERRA_HEALTHCARE.app.core.workspaces import workspace_url_for
    return {'sublist':sublist,'full_view':full_view,'detail_page':detail_id is not None,'selected_id':selected,'user_id':str(current_user.id),
        'operations':[dict(op,url=url_for('invoices.'+key)) for key,op in service.OPERATION_BY_KEY.items() if key not in ('mixed','other_po')]+
            [{'key':'cancelled','label':'Cancelled Invoices','workflow':'cancelled','url':url_for('invoices.cancelled')}],
        'permissions':service.permissions(current_user),'filters':filters(),
        'main_stage_for_detail':service.reference_rules.MAIN_STAGE_FOR_DETAIL,
        'main_stage_options':service.next_action_options('all'),
        'urls':{'list':url_for('invoices.api_list'),'preferences':url_for('invoices.api_preferences'),
            'summary':url_for('invoices.api_summary'),'filter_options':url_for('invoices.api_filter_options'),
            'history_template':url_for('invoices.api_history',invoice_id=0).replace('/0/','/{id}/'),
            'connections_template':url_for('invoices.api_connections',invoice_id=0).replace('/0/','/{id}/'),
            'amend_template':url_for('invoices.amend_invoice',invoice_id=0).replace('/0/','/{id}/'),
            'pdf_template':url_for('invoices.invoice_pdf',invoice_id=0).replace('/0/','/{id}/'),
            'full_detail_template':url_for('invoices.invoice_full_detail',invoice_id=0).replace('/0/','/{id}/'),
            'operations_module':workspace_url_for('auth.module_hub',module_key='operations'),
            'view_preferences':url_for('invoices.api_view_preferences'),
            'export':url_for('invoices.export_invoices'),'detail_template':url_for('invoices.api_detail',invoice_id=0).replace('/0/','/{id}/'),
            **{key+'_template':url_for('invoices.api_'+key,invoice_id=0).replace('/0/','/{id}/') for key in ('gr','workflow','remarks','cancellations','delete','review')},
            'remark_remove_template':url_for('invoices.api_remark_remove',invoice_id=0,remark_id=1).replace('/0/','/{id}/').replace('/1/remove','/{remark_id}/remove'),
            'remark_edit_template':url_for('invoices.api_remark_edit',invoice_id=0,remark_id=1).replace('/0/','/{id}/').replace('/1/edit','/{remark_id}/edit'),
            'remarks_read_template':url_for('invoices.api_remarks_read',invoice_id=0).replace('/0/','/{id}/'),
            'add':url_for('invoices.add_invoice'),'bulk':url_for('invoices.bulk_entry'),'all':url_for('invoices.list_invoices')}}


def render_register(sublist=None,*,detail_id=None):
    sublist=service.normalize_sublist(sublist or request.args.get('sublist'))
    full_view=request.endpoint=='invoices.full_view' or request.args.get('view')=='full'
    context={}
    if detail_id is not None:
        # The selected-invoice page shares the exact preview component. Only
        # local register state is carried back; no caller-controlled redirect.
        from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
        return_filters={key:value for key,value in filters().items() if value and key not in ('option_kind','option_q')}
        return_filters.update(sublist=sublist,selected=str(detail_id))
        return_url=url_for('invoices.list_invoices',**return_filters)
        # The global Back action belongs to the authorized parent module. The
        # selected invoice has its own local return-to-register action.
        context['invoice_register_return_url']=return_url
    return render_template('invoices/list.html',invoice_workspace_bootstrap=bootstrap(sublist,full_view,detail_id),
        invoice_permissions=module_permissions(current_user,'invoices'),money_hidden=service.permissions(current_user)['money_hidden'],
        filters=filters(),full_view=full_view,invoice_detail_page=detail_id is not None,**context),200,{'Cache-Control':'no-store, private'}


def register_routes(bp):
    view=permission_required('invoices','view')
    for key,_,_ in (*service.OPERATIONS,('cancelled','Cancelled Invoices','cancelled')):
        def sublist_view(_key=key):return render_register(_key)
        bp.add_url_rule('/'+key.replace('_','-'),endpoint=key,view_func=login_required(view(sublist_view)),methods=['GET'])

    def fail(exc,status):
        db.session.rollback()
        return jsonify(ok=False,error=str(exc)),status,{'Cache-Control':'no-store, private'}

    def read_response(kind,load):
        started=perf_counter();status=200
        try:
            # Match the existing Action Required read-projection convention.
            # This expires with this request's transaction; it changes neither
            # database settings nor worker, pool or timeout configuration.
            db.session.execute(text('SET LOCAL jit = off'))
            if kind == 'remarks':db.session.execute(text("SET LOCAL statement_timeout = '8s'"))
            data=load()
        except InvoiceValidationError as exc:
            db.session.rollback();data={'ok':False,'error':str(exc)};status=400
        except PermissionError as exc:
            db.session.rollback();data={'ok':False,'error':str(exc)};status=403
        except SQLAlchemyError as exc:
            db.session.rollback();status=503
            code=getattr(getattr(exc,'orig',None),'sqlstate',None)
            # Never include SQL parameters, invoice references or customer data.
            current_app.logger.warning('invoice_read_failed kind=%s timeout=%s sqlstate=%s elapsed_ms=%.1f',
                kind,code=='57014',code or 'unknown',(perf_counter()-started)*1000)
            data={'ok':False,'error':'This invoice '+kind.replace('_',' ')+' could not be loaded. Please retry this section.'}
        elapsed=(perf_counter()-started)*1000
        if elapsed>=1000 and status==200:
            current_app.logger.info('invoice_read_slow kind=%s elapsed_ms=%.1f',kind,elapsed)
        return jsonify(data),status,{'Cache-Control':'no-store, private','Server-Timing':f'invoice_{kind};dur={elapsed:.1f}'}

    @bp.get('/api/list')
    @login_required
    @view
    def api_list():
        return read_response('list',lambda:service.list_data(current_user,filters(),
            preferences(service.normalize_sublist(request.args.get('sublist')))))

    @bp.get('/api/summary')
    @login_required
    @view
    def api_summary():return read_response('summary',lambda:service.summary_data(current_user,filters()))

    @bp.get('/api/filter-options')
    @login_required
    @view
    def api_filter_options():
        options = dict(filters(), _choice=request.args.get('_choice'), _choice_page=request.args.get('_choice_page'))
        return read_response('filter_options', lambda: service.filter_options_data(current_user, options))

    @bp.get('/<int:invoice_id>/api')
    @login_required
    @view
    def api_detail(invoice_id):
        if request.args.get('_folio') == 'invoice':
            from apex_runtime.mobile_documents import invoice_view
            return read_response('items',lambda:invoice_view('healthcare', invoice_id))
        return read_response('detail',lambda:dict(ok=True,invoice=service.detail_data(current_user,invoice_id,request.args.get('sublist','all'))))

    @bp.get('/<int:invoice_id>/api/history')
    @login_required
    @view
    def api_history(invoice_id):return read_response('history',lambda:service.history_data(current_user,invoice_id,request.args.get('cursor')))

    @bp.get('/<int:invoice_id>/api/connections')
    @login_required
    @view
    def api_connections(invoice_id):return read_response('connections',lambda:service.connections_data(current_user,invoice_id))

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
            if 'sublist' in payload and not isinstance(payload['sublist'],str):
                raise InvoiceValidationError('The current invoice sublist must be valid text.')
            sublist=service.normalize_sublist(payload.get('sublist') or request.args.get('sublist','all'))
            visible=payload.get('visible_ids',[])
            if not isinstance(visible,list) or len(visible)>500:
                raise InvoiceValidationError('At most 500 visible invoice identities may be refreshed.')
            if any(type(value) not in (int,str) for value in visible):
                raise InvoiceValidationError('Visible invoice identities must be exact integer IDs.')
            visible=[str(service.integer(value,'Visible invoice ID')) for value in visible]
            payload={**payload,'visible_ids':visible}
            inline=True
            before=None
            related_before={}
            aggregate_ids=aggregate_before=None
            if inline:
                supplied=payload.get('view_filters',{})
                if not valid_filter_context(supplied):
                    raise InvoiceValidationError('The current invoice filters must be a valid form.')
                current_filters={key:supplied.get(key,'') for key in FILTER_KEYS}
                current_filters['sublist']=sublist
                # Validate filters and capture the previous visible state before
                # a write. Both projections are bounded to this invoice ID.
                before=service.listing_state(current_user,invoice_id,current_filters)
                if handler is service.update_workflow and 'marketplace' in before['card'].get('workflow_families',()):
                    grants=service.permissions(current_user)
                    if not any(grants[key] for key in ('workflow','payment','gr')):
                        raise PermissionError('You do not have permission to update this invoice workflow.')
                    service._require_version(payload)
                    # Resolve shared membership only after the canonical PO-first
                    # locks. A concurrent invoice may have just created the same
                    # submission while this request was waiting for its PO.
                    service._load_invoice(current_user,invoice_id,lock=True,
                        expected_version=payload['expected_version'])
                    before=service.listing_state(current_user,invoice_id,current_filters)
                    related_ids,aggregate_ids=service.marketplace_listing_targets(invoice_id,payload)
                    from .register_services import listing_states
                    related_before=listing_states(current_user,related_ids,current_filters)
                    aggregate_before=service.listing_aggregate_state(current_user,aggregate_ids,current_filters)
            # UI refresh context is validated independently of business edits.
            # Review and deletion retain their strict service allowlists.
            business_payload=({key:value for key,value in payload.items() if key not in MUTATION_CONTEXT_KEYS}
                if handler in (service.review_invoice,service.delete_invoice) else payload)
            invoice=handler(current_user,invoice_id,business_payload)
            db.session.flush()
            data=service.detail_data(current_user,invoice_id,sublist)
            result=dict(ok=True,message='Saved successfully.',invoice=data,version=int(invoice.workflow_version))
            if inline:
                after=service.listing_state(current_user,invoice_id,current_filters)
                result['listing']={'matches':after['matches'],'matched_before':before['matches'],
                    'card':after['card'],'previous_card':before['card'],
                    'summary_before':before['summary'],'summary_after':after['summary']}
                related=[]
                if related_before:
                    from .register_services import listing_states
                    related_after=listing_states(current_user,related_before,current_filters)
                for identity,old in related_before.items():
                    current=related_after[identity]
                    if current!=old:
                        related.append({'matches':current['matches'],'matched_before':old['matches'],
                            'card':current['card'],'previous_card':old['card'],
                            'summary_before':old['summary'],'summary_after':current['summary']})
                result['related_listings']=related
                if aggregate_ids is not None:
                    result['aggregate_updates']={'before':aggregate_before,
                        'after':service.listing_aggregate_state(current_user,aggregate_ids,current_filters)}
                if (handler in (service.cancel_invoice,service.delete_invoice) and
                        (getattr(invoice,'_cancellation_replayed',False) or getattr(invoice,'_deletion_replayed',False))):
                    result['replayed']=True
                    result['listing_absolute']=service.listing_absolute_state(current_user,current_filters)
            db.session.commit()
            return jsonify(result)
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

    def remark_mutation(handler,invoice_id,remark_id=None):
        # Independent text edits need no register, delivery, stock, financial or
        # workflow projection. Keep the entire edit + linked audit atomic.
        payload=request.get_json(silent=True)
        if not isinstance(payload,dict):return fail(InvoiceValidationError('A valid JSON form is required.'),400)
        try:
            db.session.execute(text("SET LOCAL statement_timeout = '8s'"))
            db.session.execute(text("SET LOCAL lock_timeout = '4s'"))
            invoice=(handler(current_user,invoice_id,payload) if remark_id is None else
                handler(current_user,invoice_id,remark_id,payload))
            db.session.flush()
            from .remarks import read
            result=read(current_user,invoice_id,invoice=invoice)
            result['message']='Remarks saved.'
            db.session.commit()
            return jsonify(result)
        except PermissionError as exc:return fail(exc,403)
        except InvoiceValidationError as exc:return fail(exc,400)
        except IntegrityError:return fail(InvoiceValidationError('This remark changed concurrently. Refresh Remarks and retry.'),409)
        except SQLAlchemyError as exc:
            code=getattr(getattr(exc,'orig',None),'sqlstate',None)
            current_app.logger.warning('invoice_remark_save_failed sqlstate=%s',code or 'unknown')
            message=('Another transaction is updating this invoice. Your remark draft is preserved; retry when it finishes.'
                if code in {'55P03','57014','40001','40P01'} else
                'The database could not complete this remark save. Your draft is preserved; retry or contact your Administrator if this continues.')
            return fail(InvoiceValidationError(message),503)

    @bp.get('/<int:invoice_id>/api/remarks')
    @login_required
    @view
    def api_remarks_read(invoice_id):
        from .remarks import read
        return read_response('remarks',lambda:read(current_user,invoice_id))

    @bp.post('/<int:invoice_id>/remarks')
    @login_required
    @view
    def api_remarks(invoice_id):return remark_mutation(service.add_remark,invoice_id)

    @bp.post('/<int:invoice_id>/remarks/<int:remark_id>/edit')
    @login_required
    @view
    def api_remark_edit(invoice_id,remark_id):
        return remark_mutation(service.edit_remark,invoice_id,remark_id)

    @bp.post('/<int:invoice_id>/remarks/<int:remark_id>/remove')
    @login_required
    @view
    def api_remark_remove(invoice_id,remark_id):
        return remark_mutation(service.remove_remark,invoice_id,remark_id)

    @bp.post('/<int:invoice_id>/cancellations')
    @login_required
    @view
    def api_cancellations(invoice_id):return mutation(service.cancel_invoice,invoice_id)

    @bp.post('/<int:invoice_id>/delete')
    @login_required
    @view
    def api_delete(invoice_id):return mutation(service.delete_invoice,invoice_id)

    @bp.post('/<int:invoice_id>/review')
    @login_required
    @view
    def api_review(invoice_id):return mutation(service.review_invoice,invoice_id)
