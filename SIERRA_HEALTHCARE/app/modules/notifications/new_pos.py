"""Healthcare-only, committed Sales PO events in the existing notification system.

Creation writes one small durable event in the PO transaction. Delivery runs in
a separate Healthcare session, so it cannot observe or notify an uncommitted PO.
The active inbox is always filtered by current authorization and elapsed expiry.
"""
from __future__ import annotations

from datetime import timedelta

import click
from flask import abort, current_app, g, has_request_context, request, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import String, and_, cast, event, exists, false, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased, joinedload

from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_operations_line_predicate
from SIERRA_HEALTHCARE.app.core.models import SalesProfile, User, UserModulePermission
from SIERRA_HEALTHCARE.app.core.pagination import Page, paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.independent.database import IsolatedSession, new_session, target
from SIERRA_HEALTHCARE.app.modules.notifications.models import Notification, NotificationSalesPOEvent, UserNotificationPreference
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope, sales_profile_for_user
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType

NEW_PO_ACTION = 'SALES_PO_NEW'
NEW_PO_EVENT_PREFIX = 'sales-po-created:'
NEW_PO_LIFETIME = timedelta(days=7)
VIEW_RECEIPT_MAX_AGE = 600


def capture_bulk_created_po_ids(session, order_ids):
    """Record only INSERT RETURNING identities from authorized bulk creation.

    The caller owns the same creation transaction. Existing PO IDs must never be
    passed merely because their lines were edited or appended.
    """
    ids = sorted({int(value) for value in order_ids})
    if not ids:
        return
    if target() != 'healthcare':
        raise RuntimeError('New Sales PO events belong to Healthcare only.')
    now = utcnow()
    # Keep large confirmed workbooks below PostgreSQL's bind-parameter limit.
    # Every chunk remains part of the caller's one all-or-nothing transaction.
    for offset in range(0, len(ids), 500):
        session.execute(insert(NotificationSalesPOEvent).values([
            {'operations_order_id': value, 'created_at': now, 'expires_at': now + NEW_PO_LIFETIME}
            for value in ids[offset:offset + 500]]).on_conflict_do_nothing(
                constraint='uq_notification_sales_po_events_order'))


def register_new_po_capture():
    """Capture all existing ORM creation paths; updates never create events."""
    if getattr(IsolatedSession, '_new_sales_po_capture', False):
        return
    IsolatedSession._new_sales_po_capture = True

    @event.listens_for(IsolatedSession, 'before_flush')
    def capture(session, _flush_context, _instances):
        if target() != 'healthcare':
            return
        queued = {id(row.order) for row in session.new if isinstance(row, NotificationSalesPOEvent)}
        now = utcnow()
        for order in tuple(session.new):
            if isinstance(order, OperationsOrder) and id(order) not in queued:
                session.add(NotificationSalesPOEvent(order=order, created_at=now,
                                                    expires_at=now + NEW_PO_LIFETIME))


