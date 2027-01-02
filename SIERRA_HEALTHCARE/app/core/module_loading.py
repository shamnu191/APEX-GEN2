"""Presentation metadata for the shared module loader; no database or requests.

The authorized navigation catalog has already been resolved by the normal shell.
Reuse it here so new registered modules inherit labels without another route map
or permission system. Loading never authorizes or writes a business operation.
"""
from __future__ import annotations

from urllib.parse import urlsplit

from flask import g, make_response, request, url_for
from werkzeug.exceptions import HTTPException
from werkzeug.routing import BuildError


def module_label(endpoint: str, title: str) -> str:
    if endpoint == "operations.order_tracking" and title == "Sales Orders":
        return "Sales PO"
    if endpoint == "invoices.list_invoices" and title == "Invoices":
        return "Invoicing"
    if endpoint.startswith("factory_dispatch."):
        return "Factory Dispatch"
    if endpoint.startswith("factory.") and not title.startswith("Factory"):
        return "Factory " + title
    if endpoint.startswith(("warehouse_receipts.", "local_factory_receiving.")):
        return "Warehouse Receiving"
    return title or "ERP"


def loading_context(modules, page_title: str) -> dict:
    from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, workspace_url_for

    destinations = []
    seen = set()

    def add(endpoint, label, resolved=None, **values):
        try:
            path = urlsplit(resolved or workspace_url_for(endpoint, **values)).path
        except BuildError:
            return
        if path in seen:
            return
        seen.add(path)
        destinations.append({"path": path, "label": module_label(endpoint, label)})

    for module in modules:
        add(module["landing_endpoint"], module["name"], module.get("landing_url"), **module.get("landing_kwargs", {}))
        for link in module.get("links", ()):
            add(link["endpoint"], link["label"], link.get("url"))
    for endpoint, title in (("home.dashboard", "Home"), ("workspaces.life_home", "Home"),
                            ("auth.modules_page", "Modules"), ("auth.my_profile", "My Profile"),
                            ("table_layouts.personal_manager", "Table Customization")):
        add(endpoint, title)
    g.apex_loading_label = module_label(request.endpoint or "", page_title)
    return {"label": g.apex_loading_label,
            "workspace": current_workspace(), "destinations": destinations,
            "loginUrl": url_for("auth.login"), "homeUrl": url_for("index"),
            "method": request.method}


def register_module_loading(app):
    """Safe HTML errors even when the ordinary SQL-backed shell cannot render.

Do not change API error contracts, retry POSTs, or run a second database lookup
while handling a failed request. The error page contains no operational data.
"""
    def document_error(exc):
        wants_json = (request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest"
                      or request.accept_mimetypes.best == "application/json")
        from SIERRA_HEALTHCARE.app.federation.transport import RemoteError
        if wants_json and isinstance(exc,RemoteError):
            from flask import jsonify
            return jsonify(ok=False,error=str(exc)),exc.status
        if wants_json:
            return exc if isinstance(exc, HTTPException) else ("Server error", 500)
        from SIERRA_HEALTHCARE.app.core.navigation import MODULE_REGISTRY, PAGE_TITLE_OVERRIDES
        endpoint = request.endpoint or ""
        title = PAGE_TITLE_OVERRIDES.get(endpoint, "ERP")
        for module in MODULE_REGISTRY:
            for link in module.links:
                if (endpoint in link.active_endpoints or
                        any(endpoint == candidate for _, candidate in link.candidates) or
                        any(endpoint.startswith(prefix) for prefix in link.active_prefixes)):
                    title = link.label
        # Direct Jinja rendering deliberately avoids context processors that may
        # rely on the database whose failure led to this page.
        from SIERRA_HEALTHCARE.app.independent.errors import FactoryTransitionRequired
        from SIERRA_HEALTHCARE.app.federation.transport import RemoteError
        from SIERRA_HEALTHCARE.app.federation import WORKSPACE
        transition_required = isinstance(exc, FactoryTransitionRequired)
        html = app.jinja_env.get_template("errors/module_load.html").render(
            module_label=module_label(endpoint, title),
            workspace_name="Sierra Life" if WORKSPACE == "life" else "Sierra Healthcare",
            safe_retry=request.method == "GET", retry_url=request.script_root+request.full_path.rstrip("?"),
            home_url=url_for("index"), static_url=lambda path: url_for("static", filename=path),
            recovery_message=exc.description if (transition_required or getattr(exc,"code",None)==503) else str(exc) if isinstance(exc,RemoteError) else None,
            recovery_title="Factory transition not complete" if transition_required else "Connection unavailable" if isinstance(exc,RemoteError) else None,
        )
        response = make_response(html, int(getattr(exc, "code", None) or getattr(exc,"status",None) or 500))
        response.headers["Cache-Control"] = "no-store"
        return response

    from sqlalchemy.exc import OperationalError, InterfaceError
    from werkzeug.exceptions import ServiceUnavailable
    def database_error(exc):
        app.logger.warning('Workspace database unavailable: %s', type(exc).__name__)
        return document_error(ServiceUnavailable(description='This workspace database is unavailable. Retry after the database connection is restored.'))
    app.register_error_handler(OperationalError,database_error)
    app.register_error_handler(InterfaceError,database_error)
    from SIERRA_HEALTHCARE.app.federation.transport import RemoteError
    app.register_error_handler(RemoteError,document_error)
    for status in (500, 502, 503, 504):
        app.register_error_handler(status, document_error)
