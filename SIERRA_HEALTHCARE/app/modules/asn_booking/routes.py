from apex_runtime.action_registry import destination as action_destination
from io import BytesIO
from math import ceil
from flask import Blueprint,render_template,request,jsonify,send_file,current_app,abort,url_for
from flask_login import current_user,login_required
from sqlalchemy import select,func,or_
from itsdangerous import URLSafeTimedSerializer,BadSignature
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.core.workflow_http import body,commit_result,install_errors
from SIERRA_HEALTHCARE.app.core.security import admin_required, module_permissions
from SIERRA_HEALTHCARE.app.core.excel import xlsx_multi_sheet_response_bytes
from SIERRA_HEALTHCARE.app.core import presentation_preferences as preferences
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .models import ASNBooking,STATUSES,MANUAL_STATUSES,INITIAL_STATUSES
from . import services,excel,editor,choices
from .access import is_healthcare_admin, require_action, require_clear_allocation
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
    result['clear_allocation'] = result['allocate'] and is_healthcare_admin(current_user)
    return result
def signer():return URLSafeTimedSerializer(current_app.secret_key,salt='asn-preview-0216')
def _po_filters(args):
    return services.line_filters(args)


def listing(args=None):
    if args is None:
        args = request.args
    stmt=services.visible_header_statement(current_user, **_po_filters(args))
    if 'exact_asn' in request.args:
        raw = request.args.get('exact_asn','')
        if not raw.isascii() or not raw.isdigit() or len(raw)>19 or not 0 < int(raw) < 2**63:
            abort(404)
        stmt = stmt.where(ASNBooking.id == int(raw))
    if 'quick_jump' in request.args:
        from apex_runtime.quick_jump import asn_filter
        stmt=asn_filter(stmt,ASNBooking)
    if args.get('q'):
        pattern='%'+args['q']+'%'
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import source_invoice_rows_subquery
        invoices=source_invoice_rows_subquery('asn_invoice_search',user=current_user,invoice_pattern=pattern)
        stmt=stmt.where(or_(ASNBooking.asn_number.ilike(pattern),ASNBooking.proforma_number.ilike(pattern),
            ASNBooking.id.in_(select(invoices.c.header_id))))
    if args.get('status'):
        from .status import status_rows,filter_value
        states=status_rows(stmt.with_only_columns(ASNBooking.id).order_by(None))
        stmt=stmt.where(ASNBooking.id.in_(select(states.c.id).where(states.c.status==filter_value(args['status']))))
    return action_destination((stmt.order_by(ASNBooking.id.asc() if args.get('order')=='oldest' else ASNBooking.id.desc())), 'asn', ASNBooking.id)
@bp.get('/')
def index():
    if request.args.get('_facets') == '1':
        from SIERRA_HEALTHCARE.app.core.facets import Facet, render_facets
        from .status import status_rows

        field = request.args.get('_facet_fields')
        if field in choices.FIELDS and '_choice_page' in request.args:
            return choices.page(current_user, listing, field)

        # Existing clients may still request several facets in one response.
        # Restore the repeated keys after the generic facet metadata projection.
        def repeated(args, omitted=None):
            return {**args, **{key: request.args.getlist(key) for key in choices.FIELDS
                               if key != omitted}}

        def matching_statuses(args):
            ids = listing(repeated(args)).with_only_columns(ASNBooking.id).order_by(None)
            states = status_rows(ids)
            return select(states.c.status.label('value'), states.c.status.label('label')).distinct()

        def options(args, key):
            return choices.option_statement(current_user, listing, key, repeated(args, key),
                                            request.args.get('_find_' + key, '').strip())

        return render_facets(lambda args: listing(repeated(args)), {
            'status': Facet(query=matching_statuses),
            'facility_name': Facet(query=lambda args: options(args, 'facility_name')),
            'item_id': Facet(query=lambda args: options(args, 'item_id')),
        }, disable_jit=True, symmetric=True)
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    stmt=listing();total=int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())))
    pages=max(1,ceil(total/per_page));page=min(pages,max(1,request.args.get('page',1,type=int) or 1))
    from .listing import card_payloads
    filters = _po_filters(request.args)
    rows=card_payloads(current_user,db.session.scalars(stmt.limit(per_page).offset((page-1)*per_page)), line_filters=filters)
    selected = choices.selected_labels(current_user, filters)
    prefs=preferences.read(current_user,'cards','operations.asn_booking')
    display_statuses=tuple(value for state in STATUSES for value in (('Partially Delivered',state) if state=='Delivered' else (state,)))
    back = None
    if 'exact_asn' in request.args:
        from ..delivery_requests.routes import _request_return_url
        back = _request_return_url(warehouse=False)
    return render_template('asn_booking/index.html',request_back=back,selected_choices=selected,rows=rows,page=page,pages=pages,total=total,statuses=display_statuses,rights=rights(),prefs=prefs)

