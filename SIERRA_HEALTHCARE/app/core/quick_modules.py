"""Global Quick Modules: authorized navigation and workspace-local UI settings.

Only stable submodule identities are stored. Labels, grouping, icons, routes and
permissions come from the existing navigation registry on every request. The
legacy profile/launcher preferences are independent of this empty-by-default
panel, and dragging its handle never changes its saved shortcut selection.
"""
from __future__ import annotations

import hashlib
import json
import math
from urllib.parse import urlsplit

from flask import current_app, g, has_request_context, request
from sqlalchemy import select
from werkzeug.exceptions import HTTPException

from SIERRA_HEALTHCARE.app.core.icons import render_icon
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.navigation import effective_module_catalog
from SIERRA_HEALTHCARE.app.core.permissions import endpoint_policy
from SIERRA_HEALTHCARE.app.core.quick_module_models import UserQuickModuleShortcut, UserQuickModulesPreference
from SIERRA_HEALTHCARE.app.core.security import has_any_permission
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, workspace_url_for
from SIERRA_HEALTHCARE.app.extensions import db


class QuickModulesError(ValueError):
    status_code = 400


class QuickModulesConflict(QuickModulesError):
    status_code = 409


class QuickModulesForbidden(QuickModulesError):
    status_code = 403


def _page_context():
    """Resolve an optional local page path for active flags after an API save.

    This path selects highlighting only; it grants no permission and is never
    used as a destination or redirect. Local URL matching performs no request.
    """
    if not has_request_context():
        return None, None
    api_endpoints = {"auth.quick_modules_state", "auth.save_quick_module_shortcuts", "auth.save_quick_module_position"}
    # Business pages may already use ?page=2 for pagination. Only our API treats
    # this argument as the local page whose shortcut should remain highlighted.
    page = request.args.get("page") if request.endpoint in api_endpoints else None
    if page:
        try:
            parsed = urlsplit(page)
            if len(page) > 4096 or parsed.scheme or parsed.netloc or not parsed.path.startswith("/") or parsed.path.startswith("//"):
                return None, None
            path = parsed.path
            script_root = request.script_root
            if script_root and path.startswith(script_root + "/"):
                path = path[len(script_root):]
            endpoint, _ = current_app.url_map.bind_to_environ(request.environ).match(path, method="GET")
            return endpoint, parsed.path
        except (HTTPException, ValueError):
            return None, None
    return request.endpoint, request.script_root + request.path


def catalog(user, current_endpoint=None, *, modules=None):
    """Return permitted, registered direct submodule destinations, grouped once."""
    if current_endpoint is None:
        current_endpoint, _ = _page_context()
    source = modules if modules is not None else effective_module_catalog(user, current_endpoint)
    groups = []
    destinations = []
    seen = set()
    for module in source:
        children = []
        for link in module["shortcut_links"]:
            key = link["key"]
            if key in seen or not link.get("url"):
                continue
            endpoint = link["endpoint"]
            url = link["url"]
            icon = link.get("icon") or module.get("icon") or "package"
            destination = {
                "key": key, "name": module["name"] if module["single"] else link["label"], "icon": icon,
                **({"single": True, "page_name": link["label"]} if module["single"] else {}),
                **({"alias_for": link["alias_for"]} if link.get("alias_for") else {}),
                "icon_svg": str(render_icon(icon)),
                "description": link.get("description", ""),
                "parent_key": module["key"], "parent_name": module["name"],
                "url": url, "endpoint": endpoint, "active": bool(link.get("active")),
            }
            if not link.get("alias_for"):
                children.append(destination)
            destinations.append(destination)
            seen.add(key)
        if children:
            groups.append({"key": module["key"], "name": module["name"],
                           "icon": module["icon"], "destinations": children})
    return destinations, groups


