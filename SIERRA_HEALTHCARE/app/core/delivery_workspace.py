"""Origin-aware Delivery Request links inside one fixed business workspace.

The path/Flask component owns the database connection. An origin marker may
navigate an authorized GET to its owner; it never selects a database/session
for a submitted transaction or resolves an ID in the other database.
"""
from urllib.parse import urlencode

from flask import abort, redirect, request
from flask_login import current_user

from SIERRA_HEALTHCARE.app.federation import WORKSPACE

WORKSPACE_LABEL = "Sierra Healthcare" if WORKSPACE == "healthcare" else "Sierra Life (Factory)"
RECORD_ENDPOINTS = frozenset(("notifications.open_notification", "tasks.task_details"))


def origin_bound_endpoint(endpoint):
    return str(endpoint or "").startswith("delivery_requests.") or endpoint in RECORD_ENDPOINTS


def enforce_record_origin():
    if not origin_bound_endpoint(request.endpoint):
        return None
    # Existing notification bookmarks use workspace; newly rendered DRQ links
    # also carry their immutable owner, including when copied into a Task.
    markers = request.args.getlist("origin_workspace") + request.args.getlist("workspace")
    if request.method not in {"GET", "HEAD"}:
        payload = request.get_json(silent=True) if request.is_json else request.form
        if payload is not None and hasattr(payload, "get"):
            for key in ("origin_workspace", "workspace"):
                if hasattr(payload, "getlist"):
                    markers.extend(payload.getlist(key))
                else:
                    value = payload.get(key)
                    if value is not None:
                        markers.append(value)
    if not markers:
        return None  # The canonical /life mount or Healthcare path is the owner.
    if any(not isinstance(value, str) or value not in {"healthcare", "life"} for value in markers):
        abort(400, description="The Delivery Request workspace identity is invalid.")
    if len(set(markers)) != 1:
        abort(409, description="The record link has conflicting workspace identities. Reopen it from its originating workspace.")
    owner = markers[0]
    if owner == WORKSPACE:
        return None
    from SIERRA_HEALTHCARE.app.core.workspaces import workspace_entitled
    if not workspace_entitled(current_user, owner):
        abort(403)
    if request.method not in {"GET", "HEAD"}:
        abort(409, description="This action belongs to another workspace. Open its originating request before submitting.")
    from SIERRA_HEALTHCARE.app.federation.transport import origin
    query = [(key, value) for key in request.args
             if key not in {"workspace", "origin_workspace"}
             for value in request.args.getlist(key)]
    query.append(("origin_workspace", owner))
    # request.path excludes the Dispatcher mount. Origin adds /life exactly once.
    response = redirect(origin(owner) + request.path + "?" + urlencode(query))
    response.headers["Cache-Control"] = "no-store"
    return response

