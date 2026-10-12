from __future__ import annotations

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select, update
from sqlalchemy.orm import selectinload

from app.core.pagination import paginate
from app.core.timezone import utcnow
from app.extensions import db
from app.modules.notifications.events import NOTIFICATION_CATEGORIES, NOTIFICATION_PRESENTATION_TYPES
from app.modules.notifications.models import Notification, NotificationEmailDelivery
from app.modules.email_connections.models import EMAIL_CONNECTION_CONNECTED, EMAIL_PROVIDER_MICROSOFT, UserEmailConnection
from app.modules.notifications.email_service import (
    STATUS_FAILED_PERMANENT, STATUS_FAILED_RETRYABLE, STATUS_NO_EMAIL, STATUS_PENDING, STATUS_SENT,
    designate_notification_sender, dispatch_delivery, dispatch_due_deliveries,
)
from app.modules.notifications.presentation import notification_presentation
from app.modules.tasks.presentation import task_status_class, task_status_from_event_key, task_status_label

bp = Blueprint("notifications", __name__, url_prefix="/notifications", template_folder="templates")

CATEGORY_LABELS = {
    "TASK": "Tasks",
    "PROCUREMENT": "Procurement",
    "SHIPMENT": "Shipment",
    "WAREHOUSE": "Warehouse",
    "INVENTORY": "Inventory",
    "DELIVERY_REQUEST": "Delivery Request",
    "OPERATIONS": "Operations",
    "BOOKING": "Booking",
    "TRANSFER": "Transfer",
    "SYSTEM": "System",
}
PRESENTATION_LABELS = {
    "ACTIVITY": "Activity",
    "ACTION_REQUIRED": "Action Required",
    "WARNING": "Warning",
    "COMPLETED": "Completed",
}

# Compatibility aliases for URLs/bookmarks created before Phase 2.
_SOURCE_TO_CATEGORY = {
    "TASK": "TASK",
    "PURCHASE_ORDER": "PROCUREMENT",
    "SHIPMENT": "SHIPMENT",
    "DELIVERY_REQUEST": "DELIVERY_REQUEST",
    "OPERATIONS": "OPERATIONS",
    "SYSTEM": "SYSTEM",
}


def _open_target(row: Notification) -> str:
    action = str(row.target_action or "").upper()
    source_id = int(row.source_id) if row.source_id is not None else None
    if action == "TASK_DETAIL" and row.task_id:
        return url_for("tasks.task_details", task_id=int(row.task_id))
    if action == "DELIVERY_WAREHOUSE_REVIEW" and source_id:
        return url_for("delivery_requests.request_details", request_id=source_id)
    if action == "DELIVERY_REQUESTER_REVIEW" and source_id:
        return url_for("delivery_requests.operations_request_details", request_id=source_id)
    if action == "WAREHOUSE_RECEIPT" and source_id:
        return url_for("warehouse_receipts.list_receipts", open_shipment=source_id)
    if action == "PENDING_ALLOCATION" and source_id:
        return url_for("inventory.allocate_pending_line", line_id=source_id)
    if action == "INVENTORY_DETAIL" and source_id:
        return url_for("inventory.list_inventory", open_inventory=source_id)
    if action == "SHIPMENT_STATUS" and source_id:
        return url_for("shipments.upcoming_shipments", open=source_id)
    if action == "BOOKING_DETAIL" and source_id:
        return url_for("operations.booked_qty", open_booking=source_id)
    if action == "TRANSFER_OUT" and source_id:
        return url_for("transfer_out.list_transfers", open_transfer=source_id)
    if action == "TRANSFER_RETURN" and source_id:
        # A return has its own BIGINT identity.  Resolve the canonical parent
        # transfer only when the recipient actually clicks the notification.
        from app.modules.transfer_out.models import TransferOutReturn
        return_row = db.session.execute(
            select(TransferOutReturn.transfer_out_id).where(TransferOutReturn.id == source_id)
        ).scalar_one_or_none()
        if return_row:
            return url_for("transfer_out.list_transfers", open_transfer=int(return_row))
    if action == "PROCUREMENT_ORDER" and source_id:
        return url_for("procurement.purchase_orders", open=source_id)
    if action == "PROCUREMENT_OPEN_ORDER" and source_id:
        return url_for("procurement.open_orders", open=source_id)
    if action == "PROCUREMENT_SHORTFALL" and source_id:
        return url_for("procurement.shortfall_orders", open_shortfall=source_id)
    if action == "PROCUREMENT_MY_ORDER" and source_id:
        return url_for("procurement.my_orders", open=source_id)
    if action == "PROCUREMENT_CANCELLATION_REVIEW" and source_id:
        return url_for("procurement.review_cancellation_page", request_id=source_id)
    return url_for("notifications.list_notifications")


