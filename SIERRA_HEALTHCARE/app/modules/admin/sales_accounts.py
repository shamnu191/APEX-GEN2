"""Optional Sales Profile on the canonical User; never writes permissions."""
from sqlalchemy import func, select
from sqlalchemy.orm import lazyload
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import SalesProfile, User
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


def configure_sales_account(user, payload, *, actor_id):
    profile = user.sales_profile
    enabled = payload.get("enable_sales_account", bool(profile and profile.enabled))
    if type(enabled) is not bool:
        raise ValueError("Enable Sales Account must be true or false.")
    if profile is None and not enabled:
        return
    old_enabled = bool(profile and profile.enabled)
    if profile is not None and profile.sales_role == "SUPERVISOR":
        role = str(payload.get("sales_role") or profile.sales_role).strip().upper()
        if not enabled or role != "SUPERVISOR":
            reports = db.session.scalar(select(func.count(SalesProfile.id)).where(
                SalesProfile.supervisor_user_id == user.id,
                SalesProfile.enabled.is_(True)))
            if reports:
                raise ValueError("Reassign this Supervisor's enabled MedReps before disabling Sales or changing the role.")
    if not enabled:
        profile.enabled = False
        profile.active = False
        profile.updated_at = utcnow()
    else:
        role = str(payload.get("sales_role") or (profile.sales_role if profile else "")).strip().upper()
        name = str(payload.get("full_name") or (profile.display_name if profile else user.username)).strip()
        if role not in {"SUPERVISOR", "SALESMAN"}:
            raise ValueError("Select Supervisor or MedRep / Salesman.")
        if not name or len(name) > 200:
            raise ValueError("Sales display name is required and must be 200 characters or fewer.")
        parent_id = None
        if role == "SALESMAN":
            raw = payload.get("supervisor_user_id", profile.supervisor_user_id if profile else None)
            text = str(raw if raw is not None else "").strip()
            if not text.isascii() or not text.isdigit() or len(text) > 19:
                raise ValueError("Select an active reporting Supervisor.")
            parent_id = int(text)
            if not 0 < parent_id <= 9223372036854775807:
                raise ValueError("Select an active reporting Supervisor.")
            if parent_id == int(user.id):
                raise ValueError("A MedRep cannot report to their own User account.")
            # Parent row is locked during this transaction; simultaneous deactivation
            # cannot make a newly assigned reporting edge silently invalid.
            parent = db.session.scalar(select(SalesProfile).join(User, User.id == SalesProfile.user_id)
                .options(lazyload("*")).where(SalesProfile.user_id == parent_id,
                    SalesProfile.sales_role == "SUPERVISOR", SalesProfile.enabled.is_(True),
                    SalesProfile.active.is_(True), User.is_active.is_(True), User.access_status == "ACTIVE")
                .with_for_update(read=True, of=(SalesProfile, User)).execution_options(populate_existing=True))
            if parent is None:
                # Preserve a historic inactive reporting edge on unrelated edits,
                # but never create or reactivate an assignment to an inactive parent.
                unchanged = (profile is not None and old_enabled and profile.sales_role == role
                             and profile.supervisor_user_id == parent_id)
                if not unchanged:
                    raise ValueError("Select an active reporting Supervisor.")
        if profile is None:
            profile = SalesProfile(user_id=user.id, display_name=name, sales_role=role,
                                   supervisor_user_id=parent_id, enabled=True,
                                   active=bool(user.is_active and user.access_status == "ACTIVE"))
            user.sales_profile = profile
            db.session.add(profile)
        else:
            profile.display_name = name
            profile.sales_role = role
            profile.supervisor_user_id = parent_id
            profile.enabled = True
            profile.active = bool(user.is_active and user.access_status == "ACTIVE")
            profile.updated_at = utcnow()
    if old_enabled != enabled:
        add_audit_event(module="admin_users", action="sales_account_enabled" if enabled else "sales_account_disabled",
            entity_type="user", entity_id=user.id, reference=user.username, actor_id=actor_id,
            summary=f"Sales access {'enabled' if enabled else 'disabled'} for existing User {user.username}.",
            metadata={"same_user_id": user.id, "staff_access": bool(user.staff_access),
                      "enabled": enabled, "permissions_unchanged_by_sales_toggle": True})
