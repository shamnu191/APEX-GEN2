from __future__ import annotations

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, send_file, url_for
from hashlib import sha256
import json
from flask_login import current_user, login_required

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.home.customization import (
    authorized_catalog,
    build_custom_dashboard_context,
    configure_widget,
    dashboard_specs,
    dashboard_storage_ready,
    item_lookup as dashboard_item_lookup,
    reset_layout as reset_dashboard_layout,
    save_layout as save_dashboard_layout,
    validate_widget_spec,
    widget_payload,
    widget_registry,
)
from SIERRA_HEALTHCARE.app.modules.home.services import _dashboard_permission_map

bp = Blueprint("home", __name__, url_prefix="/home", template_folder="templates")


def _browser_spec(spec):
    """Keep BIGINTs exact in JavaScript while ORM and Excel use native values."""
    return {key: str(value) if (key == "id" or key.endswith("_id")) and value is not None else value
            for key, value in spec.items()}


def _browser_widget(widget):
    return {**widget, "spec": _browser_spec(widget["spec"])}


def _widget_html(widget):
    # widget_payload already resolved the authorized data and links. A fragment
    # needs no second launcher, notification feed or global page context.
    return current_app.jinja_env.get_template("home/_widget.html").render(widget=widget, edit_markup=True)


@bp.before_request
def _check_home_scope():
    # An old tab must not load or change the new account's layout when another
    # tab signs in. This optional client hint can only narrow session access.
    if request.endpoint not in {"home.dashboard", "home.display_preferences"}:
        # Keep speculative navigation from initiating dashboard reads.
        if any("prefetch" in request.headers.get(header, "").lower()
               for header in ("Sec-Purpose", "Purpose", "X-Moz")):
            return "", 204
    scope = request.headers.get("X-APEX-Home-Scope")
    if scope and current_user.is_authenticated:
        from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
        if scope != f"{current_workspace()}/{current_user.id}":
            return jsonify(ok=False, error="Your workspace or account changed. Reopen the page."), 409


@bp.after_request
def _private_home_response(response):
    # A workspace handoff, dashboard and its fragments are per authenticated
    # principal. Never reuse either representation in another tab or scope.
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.update(("Cookie", "X-APEX-Workspace", "X-APEX-Workspace-Preview"))
    return response


@bp.get("/")
@login_required
def dashboard():
    requested_user = request.args.get("entry_user")
    if requested_user is not None:
        from SIERRA_HEALTHCARE.app.core.identity_presentation import login_presentation
        if not requested_user or requested_user != login_presentation(current_user)["shared_login_id"]:
            abort(403)
    if request.headers.get("X-APEX-Workspace-Preview") == "1":
        # Verify the shared principal without building navigation or Analytics.
        from SIERRA_HEALTHCARE.app.core.identity_presentation import login_presentation
        from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, workspace_entitled
        workspace = current_workspace()
        if (request.headers.get("X-APEX-Workspace") != workspace
                or request.headers.get("Sec-Fetch-Dest", "empty") != "empty"
                or not workspace_entitled(current_user, workspace)):
            abort(403)
        principal_id = login_presentation(current_user)["shared_login_id"]
        if not principal_id:
            abort(403)
        return current_app.jinja_env.get_template("home/_preview.html").render(
            workspace_key=workspace, shared_login_id=principal_id)
    # Legacy profile links explicitly requested dashboard editing. A secure
    # workspace handoff always lands on Home, even with stale query parameters.
    if requested_user is None:
        actions = {key: "1" for key in ("edit", "reset")
                   if request.args.get(key, "").strip().lower() in {"1", "true", "yes"}}
        if actions:
            return redirect(url_for("home.analytics", **actions))
    from flask import g
    g.rendering_launcher = True
    try:
        return render_template("home/launcher.html")
    finally:
        g.rendering_launcher = False


