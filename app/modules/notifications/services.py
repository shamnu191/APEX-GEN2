from __future__ import annotations

from collections.abc import Iterable

from flask import has_request_context
from flask_login import current_user

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.core.models import User, UserModulePermission
from app.extensions import db
from app.modules.notifications.events import (
    CATEGORY_DELIVERY_REQUEST,
    CATEGORY_INVENTORY,
    CATEGORY_BOOKING,
    CATEGORY_TRANSFER,
    CATEGORY_OPERATIONS,
    CATEGORY_PROCUREMENT,
    CATEGORY_SHIPMENT,
    CATEGORY_SYSTEM,
    CATEGORY_TASK,
    CATEGORY_WAREHOUSE,
    NOTIFICATION_CATEGORIES,
    NOTIFICATION_PRESENTATION_TYPES,
    PRESENTATION_ACTION_REQUIRED,
    PRESENTATION_ACTIVITY,
    event_definition,
)
from app.modules.notifications.models import Notification, NOTIFICATION_TYPES, SOURCE_TYPES
from app.modules.notifications.email_service import queue_notification_email

ACTIVE_ACCESS = "ACTIVE"

_SOURCE_CATEGORY_DEFAULTS = {
    "TASK": CATEGORY_TASK,
    "DELIVERY_REQUEST": CATEGORY_DELIVERY_REQUEST,
    "SHIPMENT": CATEGORY_SHIPMENT,
    "PURCHASE_ORDER": CATEGORY_PROCUREMENT,
    "OPERATIONS": CATEGORY_OPERATIONS,
    "INVENTORY": CATEGORY_INVENTORY,
    "BOOKING": CATEGORY_BOOKING,
    "TRANSFER": CATEGORY_TRANSFER,
    "WAREHOUSE_RECEIPT": CATEGORY_WAREHOUSE,
    "SYSTEM": CATEGORY_SYSTEM,
}
_TYPE_PRESENTATION_DEFAULTS = {
    "TASK_ASSIGNMENT": PRESENTATION_ACTION_REQUIRED,
    "TASK_REPLY": PRESENTATION_ACTIVITY,
    "TASK_STATUS": PRESENTATION_ACTIVITY,
    "DELIVERY_REQUEST": PRESENTATION_ACTION_REQUIRED,
    "WAREHOUSE_RECEIVING": PRESENTATION_ACTION_REQUIRED,
    "PROCUREMENT_ACTION": PRESENTATION_ACTIVITY,
    "OPERATIONS_ACTION": PRESENTATION_ACTIVITY,
    "SYSTEM": PRESENTATION_ACTIVITY,
}


def active_user_exists(user_id: int) -> bool:
    return db.session.execute(
        select(User.id).where(User.id == int(user_id), User.is_active.is_(True), User.access_status == ACTIVE_ACCESS)
    ).scalar_one_or_none() is not None


def eligible_user_ids_for_permission(permission_key: str, *, capability: str = "edit", exclude_user_ids=()) -> tuple[int, ...]:
    """Return active ERP users authorized for one existing page capability."""
    excluded = {int(value) for value in exclude_user_ids if value is not None}
    permission_predicate = UserModulePermission.can_edit.is_(True) if capability == "edit" else or_(
        UserModulePermission.can_view.is_(True), UserModulePermission.can_edit.is_(True)
    )
    stmt = (
        select(User.id)
        .outerjoin(
            UserModulePermission,
            and_(UserModulePermission.user_id == User.id, UserModulePermission.permission_key == str(permission_key)),
        )
        .where(
            User.is_active.is_(True),
            User.access_status == ACTIVE_ACCESS,
            or_(User.is_admin.is_(True), permission_predicate),
        )
        .distinct()
        .order_by(User.id.asc())
    )
    if excluded:
        stmt = stmt.where(User.id.notin_(tuple(sorted(excluded))))
    return tuple(int(value) for value in db.session.execute(stmt).scalars())


def eligible_explicit_user_ids(
    user_ids: Iterable[int | None], *, permission_key: str | None = None,
    capability: str = "view", exclude_user_ids=(),
) -> tuple[int, ...]:
    """Normalize explicit relational recipients and optionally enforce page access."""
    requested = {int(value) for value in user_ids if value is not None}
    requested -= {int(value) for value in exclude_user_ids if value is not None}
    if not requested:
        return ()
    stmt = select(User.id).where(
        User.id.in_(tuple(sorted(requested))), User.is_active.is_(True), User.access_status == ACTIVE_ACCESS
    )
    active = {int(value) for value in db.session.execute(stmt).scalars()}
    if not permission_key or not active:
        return tuple(sorted(active))
    allowed = set(eligible_user_ids_for_permission(permission_key, capability=capability))
    return tuple(sorted(active & allowed))