@bp.get("/")
@login_required
def list_notifications():
    state = str(request.args.get("state") or "ALL").strip().upper()
    if state not in {"ALL", "UNREAD", "READ"}:
        state = "ALL"

    category = str(request.args.get("category") or "").strip().upper()
    # Keep old ?source= links functional during/after migration.
    if not category:
        category = _SOURCE_TO_CATEGORY.get(str(request.args.get("source") or "").strip().upper(), "")
    if category and category not in NOTIFICATION_CATEGORIES:
        category = ""

    presentation_type = str(request.args.get("type") or "").strip().upper()
    if presentation_type and presentation_type not in NOTIFICATION_PRESENTATION_TYPES:
        presentation_type = ""

    page = max(1, request.args.get("page", 1, type=int) or 1)
    stmt = select(Notification).where(Notification.recipient_user_id == int(current_user.id))
    if state == "UNREAD":
        stmt = stmt.where(Notification.is_read.is_(False))
    elif state == "READ":
        stmt = stmt.where(Notification.is_read.is_(True))
    if category:
        stmt = stmt.where(Notification.category == category)
    if presentation_type:
        stmt = stmt.where(Notification.presentation_type == presentation_type)
    stmt = stmt.order_by(Notification.created_at.desc(), Notification.id.desc())
    page_obj = paginate(stmt, page=page, per_page=10)
    return render_template(
        "notifications/list.html",
        notification_page=page_obj,
        state=state,
        category=category,
        presentation_type=presentation_type,
        category_labels=CATEGORY_LABELS,
        presentation_labels=PRESENTATION_LABELS,
        notification_presentation=notification_presentation,
    )


@bp.get("/api/recent")
@login_required
def recent_api():
    uid = int(current_user.id)
    unread = db.session.execute(
        select(func.count(Notification.id)).where(Notification.recipient_user_id == uid, Notification.is_read.is_(False))
    ).scalar_one()
    rows = list(db.session.execute(
        select(Notification).where(Notification.recipient_user_id == uid)
        .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(7)
    ).scalars())
    payload = []
    for row in rows:
        presentation = notification_presentation(row.notification_type, row.presentation_type)
        event_status = task_status_from_event_key(row.event_key) if row.notification_type == "TASK_STATUS" else None
        payload.append({
            "id": int(row.id),
            "type": row.notification_type,
            "title": row.title,
            "message": row.message,
            "category": CATEGORY_LABELS.get(row.category, str(row.category or "System").replace("_", " ").title()),
            "reference": row.reference,
            "type_label": presentation["label"],
            "icon": presentation["icon"],
            "tone": presentation["tone"],
            "task_status": event_status,
            "task_status_label": task_status_label(event_status) if event_status else None,
            "task_status_class": task_status_class(event_status) if event_status else None,
            "is_read": bool(row.is_read),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "open_url": url_for("notifications.open_notification", notification_id=row.id),
        })
    return jsonify(ok=True, unread_count=int(unread or 0), notifications=payload, all_url=url_for("notifications.list_notifications"))