def _preference(user, *, lock=False):
    query = select(UserQuickModulesPreference).where(
        UserQuickModulesPreference.user_id == user.id,
        UserQuickModulesPreference.workspace_key == current_workspace(),
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return db.session.execute(query).scalar_one_or_none()


def bootstrap(user, current_endpoint=None, *, modules=None):
    """Current authorized registry metadata, without reading saved preferences.

    The existing launcher already resolves permissions for the page. Reuse that
    catalog to validate cached shortcut identities and update labels immediately;
    a browser preference never becomes a source of authorization or navigation.
    """
    destinations, groups = catalog(user, current_endpoint, modules=modules)
    stable_catalog = [{key: value for key, value in row.items() if key != "active"}
                      for row in destinations]
    revision = hashlib.sha256(json.dumps(stable_catalog, sort_keys=True,
        separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    instance = g.get('apex_verified_identity') if has_request_context() else None
    owner_scope = hashlib.sha256(json.dumps(['0327',current_workspace(),instance,
        str(user.id),int(getattr(user,'auth_version',1) or 1)]).encode()).hexdigest()
    _, page = _page_context()
    page_args = {"page": page} if page else {}
    # Piggyback the two indexed scalar versions on the already authenticated
    # document. Do not retrieve the shortcut rows or send a separate browser
    # version probe for every page. A metadata failure leaves navigation usable.
    saved_versions = None
    initial_tabs = None
    home = request.endpoint == "home.dashboard" if has_request_context() else False
    pins = []
    if modules is not None:
        try:
            with db.session.connection().begin_nested():
                # Read the safe tab layout only on the outer document, never on
                # tab loads or switches. The dashboard owner may exist before
                # a user has saved their first shortcut.
                outer = request.headers.get("Sec-Fetch-Dest") == "document"
                query = select(
                    UserQuickModulesPreference.shortcuts_version,
                    UserQuickModulesPreference.position_version,
                    *([UserQuickModulesPreference.launcher_pins] if home else []),
                ).where(UserQuickModulesPreference.user_id == user.id,
                    UserQuickModulesPreference.workspace_key == current_workspace())
                if outer:
                    from SIERRA_HEALTHCARE.app.modules.home.models import UserDashboardLayout
                    from sqlalchemy import true
                    shortcuts = query.subquery()
                    prefs = select(UserDashboardLayout.ui_preferences["workspace_tabs"].label("tabs")).where(
                        UserDashboardLayout.user_id == user.id).subquery()
                    query = select(shortcuts, prefs.c.tabs).select_from(shortcuts.join(prefs, true(), full=True))
                row = db.session.execute(query).one_or_none()
                if outer and row:
                    initial_tabs = row.tabs
                if home and row:
                    keys = {module["key"] for module in modules}
                    pins = [key for key in (row.launcher_pins or []) if key in keys]
                saved_versions = [int(row.shortcuts_version or 0), int(row.position_version or 0)] if row else [0, 0]
        except Exception as exc:
            current_app.logger.info('Quick Modules version unavailable: %s', type(exc).__name__)
    return {
        **({"pins": pins} if home else {}),
        "saved_versions": saved_versions,
        **({"workspace_tabs": initial_tabs} if initial_tabs is not None else {}),
        "cache_schema": 2,
        # This revision is public UI metadata, never a session credential. A
        # global signout/password change advances it in the existing login flow.
        "cache_scope": owner_scope,
        "catalog_revision": revision,
        "workspace": current_workspace(),
        "user_id": str(user.id),
        "catalog": destinations, "groups": groups,
        "urls": {
            "state": workspace_url_for("auth.quick_modules_state", **page_args),
            "shortcuts": workspace_url_for("auth.save_quick_module_shortcuts", **page_args),
            "position": workspace_url_for("auth.save_quick_module_position", **page_args),
            "logout": workspace_url_for("auth.logout"),
        },
    }


def state(user, current_endpoint=None, *, modules=None, _bootstrap=None):
    """Read without creating a preference or filling an empty shortcut list."""
    metadata = _bootstrap or bootstrap(user, current_endpoint, modules=modules)
    destinations = metadata["catalog"]
    allowed = {row["key"]: row for row in destinations}
    preference = _preference(user)
    shortcuts = []
    if preference is not None:
        for row in sorted(preference.shortcuts, key=lambda item: (item.position, item.id)):
            if row.submodule_key in allowed:
                shortcuts.append({**allowed[row.submodule_key], "id": str(row.id)})
    return {
        **metadata,
        "preference_id": str(preference.id) if preference is not None else None,
        "shortcuts": shortcuts,
        "keys": [row["key"] for row in shortcuts],
        "position": {"side": preference.side if preference is not None else "right",
                     "vertical_position": preference.vertical_position if preference is not None else 0.5},
        "shortcuts_version": int(preference.shortcuts_version) if preference is not None else 0,
        "position_version": int(preference.position_version) if preference is not None else 0,
    }


def conditional_state(user, expected):
    """One scalar preference read for an explicit cache validation request.

    An unchanged response contains no saved rows or repeated catalog. Changed
    permissions, module metadata or either saved channel return current state.
    Ordinary module rendering does not invoke this database check.
    """
    metadata = bootstrap(user)
    row = db.session.execute(select(
        UserQuickModulesPreference.shortcuts_version,
        UserQuickModulesPreference.position_version,
    ).where(UserQuickModulesPreference.user_id == user.id,
            UserQuickModulesPreference.workspace_key == current_workspace())).one_or_none()
    shortcuts_version = int(row.shortcuts_version) if row else 0
    position_version = int(row.position_version) if row else 0
    unchanged = (
        expected.get("catalog_revision") == metadata["catalog_revision"]
        and expected.get("cache_scope") == metadata["cache_scope"]
        and expected.get("shortcuts_version") == str(shortcuts_version)
        and expected.get("position_version") == str(position_version)
    )
    if not unchanged:
        return state(user, _bootstrap=metadata)
    return {key: metadata[key] for key in (
        "cache_schema", "cache_scope", "catalog_revision", "workspace", "user_id"
    )} | {"unchanged": True, "shortcuts_version": shortcuts_version,
         "position_version": position_version}


def _version(value):
    if type(value) is not int or not 0 <= value < 9223372036854775807:
        raise QuickModulesError("A valid saved version is required. Reload Quick Modules and try again.")
    return value


def _locked_preference(user):
    # Serialize initial creation as well as later updates on the actual local
    # account. A client-supplied user/workspace identifier is never consulted.
    owner = db.session.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one_or_none()
    if owner is None:
        raise QuickModulesForbidden("Your account is no longer available.")
    preference = _preference(user, lock=True)
    if preference is None:
        preference = UserQuickModulesPreference(user_id=user.id, workspace_key=current_workspace(),
            side="right", vertical_position=0.5, shortcuts_version=0, position_version=0)
        db.session.add(preference)
    return preference


def save_shortcuts(user, keys, expected_version):
    expected_version = _version(expected_version)
    if not isinstance(keys, list) or any(not isinstance(key, str) or not key or len(key) > 180 for key in keys):
        raise QuickModulesError("Choose valid submodules from the current workspace catalog.")
    if len(set(keys)) != len(keys):
        raise QuickModulesError("Each submodule can be selected only once.")
    destinations, _ = catalog(user)
    allowed = {row["key"] for row in destinations}
    if any(key not in allowed for key in keys):
        raise QuickModulesForbidden("A selected submodule is no longer available to you. Reload Quick Modules before saving.")
    preference = _locked_preference(user)
    if int(preference.shortcuts_version) != expected_version:
        raise QuickModulesConflict("Your shortcuts changed in another tab or device. Review the saved list before saving again.")
    existing = {row.submodule_key: row for row in preference.shortcuts}
    ordered = []
    for position, key in enumerate(keys):
        row = existing.get(key)
        if row is None:
            row = UserQuickModuleShortcut(submodule_key=key, position=position)
        else:
            row.position = position
        ordered.append(row)
    # Reuse retained rows and their BIGINT IDs; delete only explicit removals.
    preference.shortcuts = ordered
    preference.shortcuts_version = expected_version + 1
    db.session.flush()


def save_position(user, side, vertical_position, expected_version):
    expected_version = _version(expected_version)
    if side not in ("left", "right"):
        raise QuickModulesError("Choose the left or right container border.")
    if type(vertical_position) not in (int, float) or not 0 <= vertical_position <= 1 or not math.isfinite(vertical_position):
        raise QuickModulesError("Choose a vertical position inside the container border.")
    preference = _locked_preference(user)
    if int(preference.position_version) != expected_version:
        raise QuickModulesConflict("The Quick Modules position changed in another tab or device. The saved position has been restored.")
    preference.side = side
    preference.vertical_position = round(float(vertical_position), 6)
    preference.position_version = expected_version + 1
    db.session.flush()


def validate_payload(payload, expected_fields):
    if not isinstance(payload, dict) or set(payload) != set(expected_fields):
        raise QuickModulesError("Send only the required Quick Modules fields.")
    return payload


def set_home_pin(user, key, pinned):
    """Serialize one idempotent star change and preserve all other choices."""
    allowed = {m["key"] for m in effective_module_catalog(user)}
    if not isinstance(key, str) or key not in allowed or type(pinned) is not bool:
        raise QuickModulesForbidden("Choose a module from your current workspace.")
    preference = _locked_preference(user)
    pins = list(preference.launcher_pins or [])
    if pinned != (key in pins):
        pins = pins + [key] if pinned else [item for item in pins if item != key]
        preference.launcher_pins = pins
        db.session.flush()
    return [item for item in pins if item in allowed]
