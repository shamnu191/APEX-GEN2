"""Route and atomically answer ASN work without transferring booking ownership."""
from collections import defaultdict
from datetime import timedelta
from functools import wraps
from io import BytesIO
from flask import jsonify, render_template, request, url_for, send_file, abort, redirect, flash
from flask_login import login_required, current_user
from itsdangerous import URLSafeTimedSerializer, BadSignature
from sqlalchemy import select, or_, func, and_, exists, true
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.exc import IntegrityError, OperationalError

from ...core.audit import add_audit_event
from ...core.models import User
from ...core.security import module_permissions
from ...core.timezone import business_today, utcnow, to_business_tz
from ...extensions import db
from ...independent.tokens import business_signing_key
from ..operations.models import OperationsOrder as PO, OperationsOrderLine as Entry, OperationsBooking as Booking
from ..asn_booking.models import ASNBooking
from . import coordinator_booking as work
from .coordinator_models import AsnTask, AsnResult, current_task, pending_scope, pending_state
from .approval_services import has_full_request_scope, _scoped_recipient_ids, full_request_scope_predicate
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
    from ...independent.database import target
    if target() != 'healthcare':
        raise PermissionError('ASN requests belong to Sierra Healthcare.')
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
    names = ('queue','detail','stock','lookup','gl','excel','submit')
    return render_template('delivery_requests/coordinator.html', tomorrow=(business_today()+timedelta(days=1)).isoformat(),
        endpoints={k:url_for('delivery_requests.asn_'+k) for k in names})


def _answered_state():
    return and_(AsnTask.answered_at.is_not(None),
        exists(select(AsnResult.id).where(AsnResult.task_id == AsnTask.id)))


def _queue_statement(status, search):
    # Keep one sales scope for both arms. The joined task is already the
    # authoritative cycle row, so the pending arm needs no second task lookup.
    if status == 'completed':
        state = _answered_state()
    elif status == 'pending':
        state = pending_state(joined=True)
    else:
        state = or_(pending_state(joined=True), _answered_state())
    predicate = and_(state, full_request_scope_predicate(current_user))
    stmt = (select(AsnTask.id.label('task'), AsnTask.created_at.label('arrival'))
            .select_from(AsnTask).join(D,D.id == AsnTask.request_id).where(predicate))
    if search:
        po = (select(L.id).join(Entry, Entry.id == L.operations_entry_id)
              .join(PO, PO.id == Entry.operations_order_id)
              .where(L.delivery_request_id == D.id, PO.external_po_number.icontains(search,autoescape=True),
                     or_(AsnTask.answered_at.is_(None), exists(select(AsnResult.id)
                         .where(AsnResult.task_id == AsnTask.id, AsnResult.line_id == L.id)
                         .correlate(L,AsnTask)))).correlate(D,AsnTask))
        stmt = stmt.where(or_(D.request_ref.icontains(search,autoescape=True), exists(po),
                              D.requested_by.has(User.username.icontains(search,autoescape=True))))
    return stmt