@bp.get("/<int:notification_id>/open")
@login_required
def open_notification(notification_id: int):
    row = db.session.execute(
        select(Notification).where(
            Notification.id == int(notification_id), Notification.recipient_user_id == int(current_user.id)
        ).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        abort(404)
    target = _open_target(row)
    if not row.is_read:
        row.is_read = True
        row.read_at = utcnow()
        db.session.commit()
    return redirect(target)


@bp.post("/<int:notification_id>/read")
@login_required
def mark_read(notification_id: int):
    row = db.session.execute(
        select(Notification).where(
            Notification.id == int(notification_id), Notification.recipient_user_id == int(current_user.id)
        ).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        abort(404)
    if not row.is_read:
        row.is_read = True
        row.read_at = utcnow()
        db.session.commit()
    if request.is_json or request.accept_mimetypes.best == "application/json":
        return jsonify(ok=True)
    flash("Notification marked as read.", "success")
    return redirect(url_for("notifications.list_notifications"))


@bp.post("/mark-all-read")
@login_required
def mark_all_read():
    now = utcnow()
    result = db.session.execute(
        update(Notification).where(
            Notification.recipient_user_id == int(current_user.id), Notification.is_read.is_(False)
        ).values(is_read=True, read_at=now)
    )
    db.session.commit()
    if request.accept_mimetypes.best == "application/json" or request.is_json:
        return jsonify(ok=True, updated=int(result.rowcount or 0))
    flash("All your notifications were marked as read.", "success")
    return redirect(url_for("notifications.list_notifications"))


@bp.get("/email-delivery")
@login_required
def email_delivery_admin():
    if not current_user.is_admin:
        abort(403)
    state = str(request.args.get("state") or "ALL").strip().upper()
    allowed_states = {"ALL", "PENDING", "SENDING", "SENT", "FAILED_RETRYABLE", "FAILED_PERMANENT", "NO_EMAIL"}
    if state not in allowed_states:
        state = "ALL"
    page = max(1, request.args.get("page", 1, type=int) or 1)
    stmt = select(NotificationEmailDelivery).options(selectinload(NotificationEmailDelivery.notification), selectinload(NotificationEmailDelivery.recipient)).order_by(NotificationEmailDelivery.created_at.desc(), NotificationEmailDelivery.id.desc())
    if state != "ALL":
        stmt = stmt.where(NotificationEmailDelivery.status == state)
    page_obj = paginate(stmt, page=page, per_page=10)
    connections = list(db.session.execute(
        select(UserEmailConnection).options(selectinload(UserEmailConnection.user)).where(
            UserEmailConnection.provider == EMAIL_PROVIDER_MICROSOFT,
            UserEmailConnection.connection_status == EMAIL_CONNECTION_CONNECTED,
        ).order_by(UserEmailConnection.is_notification_sender.desc(), UserEmailConnection.connected_email.asc())
    ).scalars())
    return render_template(
        "notifications/email_delivery.html", delivery_page=page_obj, state=state,
        connections=connections,
    )


@bp.post("/email-delivery/sender")
@login_required
def set_email_notification_sender():
    if not current_user.is_admin:
        abort(403)
    raw = str(request.form.get("connection_id") or "").strip()
    try:
        connection_id = int(raw) if raw else None
        designate_notification_sender(connection_id=connection_id)
        db.session.commit()
        flash("APEX Notification Sender updated.", "success")
    except (TypeError, ValueError) as exc:
        db.session.rollback()
        flash(str(exc), "error")
    return redirect(url_for("notifications.email_delivery_admin"))


@bp.post("/email-delivery/<int:delivery_id>/retry")
@login_required
def retry_email_delivery(delivery_id: int):
    if not current_user.is_admin:
        abort(403)
    row = db.session.execute(
        select(NotificationEmailDelivery).where(NotificationEmailDelivery.id == int(delivery_id)).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        abort(404)
    if row.status == STATUS_SENT:
        flash("Sent email is not retried automatically. It already has a successful delivery record.", "warning")
        db.session.rollback()
        return redirect(url_for("notifications.email_delivery_admin"))
    if row.status == STATUS_NO_EMAIL:
        row.status = STATUS_PENDING
    elif row.status in {STATUS_FAILED_RETRYABLE, STATUS_FAILED_PERMANENT, STATUS_PENDING}:
        row.status = STATUS_PENDING
    else:
        flash("This delivery is currently being processed.", "warning")
        db.session.rollback()
        return redirect(url_for("notifications.email_delivery_admin"))
    row.next_attempt_at = None
    row.last_error_code = None
    row.last_error_summary = None
    db.session.commit()
    sent = dispatch_delivery(int(row.id))
    flash("Email sent successfully." if sent else "Retry processed. Check the delivery status for details.", "success" if sent else "warning")
    return redirect(url_for("notifications.email_delivery_admin"))


@bp.post("/email-delivery/dispatch")
@login_required
def dispatch_email_delivery_queue():
    if not current_user.is_admin:
        abort(403)
    sent = dispatch_due_deliveries(limit=20)
    flash(f"Email delivery queue processed. {sent} message(s) sent.", "success")
    return redirect(url_for("notifications.email_delivery_admin"))
