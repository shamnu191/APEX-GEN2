"""Route and atomically answer ASN work without transferring booking ownership."""
from collections import defaultdict
from datetime import timedelta
from functools import wraps
from io import BytesIO
from flask import jsonify, render_template, request, url_for, send_file, abort, redirect, flash
from flask_login import login_required, current_user
from itsdangerous import URLSafeTimedSerializer, BadSignature
from sqlalchemy import select, or_, func
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.exc import IntegrityError, OperationalError

from ...core.audit import add_audit_event
from ...core.models import User
from ...core.security import module_permissions
from ...core.timezone import business_today, utcnow
from ...extensions import db
from ...independent.tokens import business_signing_key
from ..operations.models import OperationsOrder as PO, OperationsOrderLine as Entry, OperationsBooking as Booking
from ..asn_booking.models import ASNBooking
from . import coordinator_booking as work
from .coordinator_models import AsnTask, AsnResult, current_task, pending_scope
from .approval_services import has_full_request_scope, _scoped_recipient_ids
from .delivery_timing import format_delivery_window
from .models import DeliveryRequest as D, DeliveryRequestLine as L
from .locking import lock_request_po_scope
from .models import current_cycle_offer
from .request_quantities import response_requested_quantity
from .routes import bp
from .workflow_notifications import emit_event

PERMISSION = 'operations_asn_requests'
PENDING = 'PENDING_ASN_BOOKING'


def _audit(row, actor, action, summary, **meta):
    add_audit_event(module='delivery_requests', action=action, actor_id=actor.id,
                    summary=summary, entity_type='delivery_request', entity_id=row.id,
                    reference=row.request_ref, metadata=dict(cycle=row.workflow_cycle, **meta))


def start_task(row, actor, source='REQUEST'):
    task = AsnTask(request_id=row.id, cycle=row.workflow_cycle, source=source, actor_id=actor.id)
    db.session.add(task)
    db.session.flush()
    db.session.expire(row, ['asn_task'])
    _audit(row, actor, 'asn_request_created', 'ASN request registered', source=source, task=str(task.id))
    return task


def submit_requester_asn(row, actor, *, remarks=None):
    """Hand off only validated original intake, with the request already locked or new."""
    from .services import DeliveryRequestValidationError
    if (not actor.is_active or actor.access_status != 'ACTIVE' or actor.must_change_password
            or row.requested_by_user_id != actor.id or not row.is_po_delivery
            or row.status == PENDING or not route_approved(row, actor, direct=True, remarks=remarks)):
        raise DeliveryRequestValidationError('The ASN request could not be routed. Refresh and review it before retrying.')


def route_approved(row, actor, *, direct=False, remarks=None):
    task = current_task(row)
    if not task or task.answered_at:
        return False
    if row.status == PENDING:
        return not direct
    previous = row.status
    if direct:
        if task.source != 'REQUEST' or task.actor_id != actor.id:
            return False
        row.approval_required = False
    row.status = PENDING
    row.updated_at = utcnow()
    for line in row.lines:
        if response_requested_quantity(line):
            line.status = PENDING
    db.session.flush()
    from ..notifications.services import eligible_user_ids_for_permission
    recipients = _scoped_recipient_ids(eligible_user_ids_for_permission(PERMISSION, capability='edit'), row, ready_only=direct)
    emit_event(event_code='DELIVERY_REQUEST_ASN_PENDING' if direct else 'DELIVERY_REQUEST_FIRST_APPROVED', user_ids=recipients,
               title='Pending ASN Booking', permission_key=PERMISSION, capability='edit',
               message=f'{row.request_ref} is ready for an ASN response.', source_type='DELIVERY_REQUEST',
               source_id=row.id, target_action='DELIVERY_ASN_REQUEST', event_key=f'asn-queue:{task.id}',
               reference=row.request_ref, actor_user_id=actor.id)
    _audit(row, actor, 'asn_request_routed',
           'Request sent directly to ASN Booking Request' if direct else 'Sent to ASN Booking Request',
           task=str(task.id), source=task.source, previous_status=previous, status=row.status,
           approval_required=row.approval_required, remarks=remarks)
    return True


