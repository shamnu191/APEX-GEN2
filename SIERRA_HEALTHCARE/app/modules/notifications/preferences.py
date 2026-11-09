from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import delete, select

from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.notifications.events import (
    CATEGORY_BOOKING,
    CATEGORY_DELIVERY_REQUEST,
    CATEGORY_INVENTORY,
    CATEGORY_OPERATIONS,
    CATEGORY_PROCUREMENT,
    CATEGORY_SHIPMENT,
    CATEGORY_SYSTEM,
    CATEGORY_TASK,
    CATEGORY_TRANSFER,
    CATEGORY_WAREHOUSE,
    EVENT_CATALOG,
    NOTIFICATION_CATEGORIES,
)
from SIERRA_HEALTHCARE.app.modules.notifications.models import UserNotificationPreference

DEFAULT_SYSTEM_ENABLED = True
DEFAULT_EMAIL_ENABLED = True

CATEGORY_LABELS = {
    CATEGORY_TASK: "Tasks",
    CATEGORY_DELIVERY_REQUEST: "Delivery Requests",
    CATEGORY_PROCUREMENT: "Procurement",
    CATEGORY_SHIPMENT: "Shipments",
    CATEGORY_WAREHOUSE: "Warehouse",
    CATEGORY_INVENTORY: "Inventory",
    CATEGORY_OPERATIONS: "Operations",
    CATEGORY_BOOKING: "Bookings",
    CATEGORY_TRANSFER: "Transfers",
    CATEGORY_SYSTEM: "System / General",
}

# These rules do not determine event recipients and never grant access. They are
# used only to avoid showing preference rows for modules a user cannot normally
# participate in. Actual recipient resolution remains authoritative at event time.
CATEGORY_PERMISSION_KEYS = {
    CATEGORY_TASK: (),  # Any active user may be assigned a personal Task.
    CATEGORY_DELIVERY_REQUEST: (
        "operations_delivery_request", "operations_order_tracking", "warehouse_delivery_requests",
    ),
    CATEGORY_PROCUREMENT: (
        "procurement_my_orders", "procurement_create_po", "procurement_pending_orders",
        "procurement_open_orders", "procurement_shortfall_orders", "procurement_purchase_orders",
    ),
    CATEGORY_SHIPMENT: ("procurement_upcoming_shipments", "warehouse_receipt"),
    CATEGORY_WAREHOUSE: (
        "warehouse_receipt", "pending_allocation", "warehouse_delivery_requests",
        "damage_reports", "shortage_reports",
    ),
    CATEGORY_INVENTORY: ("inventory",),
    CATEGORY_OPERATIONS: ("operations_order_tracking", "operations_booked_qty", "operations_delivery_request"),
    CATEGORY_BOOKING: ("operations_booked_qty", "operations_delivery_request"),
    CATEGORY_TRANSFER: ("transfer_out", "transfer_return"),
    CATEGORY_SYSTEM: (),
}


def registry_preference_categories() -> tuple[str, ...]:
    """Return canonical preference categories that currently have business events."""
    used = {definition.category for definition in EVENT_CATALOG.values()}
    return tuple(category for category in NOTIFICATION_CATEGORIES if category in used)


def category_is_configurable_for_user(user, category: str) -> bool:
    category = str(category or "").strip().upper()
    if category not in registry_preference_categories():
        return False
    if getattr(user, "is_admin", False):
        return True
    keys = CATEGORY_PERMISSION_KEYS.get(category, ())
    if not keys:
        return True
    return any(module_permissions(user, key).view for key in keys)


def configurable_categories_for_user(user) -> tuple[dict[str, str], ...]:
    return tuple(
        {"key": category, "label": CATEGORY_LABELS.get(category, category.replace("_", " ").title())}
        for category in registry_preference_categories()
        if category_is_configurable_for_user(user, category)
    )


def preference_map_for_users(user_ids: Iterable[int], category: str) -> dict[int, tuple[bool, bool]]:
    """Resolve one category for many recipients in one bounded query.

    Absence of an explicit row preserves the backward-compatible default of both
    communication channels enabled.
    """
    ids = tuple(sorted({int(value) for value in user_ids if value is not None}))
    category = str(category or "").strip().upper()
    if not ids:
        return {}
    result = {uid: (DEFAULT_SYSTEM_ENABLED, DEFAULT_EMAIL_ENABLED) for uid in ids}
    rows = db.session.execute(
        select(
            UserNotificationPreference.user_id,
            UserNotificationPreference.system_enabled,
            UserNotificationPreference.email_enabled,
        ).where(
            UserNotificationPreference.user_id.in_(ids),
            UserNotificationPreference.module_key == category,
        )
    ).all()
    for user_id, system_enabled, email_enabled in rows:
        result[int(user_id)] = (bool(system_enabled), bool(email_enabled))
    return result


def preference_for_user(user_id: int, category: str) -> tuple[bool, bool]:
    return preference_map_for_users((int(user_id),), category).get(
        int(user_id), (DEFAULT_SYSTEM_ENABLED, DEFAULT_EMAIL_ENABLED)
    )


def preferences_for_page(user) -> tuple[dict[str, object], ...]:
    categories = configurable_categories_for_user(user)
    keys = tuple(row["key"] for row in categories)
    overrides = {}
    if keys:
        overrides = {
            str(row.module_key): row
            for row in db.session.execute(
                select(UserNotificationPreference).where(
                    UserNotificationPreference.user_id == int(user.id),
                    UserNotificationPreference.module_key.in_(keys),
                )
            ).scalars()
        }
    return tuple(
        {
            **row,
            "system_enabled": bool(overrides[row["key"]].system_enabled) if row["key"] in overrides else True,
            "email_enabled": bool(overrides[row["key"]].email_enabled) if row["key"] in overrides else True,
            "is_override": row["key"] in overrides,
        }
        for row in categories
    )


def save_user_preferences(*, user, values: dict[str, tuple[bool, bool]]) -> None:
    """Atomically replace explicit preference overrides for the current user.

    Default (True, True) is represented by no row so existing users and future
    categories retain the current notification behavior automatically.
    Caller owns commit/rollback.
    """
    allowed = {row["key"] for row in configurable_categories_for_user(user)}
    supplied = {str(key or "").strip().upper() for key in values}
    if supplied != allowed:
        raise ValueError("Notification preference modules changed or are not authorized. Refresh and try again.")

    existing = {
        str(row.module_key): row
        for row in db.session.execute(
            select(UserNotificationPreference).where(
                UserNotificationPreference.user_id == int(user.id),
                UserNotificationPreference.module_key.in_(tuple(sorted(allowed))) if allowed else False,
            ).with_for_update()
        ).scalars()
    } if allowed else {}

    for module_key in sorted(allowed):
        system_enabled, email_enabled = values[module_key]
        row = existing.get(module_key)
        if bool(system_enabled) and bool(email_enabled):
            if row is not None:
                db.session.delete(row)
            continue
        if row is None:
            row = UserNotificationPreference(user_id=int(user.id), module_key=module_key)
            db.session.add(row)
        row.system_enabled = bool(system_enabled)
        row.email_enabled = bool(email_enabled)
