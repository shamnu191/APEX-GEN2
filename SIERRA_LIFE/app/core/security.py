from __future__ import annotations

import secrets
from dataclasses import dataclass
from functools import wraps

from flask import abort, current_app, g, has_request_context
from flask_login import current_user
from sqlalchemy import or_, select

from SIERRA_LIFE.app.core.permissions import AUTHENTICATED_SELF_SERVICE, LEGACY_PERMISSION_ALIASES, PERMISSION_KEYS
from SIERRA_LIFE.app.extensions import db

PASSWORD_MIN_LENGTH = 6
PASSWORD_MAX_LENGTH = 256


@dataclass(frozen=True)
class ModulePermissions:
    view: bool = False
    edit: bool = False

    def normalized(self) -> "ModulePermissions":
        return ModulePermissions(view=bool(self.view or self.edit), edit=bool(self.edit))


def _coerce_permissions(value) -> ModulePermissions:
    if isinstance(value, ModulePermissions):
        return value.normalized()
    if isinstance(value, dict):
        return ModulePermissions(bool(value.get("view")), bool(value.get("edit"))).normalized()
    if isinstance(value, (tuple, list)) and len(value) >= 2:
        return ModulePermissions(bool(value[0]), bool(value[1])).normalized()
    return ModulePermissions()


def _permission_map(user) -> dict[str, ModulePermissions]:
    from apex_runtime.notification_projection import permission_cache
    projection_cache = permission_cache(user)
    if projection_cache is not None and 'permissions' in projection_cache:
        return projection_cache['permissions']
    cache_key = f"user_permission_map_{getattr(user, 'id', 'none')}"
    if has_request_context() and hasattr(g, cache_key):
        return getattr(g, cache_key)

    from SIERRA_LIFE.app.core.models import UserModulePermission

    rows = db.session.execute(
        select(UserModulePermission.permission_key, UserModulePermission.can_view, UserModulePermission.can_edit)
        .where(UserModulePermission.user_id == user.id)
    ).all()
    result = {
        str(row.permission_key): ModulePermissions(bool(row.can_view), bool(row.can_edit)).normalized()
        for row in rows
        if row.permission_key in PERMISSION_KEYS
    }
    if has_request_context():
        setattr(g, cache_key, result)
    if projection_cache is not None:
        projection_cache['permissions'] = result
    return result


def module_permissions(user, module_name: str) -> ModulePermissions:
    """Live workspace-local row grants projected onto existing activity guards.

    The canonical submodule row is independent even where legacy pages reused
    one activity key. Existing decorators/services continue enforcing their
    exact activity, role, ownership and cross-module requirements.
    """
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return ModulePermissions()
    from SIERRA_LIFE.app.core.workspaces import access_state
    from SIERRA_LIFE.app.federation import WORKSPACE
    state = access_state(user)
    if not state.get("active") or not state.get(WORKSPACE):
        return ModulePermissions()
    if WORKSPACE == "life" and (module_name.startswith("admin_") or module_name == "admin"):
        return ModulePermissions()
    if WORKSPACE == "life" and module_name in {
            "operations_delivery_request", "warehouse_delivery_requests", "delivery_request_approval"}:
        # Historical grants remain stored. Life operates the signed Factory
        # Dispatch Request only, including for an Administrator.
        return ModulePermissions()
    if state.get("admin") and module_name not in ("flow_quality", "stock_adjustment"):
        return ModulePermissions(view=True, edit=True)
    resolver = current_app.config.get("PERMISSION_RESOLVER")
    if callable(resolver) and module_name not in ("flow_quality", "stock_adjustment"):
        resolved = resolver(user, module_name)
        if resolved is not None:
            return _coerce_permissions(resolved)
    from apex_runtime.submodule_access import activity_permissions
    return _coerce_permissions(activity_permissions(user, WORKSPACE, module_name))