def _ensure(actor, respond=False):
    grant = module_permissions(actor, PERMISSION)
    if (not actor.is_active or actor.access_status != 'ACTIVE' or not grant.view or
            (respond and not grant.edit)):
        raise PermissionError('ASN Booking Request permission is required.')
    return grant


def api(fn):
    @wraps(fn)
    @login_required
    def wrapped(*args, **kwargs):
        try:
            result = fn(*args, **kwargs)
            if isinstance(result, dict):
                result = jsonify(result)
            result.headers['Cache-Control'] = 'private, no-store'
            return result
        except (ValueError, PermissionError) as exc:
            db.session.rollback()
            code = 403 if isinstance(exc, PermissionError) else getattr(exc, 'status_code', 400)
            return jsonify(ok=False, error=str(exc), line_id=getattr(exc,'line_id',None)), code
        except (IntegrityError, OperationalError):
            db.session.rollback()
            return jsonify(ok=False, error='The record or allocation changed. Refresh before trying again.'), 409
    return wrapped


def _key(raw):
    if not str(raw).isascii() or not str(raw).isdigit() or len(str(raw)) > 19 or not 0 < int(raw) < 2**63:
        raise ValueError('Invalid record identifier.')
    return int(raw)


def _body():
    values = request.get_json(silent=True)
    if not isinstance(values, dict):
        raise ValueError('Send a valid request.')
    return values


@bp.post('/<int:request_id>/forward-asn')
@api
def asn_forward(request_id):
    from .preparation import _authorized_request
    from .attention import actionable_predicate
    data = _body()
    if set(data) != {'cycle', 'version'}:
        raise ValueError('Only the original request can be forwarded.')
    row = _authorized_request(_key(request_id), current_user, lock=True)
    if not row.is_po_delivery or not row.lines or any(not line.operations_entry_id for line in row.lines):
        raise ValueError('Select a PO Delivery request with Sales PO lines.')
    if not db.session.scalar(select(D.id).where(D.id == row.id, actionable_predicate(current_user, 'warehouse'))):
        raise PermissionError('You cannot respond to this Warehouse request.')
    offer = current_cycle_offer(row)
    if (current_task(row) or str(row.workflow_cycle) != str(data['cycle'])
            or str(offer.version if offer else 0) != str(data['version'])):
        raise work.BookingError('The response changed. Reopen the current request.', status_code=409)
    if not any(response_requested_quantity(line) for line in row.lines):
        raise work.BookingError('All quantities were already delivered.', status_code=409)
    start_task(row, current_user, 'WAREHOUSE')
    route_approved(row, current_user)
    message = f'{row.request_ref} forwarded to ASN Booking Request.'
    db.session.commit()
    return dict(ok=True, message=message, redirect=url_for('delivery_requests.list_requests'))


def _window(row):
    return format_delivery_window(row.requested_delivery_mode, row.requested_delivery_from, row.requested_delivery_to)


def _card(row, pos):
    return dict(id=str(row.id), ref=row.request_ref, requester=row.requested_by.username,
                source='Warehouse' if row.asn_task.source == 'WAREHOUSE' else 'ASN Request',
                pos=list(dict.fromkeys(pos)), window=_window(row))


@bp.get('/operations/asn-coordinator')
@login_required
def asn_coordinator():
    if not module_permissions(current_user, PERMISSION).view:
        abort(403)
    names = ('queue','detail','stock','lookup','gl','submit')
    return render_template('delivery_requests/coordinator.html', tomorrow=(business_today()+timedelta(days=1)).isoformat(),
        endpoints={k:url_for('delivery_requests.asn_'+k) for k in names})


