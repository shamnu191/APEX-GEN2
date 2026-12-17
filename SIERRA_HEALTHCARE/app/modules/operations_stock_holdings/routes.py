"""Healthcare-only Operations views, with independent backend action grants."""
from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings import services as canonical
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.accounting import HoldingError, whole
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.reporting import holding_filter_values, holding_summary_statement, holding_identity_statement, STATES
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.routes import (
    _page_rows, _page_json, holding_details_response, holding_history_response, holding_return_locations_response,
)
from SIERRA_HEALTHCARE.app.modules.transfer_out.services import TransferOutValidationError
from .models import OperationsStockHoldingOrigin as Origin
from . import queries, services, rules

bp = Blueprint("operations_stock_holdings", __name__, url_prefix="/operations/stock-holding", template_folder="templates")
view = permission_required("operations_stock_holdings", "view")
edit = permission_required("operations_holding_create", "edit")


@bp.before_request
def healthcare_only():
    if current_workspace() != "healthcare":
        abort(404)
    if request.content_length and request.content_length > 2 * 1024 * 1024:
        abort(413)


@bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.vary.add("Cookie")
    return response


@bp.context_processor
def holding_navigation():
    return {"page_navigation": {"kind": "main" if request.endpoint.endswith("list_holdings") else "detail",
        "list_url": url_for("operations_stock_holdings.list_holdings"),
        "back_url": url_for("auth.module_hub", module_key="operations"), "label": "Operations",
        "workspace": "healthcare", "endpoint": request.endpoint}}


def rights():
    result = {key: module_permissions(current_user, "operations_holding_" + key).edit
              for key in ("create", "release", "cancel", "transfer", "reconcile")}
    result["transfer"] = result["transfer"] and canonical.exact_transfer_allowed(current_user)
    return result


def config(mode, holding_id=None):
    return {"mode": mode, "actor": str(current_user.id), "holding_id": str(holding_id) if holding_id else None,
            "base": url_for("operations_stock_holdings.list_holdings").rstrip("/"),
            "today": business_today().isoformat(), "rights": rights()}


def origin(holding_id):
    result = db.session.get(Origin, holding_id)
    if not result:
        abort(404)
    return result


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise HoldingError("A valid JSON request is required.")
    return data


@bp.errorhandler(HoldingError)
@bp.errorhandler(TransferOutValidationError)
@bp.errorhandler(ValueError)
def invalid(error):
    db.session.rollback()
    return jsonify(ok=False, message=str(error)), 400


@bp.get("/")
@login_required
@view
def list_holdings():
    if request.args.get('_facets') == '1':
        from SIERRA_HEALTHCARE.app.core.facets import Facet,enum,render_facets
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding as Holding
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.reporting import apply_holding_filters
        def metadata(values):
            filters=holding_filter_values(values);filters['status']=''
            statement=select(Holding.id).join(Warehouse,Warehouse.id==Holding.warehouse_id)\
                .where(Holding.id.in_(select(Origin.holding_id)))
            return apply_holding_filters(statement,None,filters)
        return render_facets(metadata,{'warehouse_id':Facet(Holding.warehouse_id,Warehouse.warehouse_code),
            'status':enum(*STATES)})
    filters = holding_filter_values(request.args)
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding as Holding
    from SIERRA_HEALTHCARE.app.core.pagination import Page, paginate
    identity_page = paginate(holding_identity_statement(filters).where(Holding.id.in_(select(Origin.holding_id))),
                             request.args.get('page', 1), per_page=10)
    stmt = holding_summary_statement(filters, holding_ids=identity_page.items).where(Holding.id.in_(identity_page.items))
    rows = list(db.session.execute(stmt).mappings()) if identity_page.items else []
    page = Page(rows, identity_page.page, identity_page.per_page, identity_page.total)
    warehouses = list(db.session.scalars(select(Warehouse).order_by(Warehouse.warehouse_code)))
    return render_template("operations_stock_holdings/list.html", page=page, filters=filters,
                           warehouses=warehouses, statuses=STATES, cfg=config("list"))


@bp.get("/new")
@login_required
@view
@edit
def create_page():
    warehouses = list(db.session.scalars(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code)))
    return render_template("operations_stock_holdings/create.html", cfg=config("create"), warehouses=warehouses)


@bp.get("/<int:holding_id>")
@login_required
@view
def detail_page(holding_id):
    origin(holding_id)
    return render_template("operations_stock_holdings/detail.html", cfg=config("detail", holding_id))


@bp.get("/<int:holding_id>/details")
@login_required
@view
def details(holding_id):
    saved = origin(holding_id)
    response = holding_details_response(holding_id, rights())
    data = response.get_json()
    data["holding"]["required_items"] = saved.required_items
    data["holding"]["origin"] = "Operations"
    return jsonify(data)


@bp.get("/<int:holding_id>/history")
@login_required
@view
def history(holding_id):
    origin(holding_id)
    return holding_history_response(holding_id)


@bp.get("/<int:holding_id>/return-locations")
@login_required
@view
def return_locations(holding_id):
    origin(holding_id)
    return holding_return_locations_response(holding_id, rights())


@bp.get('/<int:holding_id>/reconcile/preview')
@login_required
@view
@permission_required('operations_holding_reconcile','edit')
def reconcile_preview(holding_id):
    from .reconciliation import reviewed_state
    try:
        _,_,review=reviewed_state(holding_id,current_user.id)
        return jsonify(ok=True,review=review)
    except (ValueError,PermissionError) as exc:
        db.session.rollback()
        return jsonify(ok=False,message=str(exc)),403 if isinstance(exc,PermissionError) else 409