@bp.get('/summary')
def summary():
    from .status import status_rows
    count_base=status_rows(listing().with_only_columns(ASNBooking.id).order_by(None))
    counts=dict(db.session.execute(select(count_base.c.status,func.count()).group_by(count_base.c.status)).all())
    display_statuses=tuple(value for state in STATUSES for value in (('Partially Delivered',state) if state=='Delivered' else (state,)))
    return render_template('asn_booking/_summary.html', statuses=display_statuses, status_counts=counts)
@bp.get('/new')
def new():
    require_action(current_user,'create')
    return render_template('asn_booking/new.html',statuses=INITIAL_STATUSES)
@bp.get('/lookup')
def lookup():
    require_action(current_user,'create')
    line=services.resolve_line(current_user,request.args.get('po_number'),request.args.get('line_number'))
    data=services.canonical.booking_line_payload(line)
    # Keep the combined label and numeric balance for already-open tabs.
    return jsonify(ok=True, line={
        'id': str(line.id), 'po_number': data['po_number'], 'line_number': data['line_number'],
        'item': f'{line.item.item_name} - {line.item.item_code}',
        'item_name': data['product_name'], 'item_code': data['item_code'], 'area': line.area,
        'available': data['remaining'], 'remaining_qty': str(data['remaining']),
    })
@bp.get('/<int:asn_id>')
def detail(asn_id):
    permissions=rights()
    row=editor.view(current_user,services.get_header(current_user,asn_id),permissions)
    return render_template('asn_booking/detail.html',row=row,rights=permissions,statuses=STATUSES,page_navigation=None,warehouses=db.session.scalars(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code)))

@bp.post('/<int:asn_id>/review')
def review(asn_id):
    from .review import confirm_review
    return commit_result(confirm_review(current_user,asn_id,body()))

@bp.get('/<int:asn_id>/history')
def history(asn_id):
    from .history import status_history
    asn=services.get_header(current_user,asn_id)
    after=services.whole(request.args.get('after'),'History cursor') if request.args.get('after') else None
    events=status_history(asn,user=current_user,after_id=after,limit=101)
    more=len(events)>100;events=events[:100]
    return render_template('asn_booking/_history.html',events=events,
        next_url=url_for('asn_booking.history',asn_id=asn.id,after=events[-1]['id']) if more else None,
        asn_id=asn.id)

@bp.get('/<int:asn_id>/lines')
def lines_page(asn_id):
    row=editor.view(current_user,services.get_header(current_user,asn_id),rights(),
        line_page=request.args.get('line_page',1,type=int) or 1)
    from hmac import compare_digest
    if not compare_digest(str(request.args.get('snapshot') or ''),row['snapshot']):
        return jsonify(ok=False,message='This ASN changed after it was opened. Reload and review its current lines before continuing.'),409
    return jsonify(ok=True,lines=row['lines'],line_page=row['line_page'],line_next_page=row['line_next_page'],
        rows_html=render_template('asn_booking/_line_rows.html',row=row,compact=request.args.get('compact')=='1',
            show_remarks=request.args.get('schedule')!='1'),
        history_html=render_template('asn_booking/_released_rows.html',row=row))

@bp.post('/<int:asn_id>/reopen')
def reopen(asn_id):
    from .reopening import reopen as perform_reopen
    return commit_result(perform_reopen(current_user,asn_id,body()))

@bp.post('/<int:asn_id>/update')
def update(asn_id):return commit_result(editor.update(current_user,asn_id,body()))

