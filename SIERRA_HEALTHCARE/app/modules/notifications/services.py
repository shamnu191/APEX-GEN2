from __future__ import annotations

from collections.abc import Iterable

from flask import has_request_context
from flask_login import current_user

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert

from SIERRA_HEALTHCARE.app.core.models import User, UserModulePermission, SalesProfile
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.notifications.events import (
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
from SIERRA_HEALTHCARE.app.modules.notifications.models import Notification, NOTIFICATION_TYPES, SOURCE_TYPES
from SIERRA_HEALTHCARE.app.modules.notifications.email_service import queue_event_email
from SIERRA_HEALTHCARE.app.modules.notifications.preferences import preference_for_user, preference_map_for_users

ACTIVE_ACCESS = "ACTIVE"

_SOURCE_CATEGORY_DEFAULTS = {
    "TASK": CATEGORY_TASK,
    "DELIVERY_REQUEST": CATEGORY_DELIVERY_REQUEST,
    "SHIPMENT": CATEGORY_SHIPMENT,
    "PURCHASE_ORDER": CATEGORY_PROCUREMENT,
    "FACTORY_QUANTITY_PROPOSAL": CATEGORY_PROCUREMENT,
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
    from SIERRA_HEALTHCARE.app.core.security import administrator_user_condition
    administrator = administrator_user_condition()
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
            or_(administrator, permission_predicate),
        )
        .distinct()
        .order_by(User.id.asc())
    )
    from SIERRA_HEALTHCARE.app.federation import WORKSPACE
    life_delivery = WORKSPACE == "life" and (
        str(permission_key) in {"warehouse_delivery_requests", "operations_delivery_request"}
        or str(permission_key).startswith("delivery_request_approval")
    )
    if life_delivery:
        # Life page grants are independent of Healthcare Staff/Sales roles.
        stmt = stmt.where(User.is_factory_account.is_(True))
    elif str(permission_key) in {"factory_order_requests", "factory_confirmed_orders"}:
        stmt = stmt.where(User.is_factory_account.is_(True))
    elif str(permission_key) != "tasks_team":
        # A stale Healthcare permission row is not a workspace entitlement.
        # Explicit Sales access remains additive to normal Staff access.
        sales = select(SalesProfile.id).where(SalesProfile.user_id == User.id,
            SalesProfile.active.is_(True), SalesProfile.enabled.is_(True)).exists()
        stmt = stmt.where(or_(administrator, User.staff_access.is_(True), sales))
    if excluded:
        stmt = stmt.where(User.id.notin_(tuple(sorted(excluded))))
    candidates = tuple(int(value) for value in db.session.execute(stmt).scalars())
    if not life_delivery or not candidates:
        return candidates
    # Reject centrally revoked/inactive identities even if a local cached actor
    # has not signed in since the change. Only bounded identity metadata crosses.
    from SIERRA_HEALTHCARE.app.independent.models import LifeIdentity
    from SIERRA_HEALTHCARE.app.federation.identity import remote_identities
    pairs = list(db.session.execute(select(LifeIdentity.user_id, LifeIdentity.healthcare_identity_id)
        .where(LifeIdentity.user_id.in_(candidates))))
    identities = sorted({int(row.healthcare_identity_id) for row in pairs})
    active = set()
    for offset in range(0, len(identities), 1000):
        for key, principal in remote_identities(identities[offset:offset + 1000]).items():
            if principal.is_active and principal.access_status == "ACTIVE" and principal.is_factory_account:
                active.add(key)
    return tuple(sorted(int(row.user_id) for row in pairs if row.healthcare_identity_id in active))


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
    channel_preference: tuple[bool, bool] | None = None,
) -> bool:
    """Create enabled communication channels for one eligible recipient.

    System Notification and Email are independent outputs from the same business
    event. This function never commits; the owning business transaction remains
    authoritative and atomic.
    """
    from apex_runtime.notification_changes import touch_event
    touch_event(db.session(), source_type, source_id, target_action, notification_type)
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

    if channel_preference is None:
        system_enabled, email_enabled = preference_for_user(recipient_user_id, category_value)
    else:
        system_enabled, email_enabled = bool(channel_preference[0]), bool(channel_preference[1])
    if not system_enabled and not email_enabled:
        return False

    reference_value = str(reference or "").strip()[:64] or None
    title_value = str(title or "Notification").strip()[:160]
    message_value = str(message or "").strip()[:2000]
    values = {
        "recipient_user_id": recipient_user_id,
        "notification_type": notification_type,
        "title": title_value,
        "message": message_value,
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

    notification_id = None
    notification_created = False
    if system_enabled:
        stmt = insert(Notification).values(**values).on_conflict_do_nothing(
            constraint="uq_notifications_recipient_event"
        ).returning(Notification.id)
        notification_id = db.session.execute(stmt).scalar_one_or_none()
        notification_created = notification_id is not None
        if notification_id is None:
            notification_id = db.session.execute(
                select(Notification.id).where(
                    Notification.recipient_user_id == recipient_user_id,
                    Notification.event_key == event_key,
                )
            ).scalar_one_or_none()

    email_created = False
    if email_enabled and event_code and (not system_enabled or notification_created):
        delivery_id = queue_event_email(
            recipient_user_id=recipient_user_id, event_code=str(event_code).strip().upper(),
            event_key=event_key, actor_user_id=int(actor_user_id) if actor_user_id is not None else None,
            notification_id=int(notification_id) if notification_id is not None else None,
            notification_type=notification_type, title=title_value, message=message_value,
            category=category_value, presentation_type=presentation_value, reference=reference_value,
            source_type=source_type, source_id=int(source_id) if source_id is not None else None,
            target_action=values["target_action"], task_id=values["task_id"],
            task_message_id=values["task_message_id"],
        )
        email_created = delivery_id is not None

    return bool(notification_created or email_created)


def notify_user_ids(*, user_ids: Iterable[int | None], permission_key: str | None = None,
                    capability: str = "view", exclude_user_ids=(), **notification) -> int:
    recipients = eligible_explicit_user_ids(
        user_ids, permission_key=permission_key, capability=capability, exclude_user_ids=exclude_user_ids
    )
    if not recipients:
        return 0
    category = str(notification.get("category") or _SOURCE_CATEGORY_DEFAULTS.get(str(notification.get("source_type") or "").upper(), CATEGORY_SYSTEM)).upper()
    channel_map = preference_map_for_users(recipients, category)
    count = 0
    notification.setdefault("require_active_recipient", False)
    for user_id in recipients:
        if create_notification(recipient_user_id=user_id, channel_preference=channel_map[user_id], **notification):
            count += 1
    return count


def notify_permission_users(*, permission_key: str, capability: str = "edit", exclude_user_ids=(), **notification) -> int:
    recipients = eligible_user_ids_for_permission(permission_key, capability=capability, exclude_user_ids=exclude_user_ids)
    if not recipients:
        return 0
    category = str(notification.get("category") or _SOURCE_CATEGORY_DEFAULTS.get(str(notification.get("source_type") or "").upper(), CATEGORY_SYSTEM)).upper()
    channel_map = preference_map_for_users(recipients, category)
    count = 0
    notification.setdefault("require_active_recipient", False)
    for user_id in recipients:
        if create_notification(recipient_user_id=user_id, channel_preference=channel_map[user_id], **notification):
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