@bp.post('/<int:holding_id>/reconcile')
@login_required
@view
@permission_required('operations_holding_reconcile','edit')
def reconcile_apply(holding_id):
    from .reconciliation import reconcile
    data=body()
    try:
        result=reconcile(holding_id=holding_id,actor_id=current_user.id,data=data)
        return jsonify(ok=True,result=result,message='Physical return and in-place reservation confirmed.')
    except (ValueError,PermissionError) as exc:
        db.session.rollback()
        return jsonify(ok=False,message=str(exc),not_applied=canonical.request_definitely_not_applied(current_user.id,data.get('idempotency_key'))),409


@bp.get("/items")
@login_required
@view
@edit
def items():
    wid = whole(request.args["warehouse_id"], "Warehouse") if request.args.get("warehouse_id") else None
    iid = whole(request.args["item_id"], "Item") if request.args.get("item_id") else None
    page = _page_rows(queries.item_statement(request.args.get("q", "").strip()[:255], wid, iid))
    rows = [{**dict(row), "item_id": str(row["item_id"]), "available_qty": str(row["available_qty"]), "uom": "PCS" if row["stock_uom"] == "H87" else (row["stock_uom"] or "units")} for row in page.items]
    return jsonify(**_page_json(page, rows))


@bp.get("/sources")
@login_required
@view
@edit
def sources():
    wid, iid = whole(request.args.get("warehouse_id"), "Warehouse"), whole(request.args.get("item_id"), "Item")
    whole(request.args.get("required_qty"), "Required Holding Quantity")
    active = queries.eligible_sources(wid, (iid,)).subquery("osh_sources_page")
    page = _page_rows(select(active).order_by(*queries.source_order(active.c)))
    available = db.session.scalar(select(func.coalesce(func.sum(active.c.available_qty), 0)))
    return jsonify(**_page_json(page, [queries.serialize_source(row) for row in page.items]), available_qty=str(available))


@bp.post("/proposal")
@login_required
@view
@edit
def proposal():
    data = body()
    wid, iid = whole(data.get("warehouse_id"), "Warehouse"), whole(data.get("item_id"), "Item")
    required = whole(data.get("required_qty"), "Required Holding Quantity")
    item = db.session.get(Item, iid)
    warehouse = db.session.get(Warehouse, wid)
    if not item or not item.is_active or not warehouse or not warehouse.is_active:
        raise HoldingError("Select an active Item and Warehouse.")
    rows = queries.source_rows(wid, (iid,))
    selected, remaining = rules.fefo_proposal(rows, required)
    return jsonify(ok=True, rows=[queries.serialize_source(row) for row in selected],
                   required_qty=str(required), selected_qty=str(required-remaining), remaining_qty=str(remaining),
                   available_qty=str(sum(int(r["available_qty"]) for r in rows)),
                   message="Select at most 500 stock sources per Holding." if remaining and len(selected) == rules.MAX_SOURCES else "")


@bp.post("/check")
@login_required
@view
@edit
def check():
    data = body()
    result = services.check_draft(warehouse_id=data.get("warehouse_id"), items=data.get("items"),
                                  lines=data.get("lines"), complete=data.get("complete") is True)
    return jsonify(ok=True, items=result)


def write(service, holding_id=None):
    data = body()
    try:
        common = dict(actor_id=current_user.id, idempotency_key=data.get("idempotency_key"), permission_scope="operations")
        if service is canonical.create_holding:
            result = service(**common, warehouse_id=data.get("warehouse_id"), held_for=data.get("held_for"),
                remarks=data.get("remarks"), lines=data.get("lines"), required_items=data.get("items"))
        else:
            common.update(holding_id=holding_id, reason=data.get("reason"), return_locations=data.get("return_locations"))
            if service is not canonical.cancel_holding:
                common["lines"] = data.get("lines")
            if service is canonical.transfer_holding:
                common["transfer_date"] = data.get("transfer_date")
            result = service(**common)
        return jsonify(ok=True, result=result, message=f"{result['holding_ref']}: {result['kind'].lower()} confirmed.")
    except (HoldingError, TransferOutValidationError, ValueError) as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc), not_applied=canonical.request_definitely_not_applied(current_user.id, data.get("idempotency_key"))), 409
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 403
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error("Operations Holding failed (%s); transaction rolled back.", type(exc).__name__)
        return jsonify(ok=False, message="The Holding action could not be verified. Retry the same saved request."), 409


@bp.post("/create")
@login_required
@view
@edit
def create():
    return write(canonical.create_holding)


@bp.post("/<int:holding_id>/release")
@login_required
@view
@permission_required("operations_holding_release", "edit")
def release(holding_id):
    origin(holding_id)
    return write(canonical.release_holding, holding_id)


@bp.post("/<int:holding_id>/cancel")
@login_required
@view
@permission_required("operations_holding_cancel", "edit")
def cancel(holding_id):
    origin(holding_id)
    return write(canonical.cancel_holding, holding_id)


@bp.post("/<int:holding_id>/transfer")
@login_required
@view
@permission_required("operations_holding_transfer", "edit")
def transfer(holding_id):
    origin(holding_id)
    return write(canonical.transfer_holding, holding_id)


@bp.get("/export.xlsx")
@login_required
@view
def export_holdings():
    from .reporting import workbook
    from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename
    try:
        filters = holding_filter_values(request.args)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    return send_file(workbook(filters), as_attachment=True,
        download_name=excel_report_filename("APEX_Operations_Stock_Holding"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)
