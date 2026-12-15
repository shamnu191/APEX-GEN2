from flask import Blueprint, g, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

from SIERRA_HEALTHCARE.app.core.workspaces import HEALTHCARE, LIFE, WORKSPACES, WORKSPACE_NAMES, workspace_entitled
from SIERRA_HEALTHCARE.app.federation import WORKSPACE
from SIERRA_HEALTHCARE.app.federation.transport import origin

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
    expected = request.headers.get("X-APEX-Entry-User")
    if expected is not None:
        if expected != str(current_user.id):
            return jsonify(ok=False, message="Your signed-in account changed. Sign in again.",
                           login_url=url_for("auth.login")), 401
        # The workspace hook checked current central grants and pending
        # workspace choice. No business content goes into this response.
        if session.get("active_workspace") != HEALTHCARE:
            session["active_workspace"] = HEALTHCARE
        return jsonify(ok=True, workspace=HEALTHCARE, user_id=expected,
                       destination_url=url_for("home.dashboard"))
    return redirect(url_for("home.dashboard"))


@bp.post("/workspaces/switch/prepare")
def prepare_switch():
    if not current_user.is_authenticated:
        return jsonify(ok=False, message="Please sign in again before switching workspaces.",
                       login_url=origin("healthcare") + "/login"), 401
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify(ok=False, message="Select an available workspace using a JSON object."), 400
    key = data.get("workspace")
    if key not in WORKSPACES:
        return jsonify(ok=False, message="Select an available workspace."), 400
    # The request hooks and this endpoint share one live, request-local
    # permission result. Never clear and re-query it within this read.
    shared_id = str(getattr(g, "shared_identity", current_user).id)
    if data.get("expected_user", shared_id) != shared_id:
        return jsonify(ok=False, message="Your signed-in account changed. Sign in again.",
                       login_url=origin("healthcare") + "/login"), 401
    if not workspace_entitled(current_user, key):
        return jsonify(ok=False, message="Your access to this workspace is not available.",
                       workspace=key, workspace_revoked=True), 403
    if current_user.must_change_password:
        return jsonify(ok=False, message="Change your password before switching workspaces.",
                       login_url=url_for("auth.change_password")), 401
    if session.get("workspace_choice_pending") or session.get("active_workspace") != key:
        session["workspace_choice_pending"] = False
        session["active_workspace"] = key
    # The peer's cookie cannot be verified from here. The browser reaches
    # its authenticated entry endpoint once, then opens the guarded Home.
    destination = url_for("home.dashboard") if key == WORKSPACE else url_for(
        "workspaces.life_home" if key == LIFE else "workspaces.healthcare_home")
    return jsonify(ok=True, workspace=key, workspace_name=WORKSPACE_NAMES[key],
                   user_id=shared_id, ready=True, local=key == WORKSPACE,
                   destination_url=destination)
