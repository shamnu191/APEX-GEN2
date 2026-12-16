from __future__ import annotations

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select, update
from apex_runtime.notification_feed import informational_predicate, module_url as notification_module_url
from SIERRA_HEALTHCARE.app.modules.tasks.models import Task
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.notifications.events import NOTIFICATION_CATEGORIES, NOTIFICATION_PRESENTATION_TYPES
from SIERRA_HEALTHCARE.app.modules.notifications.models import Notification, NotificationEmailDelivery
from SIERRA_HEALTHCARE.app.modules.email_connections.models import EMAIL_CONNECTION_CONNECTED, EMAIL_PROVIDER_MICROSOFT, UserEmailConnection
from SIERRA_HEALTHCARE.app.modules.notifications.email_service import (
    STATUS_FAILED_PERMANENT, STATUS_FAILED_RETRYABLE, STATUS_NO_EMAIL, STATUS_PENDING, STATUS_SENT,
    designate_notification_sender, dispatch_delivery, dispatch_due_deliveries,
)
from SIERRA_HEALTHCARE.app.modules.notifications.presentation import notification_presentation
from SIERRA_HEALTHCARE.app.modules.notifications.preferences import CATEGORY_LABELS
from SIERRA_HEALTHCARE.app.modules.notifications.targets import notification_target_url
from SIERRA_HEALTHCARE.app.modules.notifications.workspace_scope import notification_destination_workspace, notification_open_predicate, notification_workspace_predicate
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, access_state
from SIERRA_HEALTHCARE.app.modules.tasks.presentation import task_status_class, task_status_from_event_key, task_status_label
from SIERRA_HEALTHCARE.app.modules.notifications.new_pos import (
    NEW_PO_ACTION, acknowledge_new_po_view, load_new_po_summary, new_po_group,
    new_po_list_page, new_po_view_receipt,
)

bp = Blueprint("notifications", __name__, url_prefix="/notifications", template_folder="templates")

PRESENTATION_LABELS = {
    "ACTIVITY": "Activity",
    "WARNING": "Warning",
    "COMPLETED": "Completed",
}

# Compatibility aliases for URLs/bookmarks created before Phase 2.
_SOURCE_TO_CATEGORY = {
    "TASK": "TASK",
    "PURCHASE_ORDER": "PROCUREMENT",
    "FACTORY_QUANTITY_PROPOSAL": "PROCUREMENT",
    "SHIPMENT": "SHIPMENT",
    "DELIVERY_REQUEST": "DELIVERY_REQUEST",
    "OPERATIONS": "OPERATIONS",
    "SYSTEM": "SYSTEM",
}


def _open_target(row: Notification) -> str:
    if row.action_provider:
        from apex_runtime.notification_state import notification_links
        try:
            return notification_links(row, current_user)[0]
        except PermissionError:
            abort(403)
    return notification_target_url(
        target_action=row.target_action, source_id=row.source_id, task_id=row.task_id, task_message_id=row.task_message_id,
        external=False, workspace=notification_destination_workspace(row) or current_workspace()
    )



def _filtered_list_notifications(args):
    from werkzeug.datastructures import MultiDict
    args = MultiDict(args)
    state = str(args.get("state") or "ALL").strip().upper()
    if state not in {"ALL", "UNREAD", "READ"}:
        state = "ALL"

    category = str(args.get("category") or "").strip().upper()
    # Keep old ?source= links functional during/after migration.
    if not category:
        category = _SOURCE_TO_CATEGORY.get(str(args.get("source") or "").strip().upper(), "")
    if category and category not in NOTIFICATION_CATEGORIES:
        category = ""

    presentation_type = str(args.get("type") or "").strip().upper()
    if presentation_type and presentation_type not in PRESENTATION_LABELS:
        presentation_type = ""

    page = max(1, args.get("page", 1, type=int) or 1)
    from apex_runtime.notification_state import feed_statement
    view = str(args.get("view") or "actions").lower()
    if view not in {"actions", "activity"}:
        view = "actions"
    stmt, _, _ = feed_statement(current_user, view=view)
    if view == "activity":
        stmt = stmt.where(Notification.target_action != NEW_PO_ACTION)
    if state == "UNREAD":
        stmt = stmt.where(Notification.is_read.is_(False))
    elif state == "READ":
        stmt = stmt.where(Notification.is_read.is_(True))
    if category:
        stmt = stmt.where(Notification.category == category)
    if presentation_type:
        stmt = stmt.where(Notification.presentation_type == presentation_type)
    return stmt, state, category, presentation_type, page


