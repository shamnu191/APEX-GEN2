from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from .models import BOX_TYPES
from .rules import box_type
from .services import DenominationConflict, authorize, celiac_items_statement, denominations_by_item, require_healthcare, save_denominations

bp = Blueprint("celiac_denominations", __name__, url_prefix="/master-data/item-celiac-denomination", template_folder="templates")


@bp.before_request
def healthcare_only():
    try:
        require_healthcare()
    except PermissionError:
        abort(404)


@bp.after_request
def no_store(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/")
@login_required
@permission_required("celiac_denominations", "view")
def index():
    return render_template("celiac_denominations/index.html", box_types=BOX_TYPES)


@bp.route("/<selected_box>", methods=["GET", "POST"])
@login_required
@permission_required("celiac_denominations", "view")
def box(selected_box):
    try:
        box_type(selected_box)
    except ValueError:
        abort(404)
    status = 200
    if request.method == "POST":
        if not module_permissions(current_user, "celiac_denominations").edit:
            abort(403)
        try:
            if request.is_json:
                payload = request.get_json(silent=True) or {}
                rows = payload.get("rows")
            else:
                ids = request.form.getlist("item_id")
                rows = [{"item_id": item_id, "expected_version": request.form.get(f"version_{item_id}"),
                         "denomination": request.form.get(f"denomination_{item_id}"),
                         "is_required": request.form.get(f"not_required_{item_id}") != "1",
                         "unit_of_measure": "PCS"} for item_id in ids]
            count = save_denominations(selected_box=selected_box, rows=rows, actor_user=current_user)
            db.session.commit()
            message = f"{count} {BOX_TYPES[selected_box]} denomination changes saved."
            if request.is_json:
                return jsonify(ok=True, changed=count, message=message)
            flash(message, "success")
            return redirect(url_for(".box", selected_box=selected_box, q=request.args.get("q", ""), page=request.args.get("page", 1)))
        except PermissionError as exc:
            db.session.rollback()
            abort(403, description=str(exc))
        except (ValueError, TypeError) as exc:
            db.session.rollback()
            status = 409 if isinstance(exc, DenominationConflict) else 400
            if request.is_json:
                return jsonify(ok=False, error=str(exc)), status
            flash(str(exc), "error")
    q = request.args.get("q", "").strip()[:180]
    page = paginate(celiac_items_statement(actor_user=current_user, search=q), request.args.get("page", 1), 50, max_per_page=50)
    values = denominations_by_item([item.id for item in page.items], selected_box)
    return render_template("celiac_denominations/box.html", selected_box=selected_box,
        box_label=BOX_TYPES[selected_box], page=page, values=values, q=q,
        can_edit=module_permissions(current_user, "celiac_denominations").edit), status
