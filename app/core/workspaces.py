"""Authoritative workspace entitlements around the existing canonical ERP.

Workspace context is route/query based, never a global session switch. Two tabs
can therefore use different entitled workspaces without changing one another.
"""
from __future__ import annotations

from flask import abort, g, has_request_context, jsonify, redirect, request, url_for
from flask_login import current_user
from sqlalchemy import select

from app.extensions import db

HEALTHCARE = "healthcare"
LIFE = "life"
WORKSPACES = (HEALTHCARE, LIFE)
WORKSPACE_NAMES = {HEALTHCARE: "SIERRA HEALTHCARE", LIFE: "SIERRA LIFE"}
FACTORY_PERMISSION_KEYS = frozenset(("factory_order_requests", "factory_confirmed_orders"))
SHARED_PERMISSION_KEYS = frozenset(("tasks_team", "__authenticated_self_service__"))
SHARED_ADMIN_ENDPOINTS = frozenset((
    "admin.users", "admin.create_user", "admin.create_sales_user", "admin.user_details", "admin.update_user",
    "admin.block_user", "admin.unblock_user", "admin.remove_user_access", "admin.reset_user_password",
    "admin.modify_modules", "admin.update_modules",
))
PROPOSAL_READ_ENDPOINTS = frozenset(("factory_proposals.order_proposals", "factory_proposals.proposal_details"))


def access_state(user):
    """One current PostgreSQL access projection per actor/request, no master load."""
    if not user or not getattr(user, "is_authenticated", False):
        return {"active": False, "admin": False, HEALTHCARE: False, LIFE: False}
    identifier = getattr(user, "id", None)
    cache_key = "workspace_access_" + str(identifier)
    if has_request_context() and hasattr(g, cache_key):
        return getattr(g, cache_key)
    from app.core.models import SalesProfile, User
    actor = user._get_current_object() if hasattr(user, "_get_current_object") else user
    if isinstance(actor, User):
        row = db.session.execute(select(User.is_active, User.access_status, User.is_admin,
            User.staff_access, User.is_factory_account, SalesProfile.enabled, SalesProfile.active)
            .outerjoin(SalesProfile, SalesProfile.user_id == User.id).where(User.id == identifier)).one_or_none()
        if row is None:
            result = {"active": False, "admin": False, HEALTHCARE: False, LIFE: False}
        else:
            active = bool(row.is_active and row.access_status == "ACTIVE")
            result = {"active": active, "admin": bool(active and row.is_admin),
                HEALTHCARE: bool(active and (row.is_admin or row.staff_access or (row.enabled and row.active))),
                LIFE: bool(active and row.is_factory_account)}
    else:
        # Supports permission-only fixtures; persisted application users always
        # use the fresh database projection above.
        profile = getattr(user, "sales_profile", None)
        active = bool(getattr(user, "is_active", False) and getattr(user, "access_status", "ACTIVE") == "ACTIVE")
        admin = bool(getattr(user, "is_admin", False))
        result = {"active": active, "admin": bool(active and admin),
            HEALTHCARE: bool(active and (admin or getattr(user, "staff_access", True)
                or (profile and getattr(profile, "enabled", False) and getattr(profile, "active", False)))),
            LIFE: bool(active and getattr(user, "is_factory_account", False))}
    if has_request_context():
        setattr(g, cache_key, result)
    return result


def invalidate_access_state(user_id):
    if has_request_context():
        for prefix in ("workspace_access_", "user_permission_map_"):
            g.pop(prefix + str(user_id), None)


def workspace_entitled(user, key):
    return key in WORKSPACES and bool(access_state(user).get(key, False))


can_access_workspace = workspace_entitled


def permission_workspace(key):
    if key in FACTORY_PERMISSION_KEYS:
        return LIFE
    if key in SHARED_PERMISSION_KEYS:
        return None
    return HEALTHCARE


def default_workspace(user):
    state = access_state(user)
    return HEALTHCARE if state[HEALTHCARE] else LIFE if state[LIFE] else HEALTHCARE


def _shared_endpoint(endpoint):
    return (endpoint.startswith(("auth.", "tasks.", "notifications.", "email_connections.",
            "browser_cache.", "table_layouts.")) or endpoint == "workspaces.prepare_switch"
            or endpoint in SHARED_ADMIN_ENDPOINTS or endpoint in PROPOSAL_READ_ENDPOINTS)