@bp.get("/")
@login_required
def list_notifications():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import Facet, enum, render_facets
        return render_facets(lambda a: _filtered_list_notifications(a)[0], {'state': enum('UNREAD','READ',clear_value='ALL'), 'category': Facet(Notification.category,aliases=('source',)), 'type': Facet(Notification.presentation_type)})
    grouped_new_pos = new_po_group(current_user) if request.args.get("view") == "activity" else None
    stmt, state, category, presentation_type, page = _filtered_list_notifications(request.args)
    page_obj = paginate(stmt, page=page, per_page=10)
    return render_template(
        "notifications/list.html",
        notification_page=page_obj,
        notification_view="activity" if request.args.get("view") == "activity" else "actions",
        notification_ready=current_user.notification_actions_reconciled_at is not None,
        state=state,
        category=category,
        presentation_type=presentation_type,
        category_labels=CATEGORY_LABELS,
        presentation_labels=PRESENTATION_LABELS,
        notification_presentation=notification_presentation,
        new_po_group=grouped_new_pos,
    )


@bp.get("/api/recent")
@login_required
def recent_api():
    uid = int(current_user.id)
    grouped_new_pos = new_po_group(current_user)
    from apex_runtime.notification_state import unread_snapshot, acknowledgement_scope
    unread = unread_snapshot(current_user)["unread_count"]
    rows = list(db.session.execute(
        select(Notification).where(Notification.recipient_user_id == uid, Notification.target_action != NEW_PO_ACTION,
                                   acknowledgement_scope(current_user), informational_predicate(Notification, Task))
        .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(7)
    ).scalars())
    payload = []
    for row in rows:
        presentation = notification_presentation(row.notification_type, row.presentation_type)
        event_status = task_status_from_event_key(row.event_key) if row.notification_type == "TASK_STATUS" else None
        payload.append({
            "id": str(row.id),
            "read_url": url_for("notifications.mark_read", notification_id=row.id),
            "actor_name": None,
            "module_url": notification_module_url(row, current_user),
            "type": row.notification_type,
            "title": row.display_title,
            "message": row.display_message,
            "category": CATEGORY_LABELS.get(row.category, str(row.category or "System").replace("_", " ").title()),
            "reference": row.display_reference,
            "type_label": presentation["label"],
            "icon": presentation["icon"],
            "tone": presentation["tone"],
            "task_status": event_status,
            "task_status_label": task_status_label(event_status) if event_status else None,
            "task_status_class": task_status_class(event_status) if event_status else None,
            "is_read": bool(row.is_read),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "open_url": url_for("notifications.open_notification", notification_id=row.id, workspace=current_workspace()),
        })
    entitlements = access_state(current_user)
    from flask import g
    login_id = getattr(getattr(g, 'shared_identity', current_user), 'id', uid)
    return jsonify(ok=True, user_id=str(login_id), workspace=current_workspace(),
                   workspace_permissions={key: bool(entitlements[key]) for key in ('healthcare', 'life')},
                   unread_count=int(unread or 0), notifications=payload, new_po_group=grouped_new_pos,
                   all_url=url_for("notifications.list_notifications", workspace=current_workspace()))


@bp.get('/new-pos')
@login_required
def new_purchase_orders():
    page = new_po_list_page(current_user, request.args.get('page', 1, type=int) or 1)
    if request.args.get('_fragment') == '1':
        html = render_template('notifications/_new_po_list.html', new_po_page=page)
        return jsonify(ok=True, html=html, count=page.total, page=page.page)
    return render_template('notifications/new_pos.html', new_po_page=page)


