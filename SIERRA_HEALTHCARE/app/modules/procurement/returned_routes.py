"""Full existing PO entry interface for the original requester after return."""
from __future__ import annotations

from flask import Blueprint, abort, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_, select

from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from .returned_editor import (ReturnedOrderConflict, ReturnedOrderError,
    authorize_returned_order, returned_editor_state, save_returned_order)

bp = Blueprint("procurement_returned", __name__, url_prefix="/procurement/purchase-orders", template_folder="templates")


def _back(po_id):
    if module_permissions(current_user, "procurement_my_orders").view:
        return url_for("procurement.my_orders", open=po_id)
    return url_for("procurement.purchase_orders", open=po_id)


def _failure(exc):
    db.session.rollback()
    if isinstance(exc, PermissionError):
        return jsonify(ok=False, message=str(exc)), 403
    if isinstance(exc, LookupError):
        return jsonify(ok=False, message="Purchase Order was not found."), 404
    return jsonify(ok=False, message=str(exc)), 409 if isinstance(exc, ReturnedOrderConflict) else 400


@bp.get("/<int:po_id>/returned/edit")
@login_required
def editor(po_id):
    try:
        po = authorize_returned_order(current_user, po_id)
        state = returned_editor_state(po_id=po_id, actor_id=current_user.id)
    except PermissionError:
        abort(403)
    except LookupError:
        abort(404)
    except (ReturnedOrderError, ValueError) as exc:
        return _failure(exc)
    return render_template("procurement/new_order_request.html",
        procurement_permissions={"view": True, "edit": True},
        returned_editor=True, returned_state=state, po=po, return_url=_back(po.id))


@bp.get("/<int:po_id>/returned/state")
@login_required
def state(po_id):
    try:
        result = returned_editor_state(po_id=po_id, actor_id=current_user.id)
    except (PermissionError, LookupError, ReturnedOrderError, ValueError) as exc:
        return _failure(exc)
    response = jsonify(ok=True, order=result)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/<int:po_id>/returned/items")
@login_required
def items(po_id):
    try:
        po = authorize_returned_order(current_user, po_id)
    except (PermissionError, LookupError, ReturnedOrderError, ValueError) as exc:
        return _failure(exc)
    term = str(request.args.get("q", "")).strip()[:160]
    stmt = select(Item).where(Item.is_active.is_(True), Item.supplier_id == po.supplier_id)
    if term:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        stmt = stmt.where(or_(Item.item_name.ilike(pattern), Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))))
    page = paginate(stmt.order_by(Item.item_name, Item.item_code, Item.id),
        request.args.get("page", 1), per_page=10, max_per_page=10)
    response = jsonify(results=[{"id": str(item.id), "item_code": item.item_code,
        "item_name": item.item_name, "nupco_code": item.nupco_code} for item in page.items],
        pagination={"page": page.page, "pages": page.pages, "per_page": page.per_page,
            "total": page.total, "has_prev": page.has_prev, "has_next": page.has_next,
            "page_numbers": page.page_numbers})
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.post("/<int:po_id>/returned/save")
@login_required
def save(po_id):
    try:
        result = save_returned_order(po_id=po_id, actor_id=current_user.id,
            payload=request.get_json(silent=True))
        correction = result.correction
        resubmitted = correction.action == "RESUBMIT"
        state_value = None
        if not resubmitted:
            try:
                state_value = returned_editor_state(po_id=po_id, actor_id=current_user.id)
            except ReturnedOrderConflict:
                # The already-committed draft may have been resubmitted by a
                # concurrent session. A replay must still report its real save.
                db.session.rollback()
        response = jsonify(ok=True, replayed=result.replayed,
            po_id=str(po_id), correction_id=str(correction.id),
            document_version=int(correction.document_version), action=correction.action,
            message=("Corrected Purchase Order and current PDF resubmitted internally to Factory."
                if resubmitted else "Draft corrections saved. The order remains Returned for Edit."
                if state_value else "This draft was saved previously. Open the current PO to review its latest state."),
            state=state_value, view_url=_back(po_id),
            pdf_url=url_for("factory_documents.healthcare_document", po_id=po_id) if resubmitted else None)
        response.headers["Cache-Control"] = "private, no-store"
        return response
    except (PermissionError, LookupError, ReturnedOrderError, ValueError) as exc:
        return _failure(exc)
