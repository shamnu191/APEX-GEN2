"""One authenticated API in each application. The workspace is fixed at registration."""
from importlib import import_module
from flask import Blueprint, g, request, jsonify, render_template, send_file
from flask_login import login_required, current_user
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import HTTPException
from ..application import PACKAGES
from . import settings, service
from .graph import Problem, required
from .registry import db


def register(app, workspace):
    bp = Blueprint("documents", __name__, url_prefix="/documents",
                   template_folder="templates", static_folder="static")
    authority = import_module(PACKAGES[workspace]+'.core.workspaces')

    @bp.before_request
    @login_required
    def authorize():
        state = authority.access_state(current_user)
        required(state.get("active") and state.get(workspace) and current_user.is_active)
        g.document_user = settings.Actor(workspace, int(current_user.id), bool(state["admin"]))
        if request.endpoint.startswith("documents.settings"):
            required(g.document_user.admin)
        if request.method == "POST" and request.endpoint != "documents.upload_file":
            required(request.is_json and 0 < (request.content_length or 0) <= 2**20,
                     "Use a valid settings or confirmation request.",400)
            required(isinstance(request.get_json(silent=True),dict),"Invalid request.",400)

    if workspace=='healthcare':
        @bp.get('/receipt-policy')
        def receipt_policy():
            from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.evidence import policy
            from SIERRA_HEALTHCARE.app.modules.damage_samples.services import grants
            from SIERRA_HEALTHCARE.app.core.security import module_permissions
            required(module_permissions(current_user,'warehouse_receipt').view or grants(current_user)['view'])
            return jsonify(policy(current_user))

    @bp.after_request
    def secure(response):
        if request.endpoint=='documents.static' and response.status_code==200:
            response.headers['Cache-Control']='private, max-age=86400, immutable'
        else:
            response.headers['Cache-Control']='private, no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        # Flask-WTF checks the same-origin Referer on HTTPS mutations.
        # The interactive settings page needs it for Test Connection, folder
        # selection and saving. Never send the Referer to a different origin.
        response.headers['Referrer-Policy']=(
            'same-origin' if request.endpoint=='documents.settings_page' else 'no-referrer')
        return response

    @bp.errorhandler(404)
    @bp.errorhandler(403)
    @bp.errorhandler(Exception)
    def problem(error):
        db().rollback()
        if isinstance(error,Problem):
            return jsonify(error=str(error)),error.status
        if isinstance(error, PermissionError):
            return jsonify(error="Document access denied."),403
        if isinstance(error,CSRFError):
            # Distinguish a rejected browser request from Microsoft, account
            # permissions and record lookup; never log a token or a full URL.
            app.logger.warning("Document CSRF rejected: endpoint=%s https=%s referer_present=%s",
                               request.endpoint,request.is_secure,bool(request.referrer))
            return jsonify(error="Security check failed. Reopen the page in APEX and retry."),400
        if isinstance(error,HTTPException):
            return jsonify(error="The document or record is unavailable for this account."),error.code
        if isinstance(error,(ValueError,TypeError,KeyError)):
            return jsonify(error="Invalid document details. Reopen the record and check the selection."),400
        app.logger.warning("Document operation failed (%s, %s)",request.endpoint,type(error).__name__)
        return jsonify(error="Document operation unavailable. Refresh this view before retrying."),503

    @bp.get("/settings")
    def settings_page():
        return render_template("documents/settings.html",title="Document Storage Settings")

    @bp.get("/settings/data")
    def settings_data():
        from .recovery import summary
        return jsonify(**settings.setup_view(g.document_user),recovery=summary(g.document_user))

    @bp.get("/settings/recovery")
    def settings_recovery():
        from .recovery import summary
        return jsonify(summary(g.document_user))

    @bp.post("/settings/<operation>")
    def settings_update(operation):
        actor=g.document_user
        data=request.get_json()
        if operation=="folders":
            return jsonify(settings.picker(actor,data))
        if operation=="test":
            return jsonify(settings.test(actor,data.get("approve",False),data.get("outside_folder"),
                                         outside_confirmation=data.get("outside_confirmation")))
        required(operation=="save","Unknown settings action.",404)
        settings.configure(actor,data)
        return jsonify(settings.setup_view(actor))

    @bp.get('/tasks/policy')
    def task_policy():
        return jsonify(service.task_files.listing(g.document_user))

    record="/records/<code>/<int:pk>"

    @bp.get(record)
    def slots(code,pk):
        return jsonify(service.listing(g.document_user,code,pk))

    @bp.post(record+"/confirm")
    def confirm(code,pk):
        return jsonify(service.listing(g.document_user,code,pk,confirm=True))

    @bp.post(record+"/upload/<int:tid>")
    def upload_file(code,pk,tid):
        actor = g.document_user
        if code != 'tasks':
            return jsonify(id=service.upload(actor,code,pk,tid))
        required(request.headers.get('X-Task-Workspace') == actor.workspace and
                 request.headers.get('X-Task-Viewer') == str(actor.id),
                 'The account or workspace changed. Reopen the task.')
        fid = service.upload(actor,code,pk,tid)
        owner,row = service.file_for(actor,code,pk,fid)
        required(service.verified(row), 'Reopen the task to verify this upload.',409)
        return jsonify(id=fid,file=service.public_file(actor,row,owner,row['policy'],code=code,pk=pk))

    @bp.route(record+"/files/<int:fid>/<op>",methods=["GET","POST"])
    def document_file(code,pk,fid,op):
        if request.method=="POST":
            required(op in ("remove","recover","missing","restore"),"Invalid document action.",400)
            result=service.file_operation(g.document_user,code,pk,fid,op,request.json.get("confirmation"))
            return jsonify(ok=True,**(result or {}))
        required(op in ("preview","download") and request.method=="GET","Choose a file action.",405)
        stream,row=service.download(g.document_user,code,pk,fid,op)
        response=send_file(stream,download_name=row["download_name"],mimetype=row["media"],
                           as_attachment=op=="download",conditional=False,etag=False)
        response.headers["Content-Security-Policy"]="sandbox; default-src 'none'; frame-ancestors 'self'"
        response.content_length=row["bytes"]
        return response

    from .registry import component_hosts
    from ..release import BUILD
    app.jinja_env.globals.update(document_hosts=component_hosts(workspace),document_release=BUILD)
    app.register_blueprint(bp)
