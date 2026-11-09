from __future__ import annotations
from flask import Blueprint, abort, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import func, select
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from .models import POType
from .presentation import POTypeValidationError, row_style
from .services import save_type

bp = Blueprint("po_types", __name__, url_prefix="/masters/po-types", template_folder="templates")


def capabilities():
    return {key: module_permissions(current_user, "po_types_" + key).edit for key in ("create", "edit", "status")}


def serialize(row):
    return {"id": row.id, "name": row.name, "background_color": row.background_color,
            "is_active": row.is_active, "version": row.updated_at.isoformat(),
            "created_at": format_business_datetime(row.created_at), "updated_at": format_business_datetime(row.updated_at)}


def _payload():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise POTypeValidationError("Submit a valid PO Type object.")
    return value



def _filtered_list_types(args):
    from werkzeug.datastructures import MultiDict
    args = MultiDict(args)
    q = args.get("q", "").strip()
    status = args.get("status", "").upper()
    sort = args.get("sort", "name")
    direction = args.get("dir", "asc")
    columns = {"name": func.lower(POType.name), "status": POType.is_active, "created_at": POType.created_at, "updated_at": POType.updated_at}
    column = columns.get(sort, columns["name"])
    stmt = select(POType)
    if q:
        stmt = stmt.where(POType.name.ilike(f"%{q}%"))
    if status in {"ACTIVE", "INACTIVE"}:
        stmt = stmt.where(POType.is_active.is_(status == "ACTIVE"))
    return stmt, q, status, sort, direction, column


@bp.get("/")
@login_required
@permission_required("po_types", "view")
def list_types():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import Facet, enum, render_facets
        return render_facets(lambda a: _filtered_list_types(a)[0], {'status': enum('ACTIVE','INACTIVE')})
    stmt, q, status, sort, direction, column = _filtered_list_types(request.args)
    page = paginate(stmt.order_by(column.desc() if direction == "desc" else column.asc(), POType.id.asc()),
                    page=request.args.get("page", 1, type=int), per_page=10)
    return render_template("po_types/list.html", page=page, q=q, status=status, sort=sort, direction=direction,
                           permissions=capabilities(), po_type_style=row_style)


@bp.get("/<int:type_id>")
@login_required
@permission_required("po_types", "view")
def details(type_id):
    return jsonify(ok=True, po_type=serialize(db.get_or_404(POType, type_id)), permissions=capabilities())


@bp.post("/create")
@login_required
@permission_required("po_types_create", "edit")
def create_type():
    try:
        row = save_type(actor_id=current_user.id, payload=_payload(), can_status=capabilities()["status"])
        return jsonify(ok=True, po_type=serialize(row)), 201
    except POTypeValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/<int:type_id>/update")
@login_required
@permission_required("po_types", "view")
def update_type(type_id):
    caps = capabilities()
    if not (caps["edit"] or caps["status"]):
        abort(403)
    try:
        row = save_type(actor_id=current_user.id, payload=_payload(), row_id=type_id,
                        can_edit=caps["edit"], can_status=caps["status"])
        return jsonify(ok=True, po_type=serialize(row))
    except POTypeValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
