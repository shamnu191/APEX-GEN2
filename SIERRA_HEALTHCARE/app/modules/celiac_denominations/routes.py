from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from .models import ITEM_CATEGORIES
from .rules import box_type
from .services import (DenominationConflict, celiac_items_statement, configurations_by_item,
    combined_denominations_by_item, require_healthcare, save_combined_denominations)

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


def _submitted_rows():
    if request.is_json:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise ValueError("Submit the displayed denomination rows.")
        return payload.get("rows")
    return [{"item_id": item_id,
        "category": request.form.get(f"category_{item_id}"),
        "small_box": request.form.get(f"small_box_{item_id}"),
        "big_box": request.form.get(f"big_box_{item_id}"),
        "expected_version": request.form.get(f"version_{item_id}"),
        "expected_small_version": request.form.get(f"small_version_{item_id}"),
        "expected_big_version": request.form.get(f"big_version_{item_id}")}
        for item_id in request.form.getlist("item_id")]


@bp.route("/", methods=["GET", "POST"])
@login_required
@permission_required("celiac_denominations", "view")
def index():
    status, submitted = 200, {}
    if request.method == "POST":
        if not module_permissions(current_user, "celiac_denominations").edit:
            abort(403)
        try:
            rows = _submitted_rows()
            if isinstance(rows, list):
                submitted = {str(row.get("item_id")): row for row in rows if isinstance(row, dict)}
            result = save_combined_denominations(rows=rows, actor_user=current_user)
            db.session.commit()
            count = result["changed"]
            message = f"{count} item denomination {'change' if count == 1 else 'changes'} saved."
            if request.is_json:
                return jsonify(ok=True, message=message, **result)
            flash(message, "success")
            return redirect(url_for(".index", q=request.args.get("q", ""), page=request.args.get("page", 1)))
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
    ids = [item.id for item in page.items]
    return render_template("celiac_denominations/index.html", page=page,
        configurations=configurations_by_item(ids, include_actor=True), values=combined_denominations_by_item(ids),
        q=q, categories=ITEM_CATEGORIES, submitted=submitted,
        can_edit=module_permissions(current_user, "celiac_denominations").edit), status


@bp.route("/<selected_box>", methods=["GET", "POST"])
@login_required
@permission_required("celiac_denominations", "view")
def box(selected_box):
    # Preserve existing bookmarks while retiring the separate editing surfaces.
    try:
        box_type(selected_box)
    except ValueError:
        abort(404)
    if request.method == "POST":
        if not module_permissions(current_user, "celiac_denominations").edit:
            abort(403)
        message = "Both box sizes are now in one denomination table. Reload Item Celiac Denomination before saving."
        if request.is_json:
            return jsonify(ok=False, error=message, redirect=url_for(".index")), 409
        flash(message, "warning")
    return redirect(url_for(".index", q=request.args.get("q", ""), page=request.args.get("page", 1)))
