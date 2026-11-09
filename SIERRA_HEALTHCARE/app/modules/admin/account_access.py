"""Audited account entitlements on the canonical User, alongside Sales access."""
from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.workspaces import FACTORY_PERMISSION_KEYS, access_state, current_workspace, invalidate_access_state
from SIERRA_HEALTHCARE.app.extensions import db


def stored_permission_snapshot(user):
    return {row.permission_key: (bool(row.can_view or row.can_edit), bool(row.can_edit))
            for row in user.module_permissions}


def configure_account_access(user, payload, permissions, *, actor, creating=False):
    """Caller holds its atomic user-management transaction; never commits here."""
    invalidate_access_state(actor.id)
    if not access_state(actor)["admin"]:
        raise PermissionError("Only an authorized Administrator may change account access.")
    old = {key: bool(getattr(user, key, False)) for key in ("is_admin", "is_factory_account", "staff_access")}
    proposed = dict(old)
    for key in proposed:
        if key in payload:
            if type(payload[key]) is not bool:
                raise ValueError(key.replace('_', ' ').title() + " must be true or false.")
            proposed[key] = payload[key]
    if old["is_admin"] and not proposed["is_admin"]:
        if int(user.id) == int(actor.id):
            raise ValueError("Another authorized Administrator must change your Administrator access.")
        active_admins = db.session.scalar(select(func.count(User.id)).where(
            User.is_admin.is_(True), User.is_active.is_(True), User.access_status == "ACTIVE"))
        if user.is_active and user.access_status == "ACTIVE" and int(active_admins or 0) <= 1:
            raise ValueError("The last active Administrator cannot be removed.")
    profile = user.sales_profile
    sales = bool(profile and profile.enabled)
    if creating and not any((proposed["is_admin"], proposed["staff_access"], proposed["is_factory_account"], sales)):
        raise ValueError("Keep Healthcare Staff, Sales, Administrator or Factory Account access enabled.")
    for key, value in proposed.items():
        setattr(user, key, value)
    desired = dict(permissions)
    if proposed["is_factory_account"] and (creating or payload.get("is_factory_account") is True):
        for key in FACTORY_PERMISSION_KEYS:
            previous = desired.get(key, (False, False))
            desired[key] = (True, bool(previous[1]))
    changes = {key: {"old": old[key], "new": proposed[key]} for key in proposed if old[key] != proposed[key]}
    if changes or creating:
        add_audit_event(module="admin_users", action="account_access_created" if creating else "account_access_changed",
            actor_id=actor.id, entity_type="user", entity_id=user.id, reference=user.username,
            summary=f"Account access {'created' if creating else 'updated'} for {user.username}.",
            metadata={"workspace": current_workspace(), "same_user_id": user.id, "changes": changes,
                      "account_access": proposed, "factory_actions_require_existing_edit_permissions": True})
    invalidate_access_state(user.id)
    return desired
