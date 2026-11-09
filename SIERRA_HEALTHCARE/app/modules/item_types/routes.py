from __future__ import annotations

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import or_, select

from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.item_types.services import ItemTypeValidationError, create_item_type, update_item_type

bp = Blueprint("item_types", __name__, url_prefix="/masters/item-types", template_folder="templates")
view_required = permission_required("item_types", "view")
edit_required = permission_required("item_types", "edit")


def _payload(row: ItemType, *, can_edit: bool) -> dict:
    return {"id": row.id, "code": row.code, "name": row.name, "is_active": bool(row.is_active), "status": "Active" if row.is_active else "Inactive", "created_at": format_business_date(row.created_at), "updated_at": format_business_date(row.updated_at), "can_edit": bool(can_edit)}



def _filtered_list_item_types(args):
    from werkzeug.datastructures import MultiDict
    args = MultiDict(args)
    q = args.get("q", "").strip(); status = args.get("status", "").strip().upper()
    stmt = select(ItemType)
    if status == "ACTIVE": stmt = stmt.where(ItemType.is_active.is_(True))
    elif status == "INACTIVE": stmt = stmt.where(ItemType.is_active.is_(False))
    else: status = ""
    if q:
        pattern=f"%{q}%"; stmt=stmt.where(or_(ItemType.code.ilike(pattern), ItemType.name.ilike(pattern)))
    return stmt, q, status


@bp.get("/")
@login_required
@view_required
def list_item_types():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import Facet, enum, render_facets
        return render_facets(lambda a: _filtered_list_item_types(a)[0], {'status': enum('ACTIVE','INACTIVE')})
    stmt, q, status = _filtered_list_item_types(request.args)
    page=paginate(stmt.order_by(ItemType.code.asc(), ItemType.id.asc()), page=request.args.get("page",1,type=int))
    return render_template("item_types/list.html", item_types_page=page, q=q, status_filter=status, item_type_permissions=module_permissions(current_user,"item_types"), supplier_permissions=module_permissions(current_user,"suppliers"))


@bp.get("/<int:item_type_id>/details")
@login_required
@view_required
def item_type_details(item_type_id:int):
    row=db.get_or_404(ItemType,item_type_id)
    return jsonify(ok=True,item_type=_payload(row,can_edit=module_permissions(current_user,"item_types").edit))


@bp.post("/create")
@login_required
@edit_required
def create_item_type_route():
    data=request.get_json(silent=True) or request.form
    try: row=create_item_type(actor_id=current_user.id,code=data.get("code"),name=data.get("name"))
    except ItemTypeValidationError as exc: return jsonify(ok=False,message=str(exc)),400
    return jsonify(ok=True,message=f"Item Type {row.code} created successfully.",item_type=_payload(row,can_edit=True))


@bp.post("/<int:item_type_id>/update")
@login_required
@edit_required
def update_item_type_route(item_type_id:int):
    row=db.get_or_404(ItemType,item_type_id); data=request.get_json(silent=True) or request.form
    try:
        row=update_item_type(row,actor_id=current_user.id,code=data.get("code"),name=data.get("name"),is_active=str(data.get("is_active","true")).lower() in {"1","true","yes","on"},edit_reason=data.get("edit_reason"))
    except ItemTypeValidationError as exc: return jsonify(ok=False,message=str(exc)),400
    return jsonify(ok=True,message=f"Item Type {row.code} updated successfully.",item_type=_payload(row,can_edit=True))