@bp.get('/new-pos/<int:notification_id>/summary')
@login_required
def new_purchase_order_summary(notification_id):
    notice, summary, lines = load_new_po_summary(
        current_user, notification_id, request.args.get('line_page', 1, type=int) or 1)
    # Generate a receipt only after the authorized summary rendered successfully.
    # Rendering or network failures do not mutate any per-user read state.
    html = render_template('notifications/_new_po_summary.html', summary=summary,
                           line_page=lines, notification_id=notification_id)
    return jsonify(ok=True, html=html,
                   viewed_url=url_for('notifications.new_purchase_order_viewed', notification_id=notification_id),
                   receipt_token=new_po_view_receipt(current_user, notice))


@bp.post('/new-pos/<int:notification_id>/viewed')
@login_required
def new_purchase_order_viewed(notification_id):
    payload = request.get_json(silent=True) or request.form
    count = acknowledge_new_po_view(current_user, notification_id, payload.get('receipt_token'))
    return jsonify(ok=True, new_po_count=count)


@bp.get("/<int:notification_id>/open")
@login_required
def open_notification(notification_id: int):
    from apex_runtime.notification_state import unread_snapshot, lock_acknowledgements
    as_json = request.accept_mimetypes.best == "application/json"
    if as_json:
        lock_acknowledgements(current_user)
    row = db.session.execute(
        select(Notification).where(
            Notification.id == int(notification_id), Notification.recipient_user_id == int(current_user.id),
            notification_open_predicate(current_user)
        ).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        abort(404)
    if row.target_action == NEW_PO_ACTION:
        target = url_for('notifications.new_purchase_orders', open_notification=row.id)
        return jsonify(ok=True, destination=target) if as_json else redirect(target)
    target = _open_target(row)
    if not row.is_read:
        row.is_read = True
        row.read_at = utcnow()
    if as_json:
        db.session.flush()
        snapshot = unread_snapshot(current_user)
        db.session.commit()
        return jsonify(ok=True, read_id=str(notification_id), destination=target, **snapshot)
    db.session.commit()
    return redirect(target)


@bp.post("/<int:notification_id>/read")
@login_required
def mark_read(notification_id: int):
    from apex_runtime.notification_state import acknowledgement_scope, lock_acknowledgements, unread_snapshot
    lock_acknowledgements(current_user)
    row = db.session.execute(
        select(Notification).where(
            Notification.id == int(notification_id), Notification.recipient_user_id == int(current_user.id),
            acknowledgement_scope(current_user)
        ).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        abort(404)
    if row.target_action == NEW_PO_ACTION:
        abort(400, description='Open the individual PO summary to mark this notification viewed.')
    if not row.is_read:
        row.is_read = True
        row.read_at = utcnow()
    db.session.flush()
    snapshot = unread_snapshot(current_user)
    db.session.commit()
    if request.is_json or request.accept_mimetypes.best == "application/json":
        return jsonify(ok=True, read_id=str(notification_id), **snapshot)
    flash("Notification marked as read.", "success")
    return redirect(url_for("notifications.list_notifications", workspace=current_workspace()))


@bp.post("/mark-all-read")
@login_required
def mark_all_read():
    from apex_runtime.notification_state import acknowledgement_scope, lock_acknowledgements, unread_snapshot
    lock_acknowledgements(current_user)
    now = utcnow()
    result = db.session.execute(
        update(Notification).where(
            Notification.recipient_user_id == int(current_user.id), Notification.is_read.is_(False),
            Notification.target_action != NEW_PO_ACTION,
            acknowledgement_scope(current_user)
        ).values(is_read=True, read_at=now)
    )
    snapshot = unread_snapshot(current_user)
    db.session.commit()
    if request.accept_mimetypes.best == "application/json" or request.is_json:
        return jsonify(ok=True, updated=int(result.rowcount or 0), all_read=True, **snapshot)
    flash("All your notifications were marked as read.", "success")
    return redirect(url_for("notifications.list_notifications", workspace=current_workspace()))



def _filtered_email_delivery_admin(args):
    from werkzeug.datastructures import MultiDict
    args = MultiDict(args)
    state = str(args.get("state") or "ALL").strip().upper()
    allowed_states = {"ALL", "PENDING", "SENDING", "SENT", "FAILED_RETRYABLE", "FAILED_PERMANENT", "NO_EMAIL"}
    if state not in allowed_states:
        state = "ALL"
    page = max(1, args.get("page", 1, type=int) or 1)
    stmt = select(NotificationEmailDelivery).options(selectinload(NotificationEmailDelivery.notification), selectinload(NotificationEmailDelivery.recipient)).order_by(NotificationEmailDelivery.created_at.desc(), NotificationEmailDelivery.id.desc())
    if state != "ALL":
        stmt = stmt.where(NotificationEmailDelivery.status == state)
    return stmt, state, page


@bp.get("/email-delivery")
@login_required
def email_delivery_admin():
    if not current_user.is_admin:
        abort(403)
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import Facet, enum, render_facets
        return render_facets(lambda a: _filtered_email_delivery_admin(a)[0], {'state': Facet(NotificationEmailDelivery.status,clear_value='ALL')})
    stmt, state, page = _filtered_email_delivery_admin(request.args)
    page_obj = paginate(stmt, page=page, per_page=10)
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_service import sender_status
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_models import ERPEmailMessage
    sender,sender_error=sender_status()
    mail_page=max(1,request.args.get("mail_page",1,type=int) or 1)
    mail_stmt=select(ERPEmailMessage).options(selectinload(ERPEmailMessage.initiator),
        selectinload(ERPEmailMessage.recipients)).order_by(ERPEmailMessage.created_at.desc(),ERPEmailMessage.id.desc())
    return render_template("notifications/email_delivery.html",delivery_page=page_obj,state=state,
        erp_sender=sender,sender_error=sender_error,erp_mail_page=paginate(mail_stmt,page=mail_page,per_page=10))



@bp.post("/email-delivery/sender")
@login_required
def set_email_notification_sender():
    if not current_user.is_admin: abort(403)
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_service import save_sender
    try:
        save_sender(actor=current_user,provider=str(request.form.get("provider") or ""),
            sender_email=request.form.get("sender_email"),display_name=request.form.get("display_name"),
            enabled=request.form.get("enabled")=="1")
        db.session.commit();flash("Central ERP sender saved. Personal mailbox fallback is disabled.","success")
    except ValueError as exc:
        db.session.rollback();flash(str(exc),"error")
    return redirect(url_for("notifications.email_delivery_admin"))


@bp.post("/email-delivery/<int:delivery_id>/retry")
@login_required
def retry_email_delivery(delivery_id: int):
    if not current_user.is_admin:
        abort(403)
    abort(410, description="Notification email history is read-only. New events send immediately after their transaction commits.")


@bp.post("/email-delivery/dispatch")
@login_required
def dispatch_email_delivery_queue():
    if not current_user.is_admin:
        abort(403)
    abort(410, description="Notification email queues are retired. New events send immediately after their transaction commits.")


@bp.post("/email-delivery/sender/verify")
@login_required
def verify_erp_sender():
    if not current_user.is_admin: abort(403)
    from flask import current_app
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_service import current_sender
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_transport import verify_connection
    sender=current_sender()
    result=verify_connection(sender,current_app.config)
    if sender:
        sender.verified_at=utcnow() if result.success else None
        sender.verification_note=result.error
        db.session.commit()
    flash(result.error or "Connection checked.","success" if result.success else "error")
    return redirect(url_for("notifications.email_delivery_admin"))


@bp.get("/email-delivery/messages/<int:message_id>")
@login_required
def erp_email_details(message_id):
    if not current_user.is_admin: abort(403)
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_models import ERPEmailMessage
    row=db.session.execute(select(ERPEmailMessage).where(ERPEmailMessage.id==message_id).options(
        selectinload(ERPEmailMessage.recipients),selectinload(ERPEmailMessage.attachments),
        selectinload(ERPEmailMessage.attempts),selectinload(ERPEmailMessage.initiator))).scalar_one_or_none()
    if row is None:abort(404)
    return render_template("notifications/erp_email_details.html",email=row)


@bp.post("/email-delivery/messages/<int:message_id>/retry")
@login_required
def retry_erp_email(message_id):
    if not current_user.is_admin:abort(403)
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_models import ERPEmailMessage
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_service import dispatch_message
    row=db.session.execute(select(ERPEmailMessage).where(ERPEmailMessage.id==message_id).with_for_update()).scalar_one_or_none()
    if row is None:abort(404)
    if row.purpose != "PURCHASE_ORDER" or row.notification_delivery_id is not None:
        db.session.rollback()
        abort(410, description="Notification email history is read-only.")
    if row.status!="FAILED":
        db.session.rollback();flash("Only definitively failed messages can be retried. Submitted or uncertain sends are not resent.","warning")
    else:
        from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
        add_audit_event(module="notifications",action="erp_email_retry_requested",summary=f"Admin requested safe retry of ERP email {message_id}.",
            entity_type="erp_email_message",entity_id=message_id,actor_id=int(current_user.id))
        db.session.commit()
        result=dispatch_message(message_id,retry_failed=True)
        flash("Email submitted to the ERP provider; recipient delivery is not verified." if result.success else result.error or result.status,
            "success" if result.success else "warning")
    return redirect(url_for("notifications.erp_email_details",message_id=message_id))


@bp.get("/email-delivery/messages/<int:message_id>/attachments/<int:attachment_id>")
@login_required
def erp_email_attachment(message_id,attachment_id):
    if not current_user.is_admin:abort(403)
    from io import BytesIO
    from flask import send_file
    from sqlalchemy.orm import undefer
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_models import ERPEmailAttachmentRecord
    attachment=db.session.execute(select(ERPEmailAttachmentRecord).where(ERPEmailAttachmentRecord.id==attachment_id,
        ERPEmailAttachmentRecord.message_id==message_id).options(undefer(ERPEmailAttachmentRecord.content))).scalar_one_or_none()
    if attachment is None:abort(404)
    response=send_file(BytesIO(attachment.content),mimetype="application/octet-stream",as_attachment=True,download_name=attachment.filename,max_age=0)
    response.headers["X-Content-Type-Options"]="nosniff"
    return response


def _action_response(call):
    from flask import current_app
    from sqlalchemy.exc import SQLAlchemyError
    from SIERRA_HEALTHCARE.app.core.presentation_preferences import PreferenceConflict
    try:
        return jsonify(call()), 200, {"Cache-Control": "no-store, private"}
    except PreferenceConflict as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc), code="preference_conflict"), 409
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 403
    except LookupError as exc:
        return jsonify(ok=False, error=str(exc)), 404
    except (TypeError, ValueError) as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 400
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error("Authorized activity projection failed (%s)", type(exc).__name__)
        return jsonify(ok=False, error="Action Required could not be refreshed. Retry to load the current work.", code="refresh_failed"), 503