@bp.get('/operations/asn-coordinator/queue')
@api
def asn_queue():
    _ensure(current_user)
    status = request.args.get('status','all').lower()
    if status not in ('all','pending','completed'):
        raise ValueError('Choose All, Pending or Completed.')
    search = request.args.get('q','').strip()[:200]
    size = 10
    page = max(request.args.get('page',1,type=int),1)
    scoped = _queue_statement(status, search).cte('eligible_tasks')
    counts = select(func.count().label('total')).select_from(scoped).cte('task_count')
    # One statement provides count and bounded page, including an empty page.
    end_offset = (select(((func.greatest(counts.c.total,1)-1)//size)*size).scalar_subquery())
    keys = (select(scoped.c.task).order_by(scoped.c.arrival.desc(),scoped.c.task.desc())
            .limit(size).offset(func.least(min(page-1,2**55)*size,end_offset)).subquery())
    results = db.session.execute(select(counts.c.total, AsnTask, D.id, D.request_ref, User.username,
        D.requested_delivery_mode, D.requested_delivery_from, D.requested_delivery_to)
        .select_from(counts).outerjoin(keys,true()).outerjoin(AsnTask,AsnTask.id==keys.c.task)
        .outerjoin(D,D.id==AsnTask.request_id).outerjoin(User, User.id==D.requested_by_user_id)
        .order_by(AsnTask.created_at.desc(), AsnTask.id.desc())).all()
    count = int(results[0][0])
    pages = max(1,(count+size-1)//size)
    rows, pos = [], defaultdict(list)
    if count:
        ids = [r[1].id for r in results]
        for task_id, number in db.session.execute(select(AsnTask.id,PO.external_po_number)
                .select_from(AsnTask).join(L,L.delivery_request_id==AsnTask.request_id)
                .join(Entry, Entry.id == L.operations_entry_id).join(PO, PO.id == Entry.operations_order_id)
                .outerjoin(AsnResult,and_(AsnResult.task_id==AsnTask.id, AsnResult.line_id==L.id))
                .where(AsnTask.id.in_(ids),or_(AsnTask.answered_at.is_(None),AsnResult.id.is_not(None)))
                .order_by(AsnTask.id,L.id)):
            pos[task_id].append(number)
        for _,task,rid,ref,username,mode,start,end in results:
            rows.append(dict(id=str(rid),task_id=str(task.id),cycle=str(task.cycle),ref=ref,
                status='Completed' if task.answered_at else 'Pending',
                requester=username,source='Warehouse' if task.source=='WAREHOUSE' else 'ASN Request',
                pos=list(dict.fromkeys(pos[task.id])), window=format_delivery_window(mode,start,end)))
    watched = request.args.get('watch')
    active = None
    if watched:
        watch = select(D.id).where(D.id == _key(watched), pending_scope(current_user))
        if request.args.get('watch_task'):
            watch = watch.where(D.asn_task.has(AsnTask.id == _key(request.args['watch_task'])))
        active = bool(db.session.scalar(watch))
    return dict(ok=True, total=count, pages=pages, page=min(page,pages), active=active, rows=rows)


def _history(rid, task_id):
    record = db.session.execute(select(AsnTask,D,User.username)
        .join_from(AsnTask,D, D.id == AsnTask.request_id)
        .outerjoin(User,User.id==AsnTask.responder_id)
        .where(D.id==rid,AsnTask.id==task_id,_answered_state(),full_request_scope_predicate(current_user))
        .options(joinedload(D.requested_by).lazyload('*'))).first()
    if record is None:
        raise work.BookingError('This answered cycle is unavailable or outside your access.',status_code=409)
    task,row,responder = record
    results = db.session.execute(select(AsnResult,L,ASNBooking.asn_number)
        .join_from(AsnResult,L,L.id==AsnResult.line_id)
        .outerjoin(ASNBooking,ASNBooking.id==AsnResult.asn_id)
        .where(AsnResult.task_id==task.id,L.delivery_request_id==rid)
        .options(joinedload(L.item),joinedload(L.operations_entry).joinedload(Entry.order))
        .order_by(L.id)).all()
    from ..asn_booking.services import visible_header_statement
    refs = {r.asn_id for r,_,_ in results if r.asn_id}
    allowed = set()
    if refs and module_permissions(current_user,'operations_asn').view:
        allowed = set(db.session.scalars(visible_header_statement(current_user)
            .where(ASNBooking.id.in_(refs)).with_only_columns(ASNBooking.id)))
    lines = []
    for result,line,number in results:
        entry = line.operations_entry
        link = url_for('asn_booking.index',exact_asn=result.asn_id,
            return_to=url_for('delivery_requests.asn_coordinator',request_id=rid,task_id=task.id)) if result.asn_id in allowed else None
        lines.append(dict(id=str(line.id),po_id=str(entry.operations_order_id),entry_id=str(entry.id),
            po=entry.order.external_po_number,line=entry.line_number,
            item=line.item.item_name,code=line.item.item_code,requested=str(result.requested_qty),
            uom=_unit(line.item),booked=str(result.booked_qty) if result.booked_qty is not None else None,
            action=result.action,reason=result.reason,asn_number=number,link=link))
    return dict(ok=True,request=dict(id=str(row.id),task_id=str(task.id),cycle=str(task.cycle),
        ref=row.request_ref,requester=row.requested_by.username,source='Warehouse' if task.source=='WAREHOUSE' else 'ASN Request',
        status='Completed',can_respond=False,lines=lines,responder=responder or '—',
        answered=to_business_tz(task.answered_at).strftime('%d-%m-%Y %H:%M')))


def _load(rid, lock=False, *, exporting=False):
    stmt = select(D).where(D.id == rid, pending_scope(current_user)).options(joinedload(D.asn_task))
    if exporting:
        # The signed scope, original quantities and permanent references are all
        # we need. Do not hydrate entire orders or load a requester for Excel.
        from sqlalchemy.orm import load_only
        from ..items.models import Item
        from ..item_types.models import ItemType
        lines = selectinload(D.lines).load_only(L.id, L.delivery_request_id, L.operations_entry_id,
                                                L.item_id, L.requested_qty, L.celiac_uom)
        stmt = stmt.options(
            load_only(D.id, D.request_ref, D.workflow_cycle, D.updated_at),
            lines.joinedload(L.item).load_only(Item.id, Item.pallet_capacity, Item.stock_uom)
                 .joinedload(Item.item_type_master).load_only(ItemType.raw_material),
            lines.joinedload(L.operations_entry).load_only(Entry.id, Entry.item_id, Entry.line_number)
                 .joinedload(Entry.order).load_only(PO.external_po_number))
    else:
        stmt = stmt.options(selectinload(D.lines).joinedload(L.item),
            selectinload(D.lines).joinedload(L.operations_entry).joinedload(Entry.order),
            joinedload(D.requested_by).lazyload('*'))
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


def _unit(item):
    return {'H87':'PCS','GRM':'g','KGM':'kg','LTR':'L','MLT':'mL'}.get(item.stock_uom,item.stock_uom or '')


def _line_info(line):
    entry = line.operations_entry
    return dict(id=str(line.id), po_id=str(entry.operations_order_id),entry_id=str(entry.id),
                po=entry.order.external_po_number, line=entry.line_number,
                item=line.item.item_name, code=line.item.item_code, requested=str(line.requested_qty),
                outstanding=str(response_requested_quantity(line)),
                uom=_unit(line.item))


@bp.get('/operations/asn-coordinator/detail')
@api
def asn_detail():
    rights = _ensure(current_user)
    rid = _key(request.args.get('request_id'))
    task = _key(request.args['task_id']) if request.args.get('task_id') else None
    if task and request.args.get('status') != 'Pending':
        return _history(rid,task)
    row = _load(rid)
    if task and row.asn_task.id != task:
        raise work.BookingError('This cycle is no longer pending.',status_code=409)
    if not row.lines or any(not l.operations_entry_id for l in row.lines):
        raise ValueError('This record has no eligible Sales PO lines.')
    lines = [_line_info(l) for l in row.lines if response_requested_quantity(l)]
    flags = work.options(current_user)
    data = _card(row, [l['po'] for l in lines])
    data.update(status='Pending',task_id=str(row.asn_task.id),cycle=str(row.workflow_cycle),remarks=row.remarks or '', lines=lines, version=_signer().dumps(_identity(row)),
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
    _ensure(current_user, True)
    rid, lid = _key(data.get('request_id')), _key(data.get('line_id'))
    # This proposal covers just one PO line and changes no commitments.
    # Take shared locks in parent -> line order, then serialize with answers
    # on the request. Other orders in this request remain available.
    scope = db.session.execute(select(PO.id, Entry.id).select_from(D)
        .join(L, L.delivery_request_id == D.id)
        .join(Entry, Entry.id == L.operations_entry_id)
        .join(PO, PO.id == Entry.operations_order_id)
        .where(D.id == rid, L.id == lid, pending_scope(current_user))
        .with_for_update(read=True, of=PO)).one_or_none()
    if scope is None or db.session.scalar(select(Entry.id).where(
            Entry.id == scope[1], Entry.operations_order_id == scope[0])
            .with_for_update(read=True, of=Entry)) is None:
        raise work.BookingError('Request or line is no longer available.', lid, 409)
    row = _load(rid, lock=True)
    _check(row, data.get('version'))
    _ensure(current_user, True)
    line = next((l for l in row.lines if l.id == lid), None)
    if not line or line.operations_entry_id != scope[1] or not response_requested_quantity(line):
        raise work.BookingError('Request line changed.',status_code=409)
    for key in ('request_id','version'):
        data.pop(key)
    raw, name, letter, token = work.guarantee(row,line,current_user,data)
    if not raw:
        raise ValueError('Could not generate the GL. Retry the download.')
    response = send_file(BytesIO(raw) if isinstance(raw, bytes) else raw, mimetype='application/pdf',
                         as_attachment=True, download_name=name, max_age=0)
    response.headers['X-APEX-GL-Reference'] = letter.reference
    response.headers['X-APEX-GL-Token'] = token
    _audit(row,current_user,'asn_draft_gl_download','Prepared provisional coordinator GL',
           letter=str(letter.id),reference_number=letter.reference,task=str(letter.task_id),
           request_line=str(letter.line_id),po_line=str(letter.entry_id))
    db.session.commit()
    return response


@bp.post('/operations/asn-coordinator/excel')
@api
def asn_excel():
    from . import coordinator_downloads as downloads
    rights = _ensure(current_user)
    data = _body()
    if set(data) - {'request_id','task_id','cycle','version','status','selections'}:
        raise ValueError('Choose an ASN request to download.')
    rid = _key(data.get('request_id'))
    task_id = _key(data['task_id']) if 'task_id' in data else None
    cycle = _key(data['cycle']) if 'cycle' in data else None
    choices = data.get('selections', [])
    status = data.get('status','Pending')
    if status == 'Completed':
        if not task_id or choices != []:
            raise ValueError('Completed requests use their submitted response only.')
        selected = db.session.execute(select(AsnTask,D.request_ref)
            .join_from(AsnTask,D,D.id == AsnTask.request_id)
            .where(AsnTask.id == task_id, D.id == rid, _answered_state(),
                   full_request_scope_predicate(current_user))).one_or_none()
        if not selected or (cycle is not None and selected[0].cycle != cycle):
            raise work.BookingError('The selected response is outside your access or has changed.',status_code=409)
        task, ref = selected
        rows = downloads.historical_rows(task,current_user)
    elif status == 'Pending':
        # The signed version also binds an older open tab to this user and cycle.
        row = _load(rid, exporting=True)
        _check(row, data.get('version'))
        if ((task_id is not None and row.asn_task.id != task_id)
                or (cycle is not None and row.workflow_cycle != cycle)):
            raise work.BookingError('This request cycle changed. Reopen the request.',status_code=409)
        ref = row.request_ref
        if choices and not rights.edit:
            raise PermissionError('Only a coordinator editing this response can supply draft selections.')
        rows = downloads.export_rows(row,current_user,choices)
    else:
        raise ValueError('Choose a pending or completed ASN request.')
    if not rows:
        raise ValueError('No recorded PO lines were found for this request.')
    name = f'ASN-{ref}-Batches.xlsx'
    # Release the read transaction before formatting the workbook.
    db.session.rollback()
    stream = downloads.workbook(rows)
    return send_file(stream, mimetype=downloads.MIME, as_attachment=True,
                     download_name=name, max_age=0)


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
    # This optional signed receipt describes the download only. Do not
    # supply it to the native booking validation or to the booking writer.
    letters = {}
    for action in actions:
        if not isinstance(action, dict):
            raise ValueError('Check the response lines.')
        if action.get('action') == 'NEW' and 'gl_token' in action:
            letters[_key(action.get('line_id'))] = action.pop('gl_token')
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
    from .coordinator_downloads import capture_response
    capture_response(row,task,outcomes,letters,current_user)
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
    from apex_runtime.notification_state import asn_response_hint
    hint = asn_response_hint(row.id, task.cycle)
    db.session.commit()
    return dict(ok=True,message='ASN response saved and sent to the requester.',response_hint=hint)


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