def _recipient_rows(event_ids, now):
    """One set-based eligible (event, user) query for a bounded event batch.

    This is the SQL equivalent of the existing Sales row scope: own assigned
    lines; a Supervisor's direct-report lines or unassigned own-supervisor lines;
    Staff/Admin additive access. Areas are derived from these canonical lines,
    never inferred from unrelated POs or a broad notification broadcast.
    """
    report = aliased(SalesProfile, name='new_po_direct_report')
    direct_report = exists(select(report.id).where(
        report.user_id == OperationsOrderLine.salesman_user_id,
        report.sales_role == 'SALESMAN', report.supervisor_user_id == User.id))
    assignment = or_(
        OperationsOrderLine.salesman_user_id == User.id,
        and_(SalesProfile.sales_role == 'SUPERVISOR', direct_report),
        and_(SalesProfile.sales_role == 'SUPERVISOR',
             OperationsOrderLine.salesman_user_id.is_(None),
             OperationsOrderLine.supervisor_user_id == User.id))
    line_scope = or_(User.is_admin.is_(True), User.staff_access.is_(True),
                     and_(assignment, ~delivery_cost_operations_line_predicate()))
    permission = exists(select(UserModulePermission.id).where(
        UserModulePermission.user_id == User.id,
        UserModulePermission.permission_key == 'operations_order_tracking',
        or_(UserModulePermission.can_view.is_(True), UserModulePermission.can_edit.is_(True))))
    system_disabled = exists(select(UserNotificationPreference.id).where(
        UserNotificationPreference.user_id == User.id,
        UserNotificationPreference.module_key == 'OPERATIONS',
        UserNotificationPreference.system_enabled.is_(False)))
    return (select(
        User.id.label('recipient_user_id'),
        literal('OPERATIONS_ACTION').label('notification_type'),
        literal('New Purchase Order Added').label('title'),
        literal('A new authorized purchase order is available for review.').label('message'),
        literal('OPERATIONS').label('category'),
        literal('ACTION_REQUIRED').label('presentation_type'),
        func.left(OperationsOrder.external_po_number, 64).label('reference'),
        literal('OPERATIONS').label('source_type'),
        NotificationSalesPOEvent.operations_order_id.label('source_id'),
        literal(NEW_PO_ACTION).label('target_action'),
        (literal(NEW_PO_EVENT_PREFIX) + cast(NotificationSalesPOEvent.operations_order_id, String)).label('event_key'),
        literal(False).label('is_read'),
        NotificationSalesPOEvent.created_at,
        NotificationSalesPOEvent.operations_order_id,
        NotificationSalesPOEvent.expires_at,
    ).select_from(NotificationSalesPOEvent)
        .join(OperationsOrder, OperationsOrder.id == NotificationSalesPOEvent.operations_order_id)
        .join(OperationsOrderLine, OperationsOrderLine.operations_order_id == OperationsOrder.id)
        .join(SalesProfile, literal(True))
        .join(User, and_(SalesProfile.user_id == User.id, line_scope))
        .where(NotificationSalesPOEvent.id.in_(event_ids), NotificationSalesPOEvent.expires_at > now,
               OperationsOrderLine.is_active.is_(True),
               User.is_active.is_(True), User.access_status == 'ACTIVE',
               SalesProfile.active.is_(True), SalesProfile.enabled.is_(True),
               or_(User.is_admin.is_(True), permission), ~system_disabled)
        .distinct())


def dispatch_new_po_events(*, limit=100):
    """Deliver only committed events; retries and concurrent workers are safe.

    Exactly one locked batch, one INSERT SELECT with the existing unique event
    constraint, and one event-state UPDATE. No email or remote request is sent.
    A failed delivery rolls back the batch, leaving its events available to retry.
    """
    if target() != 'healthcare':
        raise RuntimeError('New Sales PO notifications belong to Healthcare only.')
    limit = max(1, min(int(limit), 200))
    now = utcnow()
    with new_session('healthcare') as session:
        with session.begin():
            events = list(session.scalars(select(NotificationSalesPOEvent)
                .where(NotificationSalesPOEvent.delivered_at.is_(None))
                .order_by(NotificationSalesPOEvent.created_at, NotificationSalesPOEvent.id)
                .limit(limit).with_for_update(skip_locked=True)))
            if not events:
                return {'events': 0, 'notifications': 0}
            ids = tuple(int(row.id) for row in events)
            columns = ['recipient_user_id', 'notification_type', 'title', 'message', 'category',
                       'presentation_type', 'reference', 'source_type', 'source_id', 'target_action',
                       'event_key', 'is_read', 'created_at', 'operations_order_id', 'expires_at']
            statement = insert(Notification).from_select(columns, _recipient_rows(ids, now))
            result = session.execute(statement.on_conflict_do_nothing(constraint='uq_notifications_recipient_event'))
            inserted = max(0, int(result.rowcount or 0))
            session.execute(update(NotificationSalesPOEvent).where(NotificationSalesPOEvent.id.in_(ids))
                            .values(delivered_at=now))
            return {'events': len(events), 'notifications': inserted}


def process_pending_new_pos():
    """Process a batch only while no request business transaction is held.

    Notification pages authenticate through the early callback below. Their
    later count/list reads must not borrow a second connection while holding a
    User/permission read transaction, which can exhaust a small worker pool.
    """
    if has_request_context() and getattr(g, '_new_po_events_processed', False):
        return
    if db.session().in_transaction():
        return
    dispatch_new_po_events(limit=100)
    if has_request_context():
        g._new_po_events_processed = True


