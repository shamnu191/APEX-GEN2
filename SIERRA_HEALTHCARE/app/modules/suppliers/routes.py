from __future__ import annotations

from flask import Blueprint, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_, select

from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.suppliers.services import SupplierValidationError, create_supplier, update_supplier

bp = Blueprint("suppliers", __name__, url_prefix="/masters/suppliers", template_folder="templates")
view_required = permission_required("suppliers", "view")
edit_required = permission_required("suppliers", "edit")


def _payload(row: Supplier, *, can_edit: bool) -> dict:
    return {
        "factory_access_url": url_for("factory_access.details", supplier_id=row.id) if current_user.is_admin else None,
        "id": row.id,
        "supplier_ref": row.supplier_ref,
        "company_name": row.name,
        "email": row.email,
        "rep_name": row.rep_name or "",
        "contact_number": row.contact_number or "",
        "address": row.address or "",
        "is_active": bool(row.is_active),
        "status": "Active" if row.is_active else "Inactive",
        "created_at": format_business_date(row.created_at),
        "updated_at": format_business_date(row.updated_at),
        "can_edit": bool(can_edit),
    }



def _filtered_list_suppliers(args):
    from werkzeug.datastructures import MultiDict
    args = MultiDict(args)
    q = args.get("q", "").strip()
    status = args.get("status", "").strip().upper()
    stmt = select(Supplier)
    if status == "ACTIVE": stmt = stmt.where(Supplier.is_active.is_(True))
    elif status == "INACTIVE": stmt = stmt.where(Supplier.is_active.is_(False))
    else: status = ""
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Supplier.supplier_ref.ilike(pattern), Supplier.name.ilike(pattern), Supplier.email.ilike(pattern), Supplier.rep_name.ilike(pattern), Supplier.contact_number.ilike(pattern)))
    stmt = stmt.order_by(Supplier.name.asc(), Supplier.id.asc())
    return stmt, q, status


@bp.get("/")
@login_required
@view_required
def list_suppliers():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import Facet, enum, render_facets
        return render_facets(lambda a: _filtered_list_suppliers(a)[0], {'status': enum('ACTIVE','INACTIVE')})
    stmt, q, status = _filtered_list_suppliers(request.args)
    page = paginate(stmt, page=request.args.get("page", 1, type=int))
    return render_template("suppliers/list.html", suppliers_page=page, q=q, status_filter=status, supplier_permissions=module_permissions(current_user, "suppliers"), item_type_permissions=module_permissions(current_user, "item_types"))


@bp.get("/<int:supplier_id>/details")
@login_required
@view_required
def supplier_details(supplier_id: int):
    row = db.get_or_404(Supplier, supplier_id)
    return jsonify(ok=True, supplier=_payload(row, can_edit=module_permissions(current_user, "suppliers").edit))


@bp.post("/create")
@login_required
@edit_required
def create_supplier_route():
    data = request.get_json(silent=True) or request.form
    try:
        row = create_supplier(actor_id=current_user.id, company_name=data.get("company_name"), email=data.get("email"), rep_name=data.get("rep_name"), contact_number=data.get("contact_number"), address=data.get("address"))
    except SupplierValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    return jsonify(ok=True, message=f"Supplier {row.supplier_ref} created successfully.", supplier=_payload(row, can_edit=True))


@bp.post("/<int:supplier_id>/update")
@login_required
@edit_required
def update_supplier_route(supplier_id: int):
    row = db.get_or_404(Supplier, supplier_id)
    data = request.get_json(silent=True) or request.form
    try:
        row = update_supplier(row, actor_id=current_user.id, company_name=data.get("company_name"), email=data.get("email"), rep_name=data.get("rep_name"), contact_number=data.get("contact_number"), address=data.get("address"), is_active=str(data.get("is_active", "true")).lower() in {"1","true","yes","on"}, edit_reason=data.get("edit_reason"))
    except SupplierValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    return jsonify(ok=True, message=f"Supplier {row.supplier_ref} updated successfully.", supplier=_payload(row, can_edit=True))
