"""Workspace shells share the existing ERP business services and database."""

def init_workspaces(app):
    from flask_login import current_user
    from SIERRA_HEALTHCARE.app.core.workspaces import enforce_workspace_access, workspace_context
    from .routes import bp
    app.register_blueprint(bp)
    app.before_request(enforce_workspace_access)
    app.context_processor(lambda: workspace_context(current_user))