def dispatch_before_business_request():
    """Called after successful isolated authentication, before User hydration.

    Do not resolve current_user here: its loader is the caller. No business
    session is committed, rolled back, closed or queried by this callback.
    """
    if (has_request_context() and request.method == 'GET'
            and (request.endpoint or '').startswith(('home.', 'notifications.'))):
        process_pending_new_pos()


def eligible_sales_user(user):
    return bool(getattr(user, 'is_authenticated', False) and getattr(user, 'is_active', False)
                and getattr(user, 'access_status', 'ACTIVE') == 'ACTIVE'
                and module_permissions(user, 'operations_order_tracking').view
                and sales_profile_for_user(user) is not None)


def new_po_visible_predicate(user, *, active=True):
    """Current user, permission, line scope and seven elapsed days, in SQL."""
    if not eligible_sales_user(user):
        return false()
    lines = apply_operations_scope(select(OperationsOrderLine.id).where(
        OperationsOrderLine.operations_order_id == Notification.operations_order_id,
        OperationsOrderLine.is_active.is_(True)), user)
    clauses = [Notification.target_action == NEW_PO_ACTION,
               Notification.recipient_user_id == int(user.id),
               Notification.expires_at > utcnow(), lines.exists()]
    if active:
        clauses.append(Notification.is_read.is_(False))
    return and_(*clauses)


def new_po_count(user, *, process_pending=True):
    if not eligible_sales_user(user):
        return 0
    if process_pending:
        process_pending_new_pos()
    return int(db.session.scalar(select(func.count(Notification.id)).where(new_po_visible_predicate(user))) or 0)


def new_po_group(user, *, process_pending=True):
    count = new_po_count(user, process_pending=process_pending)
    if not count:
        return None
    return {'title': 'New Purchase Orders Added', 'count': count,
            'message': f'{count} new PO' + (' is' if count == 1 else 's are') + ' available for review.',
            'url': url_for('notifications.new_purchase_orders')}


def _authorized_lines(user, order_ids):
    return apply_operations_scope(select(OperationsOrderLine).where(
        OperationsOrderLine.operations_order_id.in_(order_ids), OperationsOrderLine.is_active.is_(True)), user)


def _context_rows(user, order_ids):
    """Small grouped context, never a preload of full lines or financial data."""
    area = func.nullif(func.btrim(OperationsOrderLine.area), '')
    hospital = func.nullif(func.btrim(OperationsOrderLine.hospital), '')
    kind = func.nullif(func.btrim(func.coalesce(POType.name, OperationsOrderLine.type)), '')
    location = func.nullif(func.btrim(OperationsOrderLine.delivery_location), '')
    stmt = _authorized_lines(user, order_ids).outerjoin(POType, POType.id == OperationsOrderLine.po_type_id)
    stmt = stmt.with_only_columns(
        OperationsOrderLine.operations_order_id.label('po_id'),
        func.count(OperationsOrderLine.id).label('item_count'),
        func.min(area).label('area'), func.count(func.distinct(area)).label('area_count'),
        func.min(hospital).label('hospital'), func.count(func.distinct(hospital)).label('hospital_count'),
        func.min(kind).label('po_type'), func.count(func.distinct(kind)).label('po_type_count'),
        func.min(location).label('delivery_location'), func.count(func.distinct(location)).label('delivery_location_count'),
        func.min(OperationsOrderLine.schedule_date).label('schedule_from'),
        func.max(OperationsOrderLine.schedule_date).label('schedule_to'),
    ).group_by(OperationsOrderLine.operations_order_id)
    return {int(row.po_id): row for row in db.session.execute(stmt)}


def _context_value(row, key):
    count = int(getattr(row, key + '_count') or 0)
    return getattr(row, key) if count == 1 else f'Multiple ({count})' if count else None