def create_notification(
    *,
    recipient_user_id: int,
    notification_type: str,
    title: str,
    message: str,
    source_type: str,
    source_id: int | None,
    target_action: str,
    event_key: str,
    category: str | None = None,
    presentation_type: str | None = None,
    reference: str | None = None,
    task_id: int | None = None,
    task_message_id: int | None = None,
    require_active_recipient: bool = True,
    event_code: str | None = None,
    actor_user_id: int | None = None,
) -> bool:
    """Idempotently create one per-recipient notification inside caller transaction.

    This function never commits.  The workflow that owns the business event commits
    its state change and notification together, preserving atomicity.
    """
    recipient_user_id = int(recipient_user_id)
    notification_type = str(notification_type).strip().upper()
    source_type = str(source_type).strip().upper()
    if notification_type not in NOTIFICATION_TYPES:
        raise ValueError("Unsupported notification type.")
    if source_type not in SOURCE_TYPES:
        raise ValueError("Unsupported notification source type.")
    category_value = str(category or _SOURCE_CATEGORY_DEFAULTS.get(source_type, CATEGORY_SYSTEM)).strip().upper()
    presentation_value = str(presentation_type or _TYPE_PRESENTATION_DEFAULTS.get(notification_type, PRESENTATION_ACTIVITY)).strip().upper()
    if category_value not in NOTIFICATION_CATEGORIES:
        raise ValueError("Unsupported notification category.")
    if presentation_value not in NOTIFICATION_PRESENTATION_TYPES:
        raise ValueError("Unsupported notification presentation type.")
    event_key = str(event_key or "").strip()
    if not event_key or len(event_key) > 180:
        raise ValueError("Notification event key is invalid.")
    if require_active_recipient and not active_user_exists(recipient_user_id):
        return False
    reference_value = str(reference or "").strip()[:64] or None
    values = {
        "recipient_user_id": recipient_user_id,
        "notification_type": notification_type,
        "title": str(title or "Notification").strip()[:160],
        "message": str(message or "").strip()[:2000],
        "category": category_value,
        "presentation_type": presentation_value,
        "reference": reference_value,
        "source_type": source_type,
        "source_id": int(source_id) if source_id is not None else None,
        "target_action": str(target_action or "NOTIFICATIONS").strip()[:64],
        "task_id": int(task_id) if task_id is not None else None,
        "task_message_id": int(task_message_id) if task_message_id is not None else None,
        "event_key": event_key,
        "is_read": False,
    }
    stmt = insert(Notification).values(**values).on_conflict_do_nothing(
        constraint="uq_notifications_recipient_event"
    ).returning(Notification.id)
    notification_id = db.session.execute(stmt).scalar_one_or_none()
    if notification_id is None:
        return False
    if event_code:
        queue_notification_email(
            notification_id=int(notification_id), event_code=str(event_code).strip().upper(),
            actor_user_id=int(actor_user_id) if actor_user_id is not None else None,
        )
    return True


def notify_user_ids(*, user_ids: Iterable[int | None], permission_key: str | None = None,
                    capability: str = "view", exclude_user_ids=(), **notification) -> int:
    count = 0
    notification.setdefault("require_active_recipient", False)
    for user_id in eligible_explicit_user_ids(
        user_ids, permission_key=permission_key, capability=capability, exclude_user_ids=exclude_user_ids
    ):
        if create_notification(recipient_user_id=user_id, **notification):
            count += 1
    return count


def notify_permission_users(*, permission_key: str, capability: str = "edit", exclude_user_ids=(), **notification) -> int:
    count = 0
    notification.setdefault("require_active_recipient", False)
    for user_id in eligible_user_ids_for_permission(permission_key, capability=capability, exclude_user_ids=exclude_user_ids):
        if create_notification(recipient_user_id=user_id, **notification):
            count += 1
    return count


def _default_actor_user_id(actor_user_id: int | None) -> int | None:
    if actor_user_id is not None:
        return int(actor_user_id)
    if has_request_context() and getattr(current_user, "is_authenticated", False):
        return int(current_user.id)
    return None


def emit_event(
    *, event_code: str, user_ids: Iterable[int | None], message: str, source_type: str,
    source_id: int | None, target_action: str, event_key: str, reference: str | None = None,
    title: str | None = None, permission_key: str | None = None, capability: str = "view",
    exclude_user_ids=(), task_id: int | None = None, task_message_id: int | None = None,
    actor_user_id: int | None = None,
) -> int:
    """Emit one controlled business event to explicit relational recipients."""
    definition = event_definition(event_code)
    return notify_user_ids(
        user_ids=user_ids, permission_key=permission_key, capability=capability,
        exclude_user_ids=exclude_user_ids,
        notification_type=definition.notification_type,
        title=title or definition.title,
        message=message,
        category=definition.category,
        presentation_type=definition.presentation_type,
        reference=reference,
        source_type=source_type,
        source_id=source_id,
        target_action=target_action,
        event_key=event_key,
        task_id=task_id,
        task_message_id=task_message_id,
        event_code=event_code,
        actor_user_id=_default_actor_user_id(actor_user_id),
    )


def emit_permission_event(
    *, event_code: str, permission_key: str, message: str, source_type: str,
    source_id: int | None, target_action: str, event_key: str, reference: str | None = None,
    title: str | None = None, capability: str = "edit", exclude_user_ids=(),
    actor_user_id: int | None = None,
) -> int:
    """Emit one controlled event to active users holding an authoritative permission."""
    definition = event_definition(event_code)
    return notify_permission_users(
        permission_key=permission_key, capability=capability, exclude_user_ids=exclude_user_ids,
        notification_type=definition.notification_type,
        title=title or definition.title,
        message=message,
        category=definition.category,
        presentation_type=definition.presentation_type,
        reference=reference,
        source_type=source_type,
        source_id=source_id,
        target_action=target_action,
        event_key=event_key,
        event_code=event_code,
        actor_user_id=_default_actor_user_id(actor_user_id),
    )
