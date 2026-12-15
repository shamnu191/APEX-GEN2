"""Workspace shells share the existing ERP business services and database."""

def init_workspaces(app):
    from flask import current_app, request
    from flask_login import current_user
    from SIERRA_HEALTHCARE.app.federation.transport import origin
    from SIERRA_HEALTHCARE.app.core.workspaces import enforce_workspace_access, workspace_context
    from .routes import bp
    app.register_blueprint(bp)
    app.before_request(enforce_workspace_access)
    app.context_processor(lambda: workspace_context(current_user))

    @app.after_request
    def protect_entry_failure(response):
        if (request.endpoint != "home.dashboard" or "entry_user" not in request.args
                or response.status_code < 400):
            return response
        # A failed final navigation cannot leave the previous tab's transition
        # running or render any private shell. Retry always rechecks Home.
        response.set_data(current_app.jinja_env.get_template("workspaces/entry_error.html").render(
            return_url=origin("life") + "/home/",
            login_url=origin("healthcare") + "/login",
            denied=response.status_code in {401, 403}))
        response.content_type = "text/html; charset=utf-8"
        response.headers["Cache-Control"] = "private, no-store"
        return response