@bp.post('/<int:asn_id>/edit-sources')
def edit_sources(asn_id):return jsonify(ok=True,**editor.preview_sources(current_user,asn_id,body()))
@bp.get('/<int:asn_id>/preview')
def preview(asn_id):
    permissions=rights()
    header=services.get_header(current_user,asn_id)
    row=editor.view(current_user,header,permissions)
    template='asn_booking/preview.html'
    schedule_context = {}
    if request.args.get('schedule') == '1':
        authorize(current_user, 'operations_booked_qty')
        from SIERRA_HEALTHCARE.app.modules.operations.schedule_lifecycle_projection import schedule_history
        schedule_context = {'schedule_history': schedule_history(current_user, 'ASN', asn_id),
                            'schedule_history_key': 'asn:' + str(asn_id)}
    elif request.args.get('after_edit') == 'detail':
        template='asn_booking/_editor.html'
    elif request.args.get('after_edit') == 'compact':
        # The applied line filters may narrow this card's totals. Do not
        # repeat the register search or count the other ASNs after a save.
        filters = _po_filters(request.args)
        if any(filters.values()):
            from .listing import card_payloads
            card = next(iter(card_payloads(current_user, [header], line_filters=filters)), None)
        else:
            card = row
        schedule_context['refreshed_card'] = card
    response=current_app.make_response(render_template(template,row=row,rights=permissions,
        warehouses=list(db.session.scalars(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code))),
        **schedule_context))
    response.headers['X-APEX-Preview-Record']='asn:'+str(asn_id);response.headers['X-APEX-Workspace']='healthcare';return response
@bp.post('/create')
def create():return commit_result(services.create_asns(current_user,body()))
@bp.post('/<int:asn_id>/date')
def date(asn_id):return commit_result(services.change(current_user,asn_id,body(),'date'))
@bp.post('/<int:asn_id>/closure-preview')
def closure_preview(asn_id):
    from .lifecycle import preview_closure
    return jsonify(ok=True,**preview_closure(current_user,asn_id,body()))

@bp.post('/<int:asn_id>/status')
def status(asn_id):return commit_result(services.change(current_user,asn_id,body(),'status'))
@bp.post('/<int:asn_id>/allocate')
def allocate(asn_id):return commit_result(services.allocate(current_user,asn_id,body()))
@bp.get('/<int:asn_id>/sources')
def sources(asn_id):
    require_action(current_user,'allocate');asn=services.get_header(current_user,asn_id)
    services.stock_lifecycle.guard_asn(asn)
    bid=request.args.get('booking_id',type=int);booking=next((b for b in services.visible_bookings(current_user,asn.id,booking_ids=[bid]) if b.id==bid),None)
    if booking is None:raise PermissionError('Booking line is outside your authorized scope.')
    if asn.status!='Approved' or booking.status!='AWAITING_DELIVERY':raise ValueError('Approve the ASN before selecting stock.')
    services.validate_asn_line(booking.operations_entry)
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.queries import matching_source_rows,serialize_source
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.rules import fefo_proposal
    wid=services.whole(request.args.get('warehouse_id'),'Warehouse');rows=matching_source_rows(wid,[booking.item_id],actor=current_user);remaining=int(booking.physical_delivery_qty)-services.allocation_total(booking)
    proposed,shortfall=fefo_proposal(rows,remaining) if remaining>0 else ([],0)
    page=max(1,request.args.get('page',1,type=int) or 1)
    return jsonify(ok=True,rows=[serialize_source(r) for r in rows[(page-1)*10:page*10]],page=page,pages=max(1,ceil(len(rows)/10)),remaining=remaining,available=sum(int(r['available_qty']) for r in rows),proposal=[serialize_source(r) for r in proposed],shortfall=shortfall)
@bp.get('/template.xlsx')
def template():
    require_action(current_user,'upload')
    return send_file(BytesIO(excel.template()),as_attachment=True,download_name='ASN_Booking_Template_0386.xlsx')
@bp.get('/upload')
def upload():
    require_action(current_user,'upload');return render_template('asn_booking/upload.html')
@bp.post('/upload/preview')
def upload_preview():
    require_action(current_user,'upload')
    file=request.files.get('file')
    if not file:raise ValueError('Choose the ASN Excel workbook.')
    rows=excel.parse(file.read(5*1024*1024+1));groups,results=services.validate_rows(current_user,rows,action='upload')
    from .excel_import import summary
    counts=summary(results)
    closures=sum(1 for g in groups.values() if g.get('_impact'))
    valid=bool(results) and all(r['ok'] for r in results)
    token=signer().dumps({'actor':current_user.id,'rows':rows,'closures':closures}) if valid else None
    preview_token=URLSafeTimedSerializer(current_app.secret_key,salt='asn-preview-pages-0281').dumps(
        {'actor':current_user.id,'results':results,'asn_count':sum(counts.values()),'counts':counts,'valid':valid})
    return jsonify(ok=True,rows=results[:100],total=len(results),page=1,pages=max(1,ceil(len(results)/100)),
        asn_count=sum(counts.values()),counts=counts,closures=closures,valid=valid,token=token,preview_token=preview_token)