@bp.get('/operations/asn-coordinator/queue')
@api
def asn_queue():
    _ensure(current_user)
    search = request.args.get('q','').strip()[:200]
    stmt = select(D).where(pending_scope(current_user))
    if search:
        match = '%' + search + '%'
        po = select(L.delivery_request_id).join(Entry, Entry.id == L.operations_entry_id).join(
            PO, PO.id == Entry.operations_order_id).where(PO.external_po_number.ilike(match))
        stmt = stmt.where(or_(D.request_ref.ilike(match), D.id.in_(po),
                              D.requested_by.has(User.username.ilike(match))))
    count = int(db.session.scalar(select(func.count()).select_from(stmt.with_only_columns(D.id).subquery())))
    size = 15
    pages = max(1,(count + size - 1)//size)
    page = min(max(request.args.get('page',1,type=int),1),pages)
    rows = list(db.session.scalars(stmt.options(joinedload(D.requested_by).lazyload('*'),
        joinedload(D.asn_task)).order_by(D.updated_at.desc(), D.id.desc()).limit(size).offset((page-1)*size)))
    pos = defaultdict(list)
    if rows:
        for rid, number in db.session.execute(select(L.delivery_request_id, PO.external_po_number)
                .join(Entry, Entry.id == L.operations_entry_id).join(PO, PO.id == Entry.operations_order_id)
                .where(L.delivery_request_id.in_([r.id for r in rows])).order_by(L.id)):
            pos[rid].append(number)
    watched = request.args.get('watch')
    active = None
    if watched:
        active = bool(db.session.scalar(select(D.id).where(D.id == _key(watched), pending_scope(current_user))))
    return dict(ok=True, total=count, pages=pages, page=page, active=active,
                rows=[_card(r,pos[r.id]) for r in rows])


def _load(rid, lock=False):
    stmt = select(D).where(D.id == rid, pending_scope(current_user)).options(
        selectinload(D.lines).joinedload(L.item),
        selectinload(D.lines).joinedload(L.operations_entry).joinedload(Entry.order),
        joinedload(D.requested_by).lazyload('*'), joinedload(D.asn_task))
    if lock:
        stmt = stmt.with_for_update(of=D).execution_options(populate_existing=True)
    row = db.session.scalar(stmt)
    if row is None or not row.asn_task or row.asn_task.answered_at:
        raise work.BookingError('Request answered, cancelled or outside your access. Refresh the queue.', status_code=409)
    return row


def _identity(row):
    return [current_user.id, row.id, row.workflow_cycle, row.asn_task.id, row.updated_at.isoformat(),
            [[l.id,l.operations_entry_id,l.item_id,l.requested_qty] for l in row.lines]]


def _signer():
    return URLSafeTimedSerializer(business_signing_key(), salt='coordinator-review-0391')


def _check(row, token):
    try:
        if isinstance(token,str) and _signer().loads(token,max_age=43200) == _identity(row):
            return
    except BadSignature:
        pass
    raise work.BookingError('Request changed. Reopen the request and review its lines.', status_code=409)


def _line_info(line):
    entry = line.operations_entry
    return dict(id=str(line.id), po=entry.order.external_po_number, line=entry.line_number,
                item=line.item.item_name, code=line.item.item_code, requested=str(line.requested_qty),
                outstanding=str(response_requested_quantity(line)),
                uom={'H87':'PCS','GRM':'g','KGM':'kg','LTR':'L','MLT':'mL'}.get(line.item.stock_uom,line.item.stock_uom or ''))


@bp.get('/operations/asn-coordinator/detail')
@api
def asn_detail():
    rights = _ensure(current_user)
    row = _load(_key(request.args.get('request_id')))
    if not row.lines or any(not l.operations_entry_id for l in row.lines):
        raise ValueError('This record has no eligible Sales PO lines.')
    lines = [_line_info(l) for l in row.lines if response_requested_quantity(l)]
    flags = work.options(current_user)
    data = _card(row, [l['po'] for l in lines])
    data.update(remarks=row.remarks or '', lines=lines, version=_signer().dumps(_identity(row)),
                can_respond=rights.edit, can_new=flags['create'], can_share=flags['existing'],
                can_approve=flags['approve'], can_gl=flags['gl'])
    return dict(ok=True, request=data)


def _selected(data):
    _ensure(current_user, True)
    row = _load(_key(data.get('request_id')))
    if request.method == 'POST':
        _check(row, data.get('version'))
    line_key = _key(data.get('line_id'))
    line = next((l for l in row.lines if l.id == line_key), None)
    if line is None or not response_requested_quantity(line):
        raise ValueError('Choose a line on this request.')
    return row, line


@bp.get('/operations/asn-coordinator/stock')
@api
def asn_stock():
    row,line = _selected(request.args)
    return work.stock(row, line, current_user, request.args)


@bp.post('/operations/asn-coordinator/lookup')
@api
def asn_lookup():
    data = _body()
    row,line = _selected(data)
    return work.lookup(row,line,current_user,data)


@bp.post('/operations/asn-coordinator/gl')
@api
def asn_gl():
    data = _body()
    row,line = _selected(data)
    for key in ('request_id','version'):
        data.pop(key)
    raw, name = work.guarantee(row,line,current_user,data)
    return send_file(BytesIO(raw) if isinstance(raw, bytes) else raw, mimetype='application/pdf',
                     as_attachment=True, download_name=name, max_age=0)


def _response_state(outcomes):
    if any(x.action == 'DIRECT' and not x.direct_request_id for x in outcomes):
        return 'ASN_EDIT_REQUIRED'
    if any(x.booking_id for x in outcomes):
        return 'ASN_RESPONDED'
    if any(x.direct_request_id for x in outcomes):
        return 'ASN_DIRECT_SENT'
    return 'ASN_DECLINED'


@bp.post('/operations/asn-coordinator/submit')
@api
def asn_submit():
    data = _body()
    _ensure(current_user, True)
    rid = _key(data.get('request_id'))
    actions = data.get('actions')
    if set(data) != {'request_id','version','actions'} or not isinstance(actions,list):
        raise ValueError('Review the response for each line.')
    _check(_load(rid),data['version'])
    work.lock_numbers(current_user,actions)
    from .schedule_lifecycle import lock_schedule_sources
    lock_schedule_sources(rid)
    lock_request_po_scope(rid)
    row = _load(rid, lock=True)
    _ensure(current_user, True)
    _check(row,data['version'])
    task = db.session.scalar(select(AsnTask).where(AsnTask.id == row.asn_task.id)
                             .with_for_update().execution_options(populate_existing=True))
    if task.answered_at is not None:
        raise work.BookingError('This response has already been saved.',status_code=409)
    lines = {line.id:line for line in row.lines if response_requested_quantity(line)}
    decisions = {}
    for raw in actions:
        key = _key(raw.get('line_id'))
        kind = raw.get('action')
        if key not in lines or key in decisions or kind not in ('NEW','EXISTING','DIRECT','REJECT'):
            raise work.BookingError('Choose one action per requested line.',key)
        if kind == 'REJECT':
            reason = raw.get('reason')
            if set(raw) != {'line_id','action','reason'} or not isinstance(reason,str) or not 1 <= len(reason.strip()) <= 2000:
                raise work.BookingError('Enter a rejection reason of 1 to 2,000 characters.',key)
        if kind == 'DIRECT' and set(raw) != {'line_id','action'}:
            raise work.BookingError('Direct Delivery needs no booking or replacement fields.',key)
        decisions[key] = raw
    if decisions.keys() != lines.keys():
        raise work.BookingError('Choose an action on every line.',next(iter(lines.keys()-decisions.keys()),None))
    booked = work.book(row,current_user,actions)
    outcomes = []
    for key,line in lines.items():
        raw = decisions[key]
        booking = booked.get(key)
        kind = raw['action']
        if (kind in ('NEW','EXISTING')) != bool(booking):
            raise work.BookingError('Check the saved booking for this PO line.',key)
        outcome = AsnResult(task_id=task.id,line_id=key,action=kind,requested_qty=line.requested_qty,
            reason=raw['reason'].strip() if kind == 'REJECT' else None,
            booking_id=booking.id if booking else None, asn_id=booking.booking_header_id if booking else None,
            booked_qty=booking.booked_qty if booking else None)
        outcomes.append(outcome)
        line.status = {'REJECT':'REJECTED','DIRECT':'ASN_EDIT_REQUIRED'}.get(kind,'ASN_RESPONDED')
    db.session.add_all(outcomes)
    row.status = _response_state(outcomes)
    row.updated_at = task.answered_at = utcnow()
    task.responder_id = current_user.id
    db.session.flush()
    _audit(row,current_user,'asn_response_submitted','Coordinator submitted one combined response',
           task=str(task.id), decisions=[dict(line=str(o.line_id),action=o.action,
           result=str(o.id),requested=o.requested_qty,booked=o.booked_qty,booking=str(o.booking_id) if o.booking_id else None)
           for o in outcomes])
    message = f'ASN response received for {row.request_ref}.'
    if row.status == 'ASN_EDIT_REQUIRED':
        message += ' Edit the Direct Delivery lines before resubmitting.'
    emit_event(event_code='DELIVERY_REQUEST_RESPONSE', user_ids=[row.requested_by_user_id],
               title='ASN Booking Response', permission_key='operations_delivery_request',
               message=message, source_type='DELIVERY_REQUEST',source_id=row.id,
               target_action='DELIVERY_REQUESTER_REVIEW', event_key=f'asn-response:{task.id}',
               reference=row.request_ref, actor_user_id=current_user.id)
    db.session.commit()
    return dict(ok=True,message='ASN response saved and sent to the requester.')


@bp.route('/operations/asn-direct/<int:result_id>',methods=['GET','POST'])
@login_required
def asn_direct(result_id):
    from .services import create_delivery_request, _authorize_requester
    from .schedule_lifecycle import lock_schedule_sources
    from .approval_services import full_request_scope_predicate
    if not module_permissions(current_user,'operations_delivery_request').view:
        abort(403)
    try:
        _authorize_requester(current_user)
    except ValueError:
        abort(403)
    stmt = (select(D,AsnResult,L).join(AsnTask,(AsnTask.request_id==D.id)&(AsnTask.cycle==D.workflow_cycle))
            .join(AsnResult,AsnResult.task_id==AsnTask.id)
            .join(L,(L.id==AsnResult.line_id)&(L.delivery_request_id==D.id))
            .where(AsnResult.id==result_id, AsnResult.action=='DIRECT', D.requested_by_user_id==current_user.id,
                   full_request_scope_predicate(current_user)))
    result = db.session.execute(stmt).one_or_none()
    if not result:
        abort(404)
    row, decision, line = result
    if request.method=='POST':
        lock_schedule_sources(row.id)
        lock_request_po_scope(row.id)
        row, decision, line = db.session.execute(stmt.with_for_update(of=[D,AsnResult,L])
            .execution_options(populate_existing=True)).one()
    if decision.direct_request_id:
        return redirect(url_for('delivery_requests.operations_request_details',request_id=decision.direct_request_id))
    if row.status != 'ASN_EDIT_REQUIRED':
        abort(409)
    error = ''
    if request.method == 'POST':
        try:
            _check(row,request.form.get('version'))
            choice = request.form.get('replacement')
            if choice not in ('YES','NO'):
                raise ValueError('Choose whether replacements are allowed.')
            child = create_delivery_request(requested_lines={line.operations_entry_id:_key(request.form.get('quantity'))},
                requested_by_user=current_user, remarks=request.form.get('remarks'), po_number=line.operations_entry.order.external_po_number,
                request_mode='REPLACEMENT_ALLOWED' if choice=='YES' else 'ORIGINAL_ONLY',
                requested_delivery=dict(mode=request.form.get('mode'), **{'from':request.form.get('from'),
                    'to':request.form.get('to') if request.form.get('mode')=='RANGE' else ''}),
                delivery_location=request.form.get('destination'),exclude_request_id=row.id,commit=False)
            decision.direct_request_id = child.id
            line.status = 'ASN_DIRECT_SENT'
            row.status = _response_state(list(db.session.scalars(select(AsnResult).where(AsnResult.task_id==decision.task_id))))
            row.updated_at = utcnow()
            _audit(row,current_user,'asn_direct_resubmitted','Submitted direct delivery for one line',
                   line=str(line.id),direct_request=str(child.id),direct_reference=child.request_ref)
            dest = url_for('delivery_requests.operations_request_details',request_id=row.id)
            db.session.commit()
            flash('Direct Delivery submitted for approval.', 'success')
            return redirect(dest,303)
        except (ValueError, IntegrityError, OperationalError) as exc:
            db.session.rollback()
            error = str(exc) if isinstance(exc,ValueError) else 'Submission failed. Check the current line and try again.'
    return render_template('delivery_requests/asn_direct.html',parent=row,info=_line_info(line), error=error,
        version=_signer().dumps(_identity(row)),tomorrow=business_today()+timedelta(days=1))


def requested_rows(row, visible):
    """Show only the authorized request lines while awaiting a coordinator response."""
    if not row.asn_task or row.asn_task.source != 'REQUEST' or row.asn_task.answered_at:
        return []
    return [_line_info(line) for line in visible]


def requester_rows(row, visible):
    """Batch only this request's visible lines, preserving historical numbers and access."""
    if not row.asn_task or not row.asn_task.answered_at:
        return []
    from ..asn_booking.services import visible_header_statement
    from ..asn_booking.status import statuses_by_ids
    from .routes import _request_return_url
    from urllib.parse import urlsplit, parse_qsl, urlencode
    back = urlsplit(_request_return_url(warehouse=False))
    args = [(k,v) for k,v in parse_qsl(back.query,keep_blank_values=True) if k not in ('selected_request','request_id')]
    origin = back.path+'?'+urlencode(args+[('selected_request',str(row.id))])
    mapping = {line.id:line for line in visible}
    parts = list(db.session.execute(select(AsnResult,ASNBooking,Booking,D)
        .outerjoin(Booking,Booking.id==AsnResult.booking_id)
        .outerjoin(ASNBooking,ASNBooking.id==AsnResult.asn_id)
        .outerjoin(D,D.id==AsnResult.direct_request_id)
        .where(AsnResult.task_id==row.asn_task.id, AsnResult.line_id.in_(mapping))
        .order_by(AsnResult.line_id)))
    refs = [o.asn_id for o,*_ in parts if o.asn_id]
    allowed = set()
    if refs and module_permissions(current_user,'operations_asn').view:
        allowed = set(db.session.scalars(visible_header_statement(current_user)
            .where(ASNBooking.id.in_(refs)).with_only_columns(ASNBooking.id)))
    states = statuses_by_ids(refs)
    from .lifecycle import delivery_status_presentation, lifecycle_status_expression
    children = [o.direct_request_id for o,*_ in parts if o.direct_request_id]
    child_status = dict(db.session.execute(select(D.id, lifecycle_status_expression())
                       .where(D.id.in_(children))).all()) if children else {}
    requests = module_permissions(current_user,'operations_delivery_request')
    orders = module_permissions(current_user,'operations_order_tracking')
    edit = (current_user.id == row.requested_by_user_id and orders.view and (orders.edit or requests.edit)
            and has_full_request_scope(current_user,row))
    result = []
    for decision, header, booking, child in parts:
        info = _line_info(mapping[decision.line_id])
        info.update(kind=decision.action,reason=decision.reason, result_id=decision.id)
        if booking and header:
            info.update(number=header.asn_number,booked=booking.booked_qty,
                agreed=decision.booked_qty, delta=booking.booked_qty-decision.requested_qty,
                status=states.get(header.id,header.status), date=booking.delivery_date,
                link=url_for('asn_booking.index',exact_asn=header.id,return_to=origin) if header.id in allowed else None)
        elif child:
            info.update(child=child.request_ref, child_status=delivery_status_presentation(child_status.get(child.id) or child.status)['label'],
                child_url=url_for('delivery_requests.operations_request_details', request_id=child.id))
        elif decision.action == 'DIRECT' and edit:
            info['edit'] = url_for('delivery_requests.asn_direct', result_id=decision.id)
        result.append(info)
    return sorted(result,key=lambda part:part['po'])