@bp.get("/analytics", strict_slashes=False)
@login_required
def analytics():
    """Only an explicit visit loads the current user's authorized layout."""
    context = build_custom_dashboard_context(current_user)
    context["widget_specs"] = [_browser_spec(spec) for spec in context["widget_specs"]]
    context["widget_data_url"] = url_for("home.widget_data")
    storage_ready = bool(context.get("dashboard_storage_ready"))
    context["start_edit_mode"] = storage_ready and request.args.get("edit", "").strip().lower() in {"1", "true", "yes"}
    context["start_reset_prompt"] = storage_ready and request.args.get("reset", "").strip().lower() in {"1", "true", "yes"}
    return render_template("home/dashboard.html", **context)


@bp.get("/widget/data")
@login_required
def widget_data():
    """One current user's configured widget; no other business widget is run."""
    instance = str(request.args.get("instance_key") or "")[:200]
    try:
        perms = _dashboard_permission_map(current_user)
        specs, _ = dashboard_specs(current_user, perms=perms, storage_ready=True)
        spec = next((row for row in specs if row["instance_key"] == instance), None)
        if spec is None:
            return jsonify(ok=False, error="This widget is no longer on your Analytics dashboard."), 404
        widget = widget_payload(current_user, spec, perms=perms)
        response = jsonify(ok=True, html=_widget_html(widget))
        if spec['widget_key'] == 'attention_required':
            db.session.commit()
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = "Cookie"
        return response
    except PermissionError:
        db.session.rollback()
        return jsonify(ok=False, error="This widget is no longer available in your current scope."), 403
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning("Analytics widget load failed user_id=%s error_type=%s", current_user.id, type(exc).__name__)
        return jsonify(ok=False, error="Unable to load this widget. Retry this widget to try again."), 503


@bp.get("/widget/options")
@login_required
def widget_options():
    from SIERRA_HEALTHCARE.app.modules.home.customization import dashboard_filter_options
    try:
        response = jsonify(ok=True, **dashboard_filter_options(current_user,
            request.args.get("widget_key"), request.args.get("kind"),
            request.args.get("q"), request.args.get("selected_id")))
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = "Cookie"
        return response
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 403
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning("Analytics filter load failed user_id=%s error_type=%s", current_user.id, type(exc).__name__)
        return jsonify(ok=False, error="Unable to load these filter options. Search again to retry."), 503


@bp.get("/widget/catalog")
@login_required
def widget_catalog():
    # Metadata only: shared navigation/permissions, never operational row counts.
    catalog = authorized_catalog(current_user)
    version = sha256(json.dumps(catalog, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:20]
    response = jsonify(ok=True, catalog=catalog, catalog_version=version)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Cookie"
    return response


@bp.post("/layout/save")
@login_required
def save_layout():
    if not dashboard_storage_ready():
        return jsonify({"ok": False, "error": "Dashboard customization requires the latest database migration. Run flask db upgrade, then refresh Analytics."}), 503
    payload = request.get_json(silent=True) or {}
    try:
        widgets = save_dashboard_layout(current_user, payload.get("widgets"))
        return jsonify({"ok": True, "message": "Analytics dashboard saved.", "widgets": [_browser_spec(spec) for spec in widgets]})
    except PermissionError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "error": str(exc)}), 403
    except ValueError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Unable to save Analytics. Your previous layout was kept."}), 500


@bp.post("/layout/reset")
@login_required
def reset_layout():
    if not dashboard_storage_ready():
        return jsonify({"ok": False, "error": "Dashboard customization requires the latest database migration. Run flask db upgrade, then refresh Analytics."}), 503
    try:
        reset_dashboard_layout(current_user)
        context = build_custom_dashboard_context(current_user)
        return jsonify(ok=True, message="Analytics dashboard reset to the permission-aware default.",
            widgets=[_browser_spec(spec) for spec in context['widget_specs']],
            html=current_app.jinja_env.get_template('home/_widget_list.html').render(widgets=context['widgets'], edit_markup=True))
    except Exception:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Unable to reset Analytics. Your current layout was kept."}), 500