def new_po_list_page(user, page=1):
    if not eligible_sales_user(user):
        abort(403)
    process_pending_new_pos()
    stmt = select(Notification).options(joinedload(Notification.operations_order)).where(
        new_po_visible_predicate(user)).order_by(Notification.created_at.desc(), Notification.id.desc())
    notices = paginate(stmt, page=page, per_page=10)
    context = _context_rows(user, [row.operations_order_id for row in notices.items]) if notices.items else {}
    rows = []
    for notice in notices.items:
        facts = context.get(int(notice.operations_order_id))
        if facts is None:
            continue
        rows.append({'notification_id': int(notice.id), 'po_id': int(notice.operations_order_id),
                     'po_number': notice.operations_order.external_po_number,
                     'area': _context_value(facts, 'area'), 'hospital': _context_value(facts, 'hospital'),
                     'created_at': notice.created_at, 'expires_at': notice.expires_at,
                     'summary_url': url_for('notifications.new_purchase_order_summary', notification_id=notice.id)})
    return Page(rows, notices.page, notices.per_page, notices.total)


def _notice_for_summary(user, notification_id, *, lock=False):
    stmt = select(Notification).options(joinedload(Notification.operations_order)).where(
        Notification.id == notification_id, new_po_visible_predicate(user, active=False))
    if lock:
        stmt = stmt.with_for_update(of=Notification)
    row = db.session.execute(stmt).scalar_one_or_none()
    if row is None:
        abort(404)
    return row


def load_new_po_summary(user, notification_id, line_page=1):
    notice = _notice_for_summary(user, notification_id)
    order = notice.operations_order
    from SIERRA_HEALTHCARE.app.modules.operations.line_ordering import po_line_ordering
    stmt = _authorized_lines(user, (order.id,)).options(joinedload(OperationsOrderLine.item))
    lines = paginate(stmt.order_by(*po_line_ordering()), page=line_page, per_page=10)
    facts = _context_rows(user, (order.id,)).get(int(order.id))
    if not facts or not lines.items:
        abort(404)
    public_lines = [
        {'id': int(line.id), 'line_number': line.line_number,
         'nupco_code': line.item.nupco_code if line.item else None,
         'item_code': line.item.item_code if line.item else line.item_code,
         'item_name': line.item.item_name if line.item else line.product_description,
         'quantity': line.quantity, 'schedule_date': line.schedule_date,
         'status': 'Cancelled' if line.is_cancelled else 'Active'}
        for line in lines.items]
    summary = {'po_id': int(order.id), 'po_number': order.external_po_number,
               'po_date': order.po_date, 'created_at': notice.created_at,
               'area': _context_value(facts, 'area'), 'hospital': _context_value(facts, 'hospital'),
               'po_type': _context_value(facts, 'po_type'),
               'delivery_location': _context_value(facts, 'delivery_location'),
               'schedule_from': facts.schedule_from, 'schedule_to': facts.schedule_to,
               'status': 'Closed' if order.is_closed else 'Open', 'item_count': int(facts.item_count)}
    return notice, summary, Page(public_lines, lines.page, lines.per_page, lines.total)


def _receipt_signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='healthcare-new-po-view-0157')


def new_po_view_receipt(user, notice):
    return _receipt_signer().dumps({'user': int(user.id), 'notification': int(notice.id),
                                  'po': int(notice.operations_order_id)})


def acknowledge_new_po_view(user, notification_id, receipt_token):
    try:
        receipt = _receipt_signer().loads(str(receipt_token or ''), max_age=VIEW_RECEIPT_MAX_AGE)
    except (BadSignature, SignatureExpired):
        abort(400, description='Open this PO summary again before marking it viewed.')
    if not isinstance(receipt, dict) or receipt.get('user') != int(user.id) or receipt.get('notification') != int(notification_id):
        abort(400, description='This PO view receipt belongs to another summary or user.')
    notice = _notice_for_summary(user, notification_id, lock=True)
    if receipt.get('po') != int(notice.operations_order_id):
        abort(400, description='This PO view receipt does not match the canonical purchase order.')
    if not notice.is_read:
        notice.is_read = True
        notice.read_at = utcnow()
        db.session.commit()
    return new_po_count(user, process_pending=False)


def init_new_po_notifications(app):
    register_new_po_capture()
    app.extensions['apex_after_auth_validation'] = dispatch_before_business_request

    @app.cli.command('notifications-dispatch-new-pos')
    @click.option('--limit', default=100, type=click.IntRange(1, 200), show_default=True)
    def dispatch_new_pos_command(limit):
        """Process committed Healthcare Sales PO notification events."""
        result = dispatch_new_po_events(limit=limit)
        click.echo(f"Sales PO events delivered: {result['events']}; notifications created: {result['notifications']}")