@bp.post('/upload/preview-page')
def upload_preview_page():
    require_action(current_user,'upload');data=body()
    try:
        saved=URLSafeTimedSerializer(current_app.secret_key,salt='asn-preview-pages-0281').loads(
            data.get('preview_token',''),max_age=1800)
    except BadSignature:raise ValueError('Import preview expired or changed. Upload and preview again.') from None
    if saved.get('actor')!=current_user.id:raise PermissionError('This import preview belongs to another user.')
    results=saved.get('results',[]);pages=max(1,ceil(len(results)/100))
    try:page=min(pages,max(1,int(data.get('page',1))))
    except (ValueError,TypeError):raise ValueError('Choose a valid preview page.') from None
    return jsonify(ok=True,rows=results[(page-1)*100:page*100],total=len(results),page=page,pages=pages,
        asn_count=saved['asn_count'],counts=saved.get('counts'),valid=saved['valid'])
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
    if saved.get('closures') and data.get('confirm_closures') is not True:
        raise ValueError('Review and confirm the permanent ASN closures before applying.')
    return commit_result(services.create_asns(current_user,{'rows':saved['rows'],'request_key':data.get('request_key')},imported=True))
@bp.post('/preferences')
def save_preferences():
    from SIERRA_HEALTHCARE.app.core.side_cards import save_configuration
    return commit_result(save_configuration(current_user,'asn_booking.index',body()))
@bp.get('/export.xlsx')
def export():
    from .export import workbook
    from SIERRA_HEALTHCARE.app.core.timezone import business_now
    content=workbook(current_user, listing(), status_filter=request.args.get('status'), **_po_filters(request.args))
    return send_file(content,as_attachment=True,download_name='ASN_Export_'+business_now().strftime('%Y%m%d_%H%M%S')+'.xlsx')


@bp.post('/<int:asn_id>/correct-number')
def correct_number(asn_id):
    from .corrections import rename
    return commit_result(rename(current_user,asn_id,body()))


@bp.get('/<int:asn_id>/removal-review')
def removal_review(asn_id):
    from ..guarantee_letters.models import GuaranteeLetterASN as Link, GuaranteeLetter
    from ..delivery_requests.models import DeliveryRequest
    require_action(current_user,'cancel')
    a=services.get_header(current_user,asn_id,manage=True)
    rows=services.visible_bookings(current_user,asn_id)
    refs=list(db.session.scalars(select(GuaranteeLetter.reference).join(Link,Link.letter_id==GuaranteeLetter.id)
        .where(Link.asn_id==a.id)))
    if a.header.source_delivery_request_id:
        refs.append(db.session.get(DeliveryRequest,a.header.source_delivery_request_id).request_ref)
    allocations=services.allocation_totals(rows)
    return jsonify(snapshot=editor.snapshot(a,rows),number=a.asn_number,links=refs,
        lines=[dict(po=b.operations_entry.order.external_po_number,line=b.operations_entry.line_number,
        qty=str(b.booked_qty),reserved=str(allocations.get(b.id,0))) for b in rows])


@bp.post('/<int:asn_id>/delete')
def remove_booking(asn_id):
    from .corrections import remove
    return commit_result(remove(current_user,asn_id,body()))


@bp.get('/clear-allocation')
@admin_required
def clear_list():
    from . import clear_allocation
    return jsonify(ok=True, **clear_allocation.browse(current_user, request.args))


@bp.get('/clear-allocation/selection')
@admin_required
def clear_all():
    from . import clear_allocation
    return jsonify(ok=True, **clear_allocation.browse(current_user, request.args, everything=True))


@bp.post('/clear-allocation/review')
@admin_required
def clear_review():
    from . import clear_allocation
    return jsonify(ok=True, **clear_allocation.review(current_user, body()))


@bp.post('/clear-allocation/confirm')
@admin_required
def clear_confirm():
    from . import clear_allocation
    return commit_result(clear_allocation.confirm(current_user, body()))


@bp.get('/clear-allocation/cards')
@admin_required
def clear_cards():
    """Only cards still on screen, using the register's applied PO/line filters."""
    from .listing import card_payloads
    require_clear_allocation(current_user)
    ids = request.args.getlist('affected')
    if len(ids) > 500:
        raise ValueError('Refresh the visible ASN page.')
    keys = [services.whole(value, 'ASN') for value in ids]
    filters = _po_filters(request.args)
    headers = db.session.scalars(services.visible_header_statement(current_user, **filters)
                                 .where(ASNBooking.id.in_(keys)))
    rows = card_payloads(current_user, headers, line_filters=filters)
    return jsonify(ok=True, cards=[render_template('asn_booking/_card.html', row=row) for row in rows])
