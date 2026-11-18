"""Small, audited Life Factory administration for explicit department routing."""
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_, select

from SIERRA_LIFE.app.core.models import User
from SIERRA_LIFE.app.core.pagination import paginate
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import ConfirmationConflictError, ConfirmationValidationError
from .department_models import FactoryDepartmentAccess, FactoryItemDepartment
from .departments import DEPARTMENTS, access_snapshot, configure_access, configure_item, require_department_administrator, route_order_lines
from .routing import authorized_factory_po

bp = Blueprint("factory_departments", __name__, url_prefix="/factory/departments", template_folder="templates")


@bp.before_request
@login_required
def administrator_only():
    try:
        require_department_administrator(current_user)
    except PermissionError:
        abort(403, description="A Factory Administrator must configure department routing.")


def _context():
    q = request.args.get("q", "").strip()[:100]
    user_q = request.args.get("user_q", "").strip()[:100]
    item_stmt = select(Item).where(Item.is_active.is_(True))
    user_stmt = select(User).where(User.is_active.is_(True), User.access_status == "ACTIVE", User.is_factory_account.is_(True))
    if q:
        needle = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        item_stmt = item_stmt.where(or_(Item.item_code.ilike(f"%{needle}%", escape="\\"), Item.item_name.ilike(f"%{needle}%", escape="\\"), Item.nupco_code.ilike(f"%{needle}%", escape="\\")))
    if user_q:
        needle = user_q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        user_stmt = user_stmt.where(User.username.ilike(f"%{needle}%", escape="\\"))
    item_page = paginate(item_stmt.order_by(Item.item_code, Item.id), request.args.get("page", 1), per_page=30)
    users = list(db.session.scalars(user_stmt.order_by(User.username, User.id).limit(31)))
    mappings = {r.item_id: r for r in db.session.scalars(select(FactoryItemDepartment).where(FactoryItemDepartment.item_id.in_([item.id for item in item_page.items])))} if item_page.items else {}
    access = {user.id: [] for user in users[:30]}
    if access:
        for row in db.session.scalars(select(FactoryDepartmentAccess).where(FactoryDepartmentAccess.user_id.in_(access))):
            access[row.user_id].append(row)
    return dict(q=q, user_q=user_q, item_page=item_page, mappings=mappings, departments=DEPARTMENTS,
        users=users[:30], more_users=len(users)>30,
        access={uid: {r.department_code for r in rows if r.is_active} for uid, rows in access.items()},
        access_versions={uid: access_snapshot(rows) for uid, rows in access.items()})


@bp.route("", methods=["GET", "POST"])
def setup():
    if request.method == "GET":
        return render_template("factory/departments.html", **_context())
    data = request.get_json(silent=True) if request.is_json else request.form
    if not data or not hasattr(data, "get"):
        return jsonify(ok=False, message="Submit a valid department configuration."), 400
    try:
        action = data.get("action")
        if action == "item":
            configure_item(current_user, int(data.get("item_id", 0)), data.get("department_code"), data.get("expected_version"), data.get("reason"))
            message = "Product department saved. Apply configured departments on an existing order to route its unassigned lines."
        elif action == "access":
            codes = data.get("department_codes", []) if request.is_json else request.form.getlist("department_codes")
            configure_access(current_user, int(data.get("user_id", 0)), codes, data.get("expected_version"), data.get("reason"))
            message = "Factory department access saved."
        else:
            raise ConfirmationValidationError("Select a valid department configuration action.")
        db.session.commit()
        if request.is_json:
            return jsonify(ok=True, message=message)
        flash(message, "success")
        return redirect(url_for("factory_departments.setup", q=request.args.get("q", ""), user_q=request.args.get("user_q", ""), page=request.args.get("page", 1)))
    except (ConfirmationConflictError, ConfirmationValidationError, ValueError, TypeError, LookupError, PermissionError) as exc:
        db.session.rollback()
        status = 409 if isinstance(exc, ConfirmationConflictError) else 403 if isinstance(exc, PermissionError) else 404 if isinstance(exc, LookupError) else 400
        if request.is_json:
            return jsonify(ok=False, message=str(exc)), status
        flash(str(exc), "error")
        return render_template("factory/departments.html", **_context()), status
    except Exception:
        db.session.rollback()
        raise


@bp.post("/orders/<int:po_id>/route")
def route_order(po_id):
    try:
        po = authorized_factory_po(current_user, po_id, edit=True, lock=True)
        rows = route_order_lines(po.id, current_user.id)
        db.session.commit()
        message = f"Departments assigned to {len(rows)} unassigned line(s). Existing line assignments and decisions were preserved."
        if request.is_json:
            return jsonify(ok=True, purchase_order_id=str(po_id), routed_lines=rows, message=message)
        flash(message, "success")
        return redirect(url_for("factory.order_details", po_id=po_id))
    except (ConfirmationValidationError, LookupError, PermissionError) as exc:
        db.session.rollback()
        status = 403 if isinstance(exc, PermissionError) else 404 if isinstance(exc, LookupError) else 400
        if request.is_json:
            return jsonify(ok=False, message=str(exc)), status
        flash(str(exc), "error")
        return redirect(url_for("factory.order_details", po_id=po_id))
    except Exception:
        db.session.rollback()
        raise