@bp.post("/widget/preview")
@login_required
def widget_preview():
    payload = request.get_json(silent=True) or {}
    try:
        spec = validate_widget_spec(current_user, payload, 1, _dashboard_permission_map(current_user))
        widget = widget_payload(current_user, spec)
        html = _widget_html(widget)
        return jsonify({"ok": True, "widget": _browser_widget(widget), "html": html})
    except PermissionError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "error": str(exc)}), 403
    except ValueError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Unable to refresh this widget with the selected filters."}), 500


@bp.post("/widget/configure")
@login_required
def widget_configure():
    if not dashboard_storage_ready():
        return jsonify({"ok": False, "error": "Apply requires the latest dashboard migration. Run flask db upgrade, then refresh Analytics."}), 503
    try:
        widget, identity_map = configure_widget(current_user, request.get_json(silent=True) or {})
        html = _widget_html(widget)
        return jsonify({"ok": True, "widget": _browser_widget(widget), "html": html, "identity_map": identity_map,
                        "message": "Analytics parameters saved."})
    except PermissionError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "error": str(exc)}), 403
    except ValueError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Unable to save this configuration. Your previous settings were kept."}), 500


@bp.get("/items/search")
@login_required
def item_lookup():
    try:
        return jsonify({"ok": True, **dashboard_item_lookup(current_user, request.args.get("q", ""), request.args.get("page", 1, type=int), request.args.get("widget_key", ""))})
    except PermissionError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 403


def _json_safe(value):
    from datetime import date, datetime
    from decimal import Decimal
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


@bp.post("/widget/details")
@login_required
def widget_details():
    payload = request.get_json(silent=True) or {}
    try:
        perms = _dashboard_permission_map(current_user)
        spec = validate_widget_spec(current_user, payload, 1, perms)
        # validate_widget_spec has rechecked the widget and every filter scope.
        # Legacy detail services query their own dataset; do not also compute the chart.
        from SIERRA_HEALTHCARE.app.modules.home.metric_registry import DOMAINS
        if spec["widget_key"] in DOMAINS:
            widget = widget_payload(current_user, spec, perms=perms)
            from SIERRA_HEALTHCARE.app.modules.home.metric_selection import SERIES_FIELDS
            data = widget["data"]
            labels = data.get("series_labels") or []
            return jsonify({"ok": True, "detail": {"title": data.get("title_override") or widget["definition"]["title"],
                "columns": ["Parameter / Period", *labels],
                "rows": [[point.get("label"), *[point.get(field, 0) for field in SERIES_FIELDS[:len(labels)]]] for point in data.get("points", [])],
                "subtitle": data.get("subtitle", ""), "total_rows": len(data.get("points", []))}})
        from SIERRA_HEALTHCARE.app.modules.home.mnc_analytics import analytics_detail_bundle
        from SIERRA_HEALTHCARE.app.modules.home.planning_analytics import PLANNING_KEYS, planning_detail_bundle
        if spec.get("widget_key") in PLANNING_KEYS:
            bundle = planning_detail_bundle(current_user, spec, limit=500)
        else:
            bundle = analytics_detail_bundle(current_user, spec, perms, limit=500)
        return jsonify({"ok": True, "detail": _json_safe(bundle)})
    except PermissionError as exc:
        db.session.rollback(); return jsonify({"ok": False, "error": str(exc)}), 403
    except ValueError as exc:
        db.session.rollback(); return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception:
        db.session.rollback(); return jsonify({"ok": False, "error": "Unable to load authorized analytics detail."}), 500


