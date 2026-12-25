from __future__ import annotations

from flask import Blueprint, abort, flash, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine, SupplierResponse, SupplierResponseLine
from SIERRA_HEALTHCARE.app.modules.procurement.amendment_service import (AmendmentConflictError, AmendmentValidationError,
    amendment_form_state, can_amend, confirm_amendment, review_amendment, save_amendment, _eligible)

bp = Blueprint("procurement_amendments", __name__, url_prefix="/procurement/purchase-orders", template_folder="templates")


def _authorized_po(po_id):
    if not can_amend(current_user):
        abort(403)
    return db.get_or_404(PurchaseOrder, po_id)


def _back_url(po_id):
    for key, endpoint in (("procurement_purchase_orders", "procurement.purchase_orders"),
                          ("procurement_open_orders", "procurement.open_orders"),
                          ("procurement_pending_orders", "procurement.pending_orders")):
        if module_permissions(current_user, key).view:
            return url_for(endpoint, open=po_id)
    return "/"


@bp.get("/<int:po_id>/amend")
@login_required
def amend_po(po_id):
    po = _authorized_po(po_id)
    try:
        _eligible(po)
    except AmendmentValidationError as exc:
        return render_template("procurement/amend_po.html",po=po,blocked=str(exc),lines_page=None,back_url=_back_url(po.id)),409
    stmt = select(PurchaseOrderLine, SupplierResponseLine.approved_qty, SupplierResponseLine.response_recorded,
        SupplierResponseLine.eta).outerjoin(SupplierResponse, SupplierResponse.purchase_order_id == PurchaseOrderLine.purchase_order_id).outerjoin(
        SupplierResponseLine,(SupplierResponseLine.purchase_order_line_id == PurchaseOrderLine.id)&
        (SupplierResponseLine.supplier_response_id == SupplierResponse.id)).where(
            PurchaseOrderLine.purchase_order_id == po.id).options(joinedload(PurchaseOrderLine.item)).order_by(PurchaseOrderLine.id)
    # Page helper is entity-oriented; select line IDs first and fetch the bounded
    # response values in one additional query.
    line_page = paginate(select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po.id)
        .options(joinedload(PurchaseOrderLine.item)).order_by(PurchaseOrderLine.id),page=request.args.get("page",1,type=int))
    rows = list(db.session.execute(stmt.where(PurchaseOrderLine.id.in_([line.id for line in line_page.items])))) if line_page.items else []
    return render_template("procurement/amend_po.html",po=po,blocked=None,lines_page=line_page,
        existing_rows=rows, back_url=_back_url(po.id),
        state_token=amendment_form_state(po_id=po.id,actor_id=current_user.id))


@bp.get("/<int:po_id>/amend/items")
@login_required
def lookup_items(po_id):
    po = _authorized_po(po_id)
    try:
        _eligible(po)
    except AmendmentValidationError as exc:
        return jsonify(ok=False,message=str(exc)),409
    from .amendment_eligibility import blocked_item_ids
    q = str(request.args.get("q", "")).strip()[:160]
    stmt = select(Item).where(Item.is_active.is_(True),Item.supplier_id == po.supplier_id,
        Item.id.not_in(blocked_item_ids(po.id)))
    if q:
        escaped = q.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")
        pattern = f"%{escaped}%"
        stmt = stmt.where(or_(Item.item_code.ilike(pattern),Item.item_name.ilike(pattern),(Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))))
    page = paginate(stmt.order_by(Item.item_name,Item.id),page=request.args.get("page",1,type=int))
    previous = set(db.session.scalars(select(PurchaseOrderLine.item_id).where(
        PurchaseOrderLine.purchase_order_id==po.id, PurchaseOrderLine.item_id.in_([item.id for item in page.items]))))
    return jsonify(ok=True,items=[{"id":str(item.id),"item_code":item.item_code,"item_name":item.item_name,
        "nupco_code":item.nupco_code,"previously_cancelled":item.id in previous} for item in page.items],page=page.page,pages=page.pages,total=page.total)


@bp.post("/<int:po_id>/amend/review")
@login_required
def review(po_id):
    _authorized_po(po_id)
    data = request.get_json(silent=True) or {}
    try:
        result = review_amendment(po_id=po_id,actor_id=current_user.id,lines=data.get("lines"),reason=data.get("reason"))
    except (AmendmentValidationError, ValueError) as exc:
        return jsonify(ok=False,message=str(exc)),400
    return jsonify(ok=True,review=result)


@bp.post("/<int:po_id>/amend/confirm")
@login_required
def confirm(po_id):
    _authorized_po(po_id)
    data = request.get_json(silent=True) or {}
    try:
        result = confirm_amendment(po_id=po_id,actor_id=current_user.id,lines=data.get("lines"),reason=data.get("reason"),
            request_key=data.get("request_key"),review_token=data.get("review_token"))
    except AmendmentConflictError as exc:
        return jsonify(ok=False,message=str(exc)),409
    except (AmendmentValidationError, ValueError) as exc:
        return jsonify(ok=False,message=str(exc)),400
    return _saved_response(po_id, result)


@bp.post("/<int:po_id>/amend/save")
@login_required
def save(po_id):
    _authorized_po(po_id)
    data = request.get_json(silent=True) or {}
    try:
        result = save_amendment(po_id=po_id,actor_id=current_user.id,lines=data.get("lines"),
            request_key=data.get("request_key"),state_token=data.get("state_token"),reason=data.get("reason"))
    except AmendmentConflictError as exc:
        return jsonify(ok=False,message=str(exc)),409
    except (AmendmentValidationError, ValueError) as exc:
        return jsonify(ok=False,message=str(exc)),400
    return _saved_response(po_id, result)


def _saved_response(po_id, result):
    amendment = result.amendment
    message = "Amendment saved. The additional items are on the same Purchase Order."
    flash(message, "success")
    return jsonify(ok=True,replayed=result.replayed,po_id=str(po_id),amendment_ref=amendment.amendment_ref,
        document_version=amendment.document_version,amendment_status=amendment.status,
        message=message,view_url=_back_url(po_id))
