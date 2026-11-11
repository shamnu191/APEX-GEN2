from flask import Blueprint, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

from SIERRA_HEALTHCARE.app.core.workspaces import HEALTHCARE, LIFE, WORKSPACES, WORKSPACE_NAMES, workspace_entitled, invalidate_access_state

bp = Blueprint("workspaces", __name__)


@bp.get("/workspace-access")
@login_required
def no_access():
    return render_template("errors/workspace_access.html"), 403


@bp.get("/sierra-life/")
@login_required
def life_home():
    return redirect(url_for("home.dashboard"))


@bp.get("/sierra-healthcare/")
@login_required
def healthcare_home():
    return redirect(url_for("home.dashboard"))


@bp.post("/workspaces/switch/prepare")
def prepare_switch():
    if not current_user.is_authenticated:
        return jsonify(ok=False, message="Please sign in again before switching workspaces.",
                       login_url=url_for("auth.login")), 401
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify(ok=False, message="Select an available workspace using a JSON object."), 400
    key = data.get("workspace")
    if key not in WORKSPACES:
        return jsonify(ok=False, message="Select an available workspace."), 400
    invalidate_access_state(current_user.id)
    if not workspace_entitled(current_user, key):
        return jsonify(ok=False, message="Your access to this workspace is not available.",
                       workspace=key, workspace_revoked=True), 403
    if current_user.must_change_password:
        return jsonify(ok=False, message="Change your password before switching workspaces.",
                       login_url=url_for("auth.change_password")), 401
    from SIERRA_HEALTHCARE.app.federation import WORKSPACE
    from SIERRA_HEALTHCARE.app.federation.transport import remote_call, RemoteError
    from flask import g
    if key != WORKSPACE:
        try:
            remote_call('status', {})
        except RemoteError as exc:
            return jsonify(ok=False, message=str(exc)), 503
    session['workspace_choice_pending'] = False
    session['active_workspace'] = key
    response = jsonify(ok=True, workspace=key, workspace_name=WORKSPACE_NAMES[key], user_id=str(getattr(getattr(g, 'shared_identity', current_user), 'id')), ready=True,
        destination_url=url_for("workspaces.life_home" if key == LIFE else "workspaces.healthcare_home"))
    response.headers["Cache-Control"] = "no-store"
    return response