@bp.get("/api/actions")
@login_required
def actions_summary_api():
    return jsonify(ok=False, code="endpoint_retired",
        error="Use the notification count and on-demand feed endpoints.",
        count_url=url_for("notifications.count_api"), feed_url=url_for("notifications.feed_api")), 410, {"Cache-Control": "no-store, private"}


@bp.get("/api/count")
@login_required
def count_api():
    from apex_runtime.notification_state import count_payload
    return _action_response(lambda: count_payload(current_user, workspace="healthcare"))


@bp.get("/api/feed")
@login_required
def feed_api():
    from apex_runtime.notification_state import feed_payload
    return _action_response(lambda: feed_payload(current_user,
        view=request.args.get("view", "actions"), group=request.args.get("group"),
        page=request.args.get("page", 1), per_page=request.args.get("per_page", 10), workspace="healthcare"))


@bp.get("/api/actions/<action_id>/records")
@login_required
def action_records_api(action_id):
    from apex_runtime.action_registry import records
    return _action_response(lambda: records(current_user, action_id,
        page=request.args.get("page", 1), per_page=request.args.get("per_page", 10), workspace="healthcare"))


@bp.route("/api/reminder-preferences", methods=["GET", "POST"])
@login_required
def reminder_preferences_api():
    from apex_runtime.action_registry import reminder_settings, save_reminder_settings
    def respond():
        if request.method == "GET":
            return reminder_settings(current_user, workspace="healthcare")
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or "minutes" not in payload or "expected_version" not in payload:
            raise ValueError("Send a reminder interval and its current preference version.")
        result = save_reminder_settings(current_user, minutes=payload.get("minutes"),
            expected_version=payload.get("expected_version"), workspace="healthcare")
        db.session.commit()
        return result
    return _action_response(respond)