@bp.post("/widget/excel")
@login_required
def widget_excel():
    payload = request.get_json(silent=True) or {}
    try:
        perms = _dashboard_permission_map(current_user)
        spec = validate_widget_spec(current_user, payload, 1, perms)
        widget = widget_payload(current_user, spec, perms=perms)
        from SIERRA_HEALTHCARE.app.modules.home.analytics_excel import build_widget_workbook
        stream, filename = build_widget_workbook(current_user, spec, widget)
        return send_file(stream, as_attachment=True, download_name=filename, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    except PermissionError as exc:
        db.session.rollback(); return jsonify({"ok": False, "error": str(exc)}), 403
    except ValueError as exc:
        db.session.rollback(); return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception:
        db.session.rollback(); return jsonify({"ok": False, "error": "Unable to generate this Analytics Excel report."}), 500


@bp.get("/analytics/excel")
@login_required
def analytics_excel():
    try:
        perms = _dashboard_permission_map(current_user)
        specs, _customized = dashboard_specs(current_user, perms=perms)
        widgets = []
        registry = widget_registry(current_user)
        for spec in specs:
            # The report contains KPI and chart data. Do not refresh a task
            # queue, attention summary or shortcut while generating a workbook.
            if registry[spec["widget_key"]].widget_type in {"LIST", "TASK", "SHORTCUT", "QUICK_LINK"}:
                continue
            widget = widget_payload(current_user, spec, perms=perms)
            if widget.get("data", {}).get("kind") in {"chart", "kpi"}:
                widgets.append(widget)
        from SIERRA_HEALTHCARE.app.modules.home.analytics_excel import build_home_workbook
        stream, filename = build_home_workbook(current_user, widgets)
        return send_file(stream, as_attachment=True, download_name=filename, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    except PermissionError as exc:
        db.session.rollback(); return jsonify({"ok": False, "error": str(exc)}), 403
    except ValueError as exc:
        db.session.rollback(); return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception:
        db.session.rollback(); return jsonify({"ok": False, "error": "Unable to generate the Analytics report."}), 500


def _public_preferences(prefs):
    # Storage order is internal. The authorized specs already expose ordered,
    # string-safe instance keys for the authenticated dashboard.
    return {key: value for key, value in prefs.items() if key != "_widget_order"}


@bp.route('/display-preferences', methods=['GET','POST'])
@login_required
def display_preferences():
    from SIERRA_HEALTHCARE.app.modules.home.ui_preferences import read_preferences,save_preference
    if request.method=='GET':return jsonify(ok=True,preferences=_public_preferences(read_preferences(current_user)))
    data=request.get_json(silent=True) or {}
    if not isinstance(data,dict):return jsonify(ok=False,error='Invalid preferences.'),400
    try:
        prefs=save_preference(current_user,str(data.get('key') or ''),data.get('value'))
        db.session.commit();return jsonify(ok=True,preferences=_public_preferences(prefs))
    except ValueError as exc:
        db.session.rollback();return jsonify(ok=False,error=str(exc)),400


@bp.get('/attention')
@login_required
def attention_queue():
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page=list_size()
    category=str(request.args.get("category") or "")
    from SIERRA_HEALTHCARE.app.core.pagination import Page
    from SIERRA_HEALTHCARE.app.modules.home.attention import allowed_categories,queue_statement,record_url
    definition=next((r for r in allowed_categories(current_user) if r['key']==category),None)
    if definition is None:abort(403)
    # Use one identity per business record, as in the indexed summary.
    queue=queue_statement(current_user,category)
    stmt=queue.distinct(queue.selected_columns.id).subquery()
    from sqlalchemy import select,func
    total=db.session.execute(select(func.count()).select_from(stmt)).scalar_one()
    page_number=max(1,request.args.get('page',1,type=int) or 1)
    if page_number > max(1,(total+per_page-1)//per_page):page_number=1
    rows=list(db.session.execute(select(stmt).order_by(stmt.c.id.desc()).limit(per_page).offset((page_number-1)*per_page)).mappings())
    page=Page(items=rows,page=page_number,per_page=per_page,total=total)
    return render_template('home/attention_queue.html',definition=definition,queue_page=page,record_url=lambda row:record_url(current_user,category,row.id))