def permission_required(module_name: str, capability: str):
    if capability not in {"view", "edit"}:
        raise ValueError("Unsupported permission capability")

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(401)
            permissions = module_permissions(current_user, module_name)
            if not getattr(permissions, capability):
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def has_any_permission(user, rules: tuple[tuple[str, str], ...]) -> bool:
    for key, capability in rules:
        if key == AUTHENTICATED_SELF_SERVICE:
            if getattr(user, "is_authenticated", False) and getattr(user, "is_active", False):
                return True
            continue
        permissions = module_permissions(user, key)
        if getattr(permissions, capability, False):
            return True
    return False


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            abort(401)
        from SIERRA_LIFE.app.core.workspaces import access_state
        from SIERRA_LIFE.app.independent.database import target
        state = access_state(current_user)
        allowed = False if target() == "life" else state["admin"]
        if not allowed:
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def administrator_user_condition():
    """SQL authority for recipient lists, with explicit shared-identity mapping.

    Life business queries remain on Life. The only Healthcare read is a bounded
    active-Administrator identity projection, never an operational-table join.
    """
    from SIERRA_LIFE.app.core.models import User
    from SIERRA_LIFE.app.independent.database import target
    if target() != 'life':
        return User.is_admin.is_(True)
    from SIERRA_LIFE.app.independent.identity import shared_administrator_identity_ids
    from SIERRA_LIFE.app.independent.models import LifeIdentity
    return User.id.in_(select(LifeIdentity.user_id).where(
        LifeIdentity.healthcare_identity_id.in_(shared_administrator_identity_ids())))


def verify_current_password(user, password: str | None) -> bool:
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return False
    value = str(password or "")
    from SIERRA_LIFE.app.federation import WORKSPACE
    if WORKSPACE == 'life':
        from flask import session
        from SIERRA_LIFE.app.federation.transport import remote_call
        if not value or len(value) > PASSWORD_MAX_LENGTH: return False
        return bool(remote_call('identity/password', {'token': session.get('federation_token',''), 'password': value}).get('valid'))
    if not value:
        return False
    if has_request_context() and getattr(g, "shared_identity", None) is not None:
        user = g.shared_identity
    checker = getattr(user, "check_password", None)
    return bool(callable(checker) and checker(value))


def generate_temporary_password(length: int = 16) -> str:
    """Generate a strong copy/paste-friendly temporary password using CSPRNG."""
    length = max(14, int(length))
    upper = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    lower = "abcdefghijkmnopqrstuvwxyz"
    digits = "23456789"
    symbols = "!@#$%*-_+?"
    alphabet = upper + lower + digits + symbols
    chars = [secrets.choice(upper), secrets.choice(lower), secrets.choice(digits), secrets.choice(symbols)]
    chars.extend(secrets.choice(alphabet) for _ in range(length - len(chars)))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def password_strength_error(password: str) -> str | None:
    """Current ERP password rule: minimum 6 characters, with sensible maximum."""
    value = str(password or "")
    if len(value) < PASSWORD_MIN_LENGTH:
        return f"Password must be at least {PASSWORD_MIN_LENGTH} characters."
    if len(value) > PASSWORD_MAX_LENGTH:
        return f"Password must be {PASSWORD_MAX_LENGTH} characters or fewer."
    return None


def default_landing_endpoint(user) -> str:
    # Every active authenticated user enters the same permission-aware APEX Home.
    # The dashboard itself reveals only authorized/user-scoped summaries; existing
    # module routes remain protected by their original backend permission checks.
    if getattr(user, "is_authenticated", False) and getattr(user, "is_active", False):
        from SIERRA_LIFE.app.core.workspaces import HEALTHCARE, LIFE, workspace_entitled
        if workspace_entitled(user, HEALTHCARE):
            return "home.dashboard"
        if workspace_entitled(user, LIFE):
            return "workspaces.life_home"
        return "workspaces.no_access"
    return "auth.login"
