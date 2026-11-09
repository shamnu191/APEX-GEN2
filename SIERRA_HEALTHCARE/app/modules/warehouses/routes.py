from __future__ import annotations

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import or_, select

from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.warehouses.services import WarehouseValidationError, create_warehouse, update_warehouse

bp = Blueprint("warehouses", __name__, url_prefix="/masters/warehouses", template_folder="templates")
view_required = permission_required("warehouses", "view")
edit_required = permission_required("warehouses", "edit")


def _bool(value, default=False) -> bool:
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "active"}


def _payload(row: Warehouse, *, can_edit: bool) -> dict:
    return {
        "id": int(row.id), "warehouse_code": row.warehouse_code, "warehouse_name": row.warehouse_name,
        "is_rack_based": bool(row.is_rack_based), "is_3d_enabled": bool(row.is_3d_enabled),
        "is_active": bool(row.is_active), "status": "Active" if row.is_active else "Inactive",
        "description": row.description or "", "address": row.address or "",
        "created_at": format_business_date(row.created_at), "updated_at": format_business_date(row.updated_at),
        "can_edit": bool(can_edit),
    }



def _filtered_list_warehouses(args):
    from werkzeug.datastructures import MultiDict
    args = MultiDict(args)
    q = args.get("q", "").strip()
    status = args.get("status", "").strip().upper()
    stmt = select(Warehouse)
    if status == "ACTIVE":
        stmt = stmt.where(Warehouse.is_active.is_(True))
    elif status == "INACTIVE":
        stmt = stmt.where(Warehouse.is_active.is_(False))
    else:
        status = ""
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Warehouse.warehouse_code.ilike(pattern), Warehouse.warehouse_name.ilike(pattern)))
    return stmt, q, status


@bp.get("/")
@login_required
@view_required
def list_warehouses():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import Facet, enum, render_facets
        return render_facets(lambda a: _filtered_list_warehouses(a)[0], {'status': enum('ACTIVE','INACTIVE')})
    stmt, q, status = _filtered_list_warehouses(request.args)
    page = paginate(stmt.order_by(Warehouse.warehouse_code.asc(), Warehouse.id.asc()), page=request.args.get("page", 1, type=int))
    return render_template(
        "warehouses/list.html", warehouses_page=page, q=q, status_filter=status,
        warehouse_permissions=module_permissions(current_user, "warehouses"),
    )


@bp.get("/<int:warehouse_id>/details")
@login_required
@view_required
def warehouse_details(warehouse_id: int):
    row = db.get_or_404(Warehouse, warehouse_id)
    return jsonify(ok=True, warehouse=_payload(row, can_edit=module_permissions(current_user, "warehouses").edit))


@bp.post("/create")
@login_required
@edit_required
def create_warehouse_route():
    data = request.get_json(silent=True) or request.form
    try:
        row = create_warehouse(
            actor_id=current_user.id,
            warehouse_code=data.get("warehouse_code"), warehouse_name=data.get("warehouse_name"),
            is_rack_based=_bool(data.get("is_rack_based"), True), is_3d_enabled=_bool(data.get("is_3d_enabled"), False),
            is_active=_bool(data.get("is_active"), True), description=data.get("description"), address=data.get("address"),
        )
    except WarehouseValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    return jsonify(ok=True, message=f"Warehouse {row.warehouse_code} created successfully.", warehouse=_payload(row, can_edit=True))


@bp.post("/<int:warehouse_id>/update")
@login_required
@edit_required
def update_warehouse_route(warehouse_id: int):
    row = db.get_or_404(Warehouse, warehouse_id)
    data = request.get_json(silent=True) or request.form
    try:
        row = update_warehouse(
            row, actor_id=current_user.id,
            warehouse_code=data.get("warehouse_code"), warehouse_name=data.get("warehouse_name"),
            is_rack_based=_bool(data.get("is_rack_based"), row.is_rack_based), is_3d_enabled=_bool(data.get("is_3d_enabled"), row.is_3d_enabled),
            is_active=_bool(data.get("is_active"), row.is_active), description=data.get("description"), address=data.get("address"),
            edit_reason=data.get("edit_reason"),
        )
    except WarehouseValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    return jsonify(ok=True, message=f"Warehouse {row.warehouse_code} updated successfully.", warehouse=_payload(row, can_edit=True))