def endpoint_workspace(endpoint, values=None):
    """Canonical route ownership; Factory implementation may live in Procurement."""
    endpoint = str(endpoint or "")
    if endpoint in {"notifications.email_delivery_admin", "notifications.set_email_notification_sender",
            "notifications.retry_email_delivery", "notifications.dispatch_email_delivery_queue",
            "notifications.verify_erp_sender", "notifications.erp_email_details", "notifications.retry_erp_email",
            "notifications.erp_email_attachment"}:
        return HEALTHCARE
    if endpoint in {"workspaces.life_home"}:
        return LIFE
    if endpoint in {"workspaces.healthcare_home"}:
        return HEALTHCARE
    if endpoint.startswith(("factory.", "factory_dispatch.")) or endpoint in {
            "factory_documents.current_document", "factory_documents.document_history"}:
        return LIFE
    if endpoint == "auth.module_hub":
        values = values if values is not None else (request.view_args or {}) if has_request_context() else {}
        key = values.get("module_key")
        if key == "factory":
            return LIFE
        if key and key not in {"tasks", "notifications", "admin"}:
            return HEALTHCARE
    if _shared_endpoint(endpoint) or endpoint in {"static", "versioned_static", "index", ""}:
        return None
    return HEALTHCARE


def current_workspace():
    if not has_request_context():
        return HEALTHCARE
    if getattr(g, "workspace", None) in WORKSPACES:
        return g.workspace
    canonical = endpoint_workspace(request.endpoint or "")
    if canonical:
        return canonical
    query = request.args.get("workspace")
    header = request.headers.get("X-APEX-Workspace")
    if query and header and query != header:
        abort(400, description="Workspace context does not match this request.")
    explicit = query or header
    if explicit is not None:
        if explicit not in WORKSPACES:
            abort(400, description="Unknown workspace.")
        return explicit
    if request.endpoint in PROPOSAL_READ_ENDPOINTS and current_user.is_authenticated:
        # Legacy Factory proposal links carried no workspace argument. A user
        # with Factory rights but no Procurement reader scope remains in Life.
        from app.core.security import module_permissions
        procurement = any(module_permissions(current_user, key).view for key in
            ("procurement_purchase_orders", "procurement_pending_orders", "procurement_open_orders",
             "procurement_shortfall_orders", "procurement_my_orders", "procurement_create_po"))
        if not procurement and workspace_entitled(current_user, LIFE):
            return LIFE
    return default_workspace(current_user)


def workspace_url_for(endpoint, **values):
    if endpoint_workspace(endpoint, values) is None and _shared_endpoint(endpoint):
        if endpoint not in {"auth.login", "auth.logout", "auth.forgot_password", "workspaces.prepare_switch"}:
            values.setdefault("workspace", current_workspace())
    return url_for(endpoint, **values)


def workspace_context(user):
    key = current_workspace()
    state = access_state(user)
    target = LIFE if key == HEALTHCARE else HEALTHCARE
    switch = None
    if state.get(key) and state.get(target):
        switch = {"key": target, "label": WORKSPACE_NAMES[target],
                  "url": url_for("workspaces.life_home" if target == LIFE else "workspaces.healthcare_home")}
    return {"workspace_key": key, "workspace_name": WORKSPACE_NAMES[key],
        "workspace_home_url": url_for("workspaces.life_home" if key == LIFE else "workspaces.healthcare_home"),
        "workspace_switch": switch,
        "workspace_permissions": {HEALTHCARE: bool(state[HEALTHCARE]), LIFE: bool(state[LIFE])},
        "workspace_url_for": workspace_url_for}


def enforce_workspace_access():
    endpoint = request.endpoint or ""
    if endpoint in {"static", "versioned_static", "auth.login", "auth.logout", "auth.forgot_password",
                    "auth.change_password", "index", "workspaces.prepare_switch", "workspaces.no_access", ""}:
        return None
    if not current_user.is_authenticated:
        return None
    key = current_workspace()
    g.workspace = key
    if not workspace_entitled(current_user, key):
        # Compatibility for an existing Procurement-only PDF/history bookmark.
        # It does not enter Life: canonical document authority is checked before
        # redirect, and checked again in the Healthcare-owned alias.
        if request.method == "GET" and endpoint in {
                "factory_documents.current_document", "factory_documents.document_history"} and workspace_entitled(current_user, HEALTHCARE):
            from app.core.security import module_permissions
            if any(module_permissions(current_user, name).view for name in
                    ("procurement_purchase_orders", "procurement_pending_orders", "procurement_open_orders",
                     "procurement_shortfall_orders", "procurement_my_orders")):
                from app.modules.factory.documents import authorize_document_po
                try:
                    po = authorize_document_po(current_user, (request.view_args or {}).get("po_id"))
                    alias = "factory_documents.healthcare_document" if endpoint.endswith("current_document") else "factory_documents.healthcare_document_history"
                    values = {name: request.args[name] for name in ("version", "download", "page") if name in request.args}
                    return redirect(url_for(alias, po_id=po.id, **values))
                except LookupError:
                    abort(404)
                except ValueError:
                    abort(400)
                except PermissionError:
                    pass
        if request.method != "GET" or request.accept_mimetypes.best == "application/json":
            response = jsonify(ok=False, message="This account is not authorized for " + WORKSPACE_NAMES[key] + ".",
                               workspace=key, workspace_revoked=True)
            response.status_code = 403
            response.headers["Cache-Control"] = "no-store"
            return response
        abort(403)
    return None
