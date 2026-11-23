from __future__ import annotations
from flask import Blueprint, abort, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from .models import FacilityType
from .services import FacilityTypeValidationError, save_type

bp = Blueprint("facility_types", __name__, url_prefix="/masters/facility-types", template_folder="templates")


@bp.before_request
def healthcare_only():
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != "healthcare":
        abort(404)


def capabilities():
    return {key: module_permissions(current_user, "facility_types_" + key).edit for key in ("create", "edit", "status")}


def serialize(row):
    return {"id": str(row.id), "name": row.name, "description": row.description,
            "is_active": row.is_active, "version": row.updated_at.isoformat(),
            "created_at": format_business_datetime(row.created_at), "updated_at": format_business_datetime(row.updated_at)}


@bp.get("/")
@login_required
@permission_required("facility_types", "view")
def list_types():
    q = request.args.get("q", "").strip()[:120]
    status = request.args.get("status", "").upper()
    stmt = select(FacilityType)
    if q:
        stmt = stmt.where(or_(FacilityType.name.ilike(f"%{q}%"), FacilityType.description.ilike(f"%{q}%")))
    if status in {"ACTIVE", "INACTIVE"}:
        stmt = stmt.where(FacilityType.is_active.is_(status == "ACTIVE"))
    page = paginate(stmt.order_by(func.lower(FacilityType.name), FacilityType.id),
                    page=request.args.get("page", 1, type=int), per_page=10)
    return render_template("facility_types/list.html", page=page, q=q, status=status, permissions=capabilities())


@bp.get("/<int:type_id>")
@login_required
@permission_required("facility_types", "view")
def details(type_id):
    row = db.session.get(FacilityType, type_id)
    if row is None:
        return jsonify(ok=False, message="Facility Type not found."), 404
    return jsonify(ok=True, facility_type=serialize(row), permissions=capabilities())


@bp.post("/create")
@login_required
@permission_required("facility_types_create", "edit")
def create_type():
    try:
        row = save_type(actor_id=current_user.id, payload=request.get_json(silent=True), can_status=capabilities()["status"])
        return jsonify(ok=True, facility_type=serialize(row)), 201
    except FacilityTypeValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/<int:type_id>/update")
@login_required
@permission_required("facility_types", "view")
def update_type(type_id):
    caps = capabilities()
    if not (caps["edit"] or caps["status"]):
        abort(403)
    try:
        row = save_type(actor_id=current_user.id, payload=request.get_json(silent=True), row_id=type_id,
                        can_edit=caps["edit"], can_status=caps["status"])
        return jsonify(ok=True, facility_type=serialize(row))
    except FacilityTypeValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
