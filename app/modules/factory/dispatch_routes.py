"""Factory local Dispatch endpoints; Warehouse stock is received separately."""
from __future__ import annotations

from uuid import uuid4

from flask import Blueprint, abort, flash, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from app.core.pagination import paginate
from app.core.security import module_permissions, permission_required
from app.core.timezone import business_today
from app.extensions import db
from app.modules.items.models import Item
from app.modules.procurement.models import PurchaseOrderDispatch, PurchaseOrderDispatchLine, PurchaseOrderLine
from .dispatch import (CONFIRMED_PERMISSION, FactoryDispatchConflictError, FactoryDispatchValidationError,
    authorized_dispatch_po, create_factory_dispatch, dispatch_form_token, dispatch_line_payloads,
    local_dispatch_receipt_values, require_dispatchable_order)
from .dispatch_models import FactoryDispatchSubmission
from .queries import line_payloads, line_statement
from .routing import factory_lines_statement
from .current_status import current_po_status

bp = Blueprint("factory_dispatch", __name__, url_prefix="/factory", template_folder="templates")
view_required = permission_required(CONFIRMED_PERMISSION, "view")
edit_required = permission_required(CONFIRMED_PERMISSION, "edit")


@bp.get("/confirmed-orders/<int:po_id>/dispatch")
@login_required
@view_required
def dispatch_form(po_id):
    try:
        po = authorized_dispatch_po(current_user, po_id)
    except PermissionError:
        abort(403)
    except LookupError:
        abort(404)
    except ValueError:
        abort(400)
    q = request.args.get("q", "").strip()[:300]
    stmt = line_statement(current_user, po.id)
    if q:
        needle = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(or_(Item.item_name.ilike(needle, escape="\\"), Item.item_code.ilike(needle, escape="\\"),
            Item.nupco_code.ilike(needle, escape="\\"), PurchaseOrderLine.line_number.ilike(needle, escape="\\")))
    page = paginate(stmt.order_by(PurchaseOrderLine.id), request.args.get("page", 1), per_page=10)
    ids = [int(line.id) for line in page.items]
    values = dispatch_line_payloads(po.id, ids)
    lines = line_payloads(current_user, po, page.items)
    for line in lines:
        line.update(values.get(int(line["purchase_order_line_id"]), {}))
    reason = None
    can_dispatch = bool(module_permissions(current_user, CONFIRMED_PERMISSION).edit and request.args.get("history") != "1")
    if can_dispatch:
        try:
            require_dispatchable_order(po, current_user)
        except (PermissionError, ValueError) as exc:
            can_dispatch = False; reason = str(exc)
    token = dispatch_form_token(po, current_user, ids) if can_dispatch and ids else ""
    history = paginate(select(PurchaseOrderDispatch).where(PurchaseOrderDispatch.purchase_order_id == po.id,
        PurchaseOrderDispatch.transport_mode == "LOCAL")
        .order_by(PurchaseOrderDispatch.created_at.desc(), PurchaseOrderDispatch.id.desc()),
        request.args.get("history_page", 1), per_page=10)
    history_ids = [int(row.id) for row in history.items]
    notes = {int(row.dispatch_id): row.remarks or "" for row in db.session.scalars(select(FactoryDispatchSubmission)
        .where(FactoryDispatchSubmission.dispatch_id.in_(history_ids)))} if history_ids else {}
    if request.args.get("format") == "json":
        return jsonify(ok=True, order={"id": str(po.id), "po_ref": po.po_ref,
            "can_dispatch": can_dispatch, "reason": reason, "current_status": current_po_status(po)}, lines=lines, state_token=token,
            request_key=uuid4().hex, page=page.page, pages=page.pages, total=page.total, per_page=10)
    return render_template("factory/dispatch.html", po=po, lines=lines, line_page=page,
        q=q, can_dispatch=can_dispatch, unavailable_reason=reason, state_token=token,
        request_key=uuid4().hex, dispatch_date=business_today().isoformat(), history_page=history,
        history_remarks=notes, current_status=current_po_status(po), pagination_args={"po_id": po.id, "q": q},
        history_args={"po_id": po.id, "q": q, "page": page.page})


@bp.post("/confirmed-orders/<int:po_id>/dispatch")
@login_required
@edit_required
def dispatch_order(po_id):
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        return jsonify(ok=False, message='Enter valid Factory Dispatch details.'), 400
    try:
        result = create_factory_dispatch(po_id=po_id, actor_id=current_user.id, lines=value.get("lines"),
            dispatch_date=value.get("dispatch_date"), remarks=value.get("remarks"),
            request_key=value.get("request_key"), state_token=value.get("state_token"), batches_required=True)
        message = ("This Dispatch was already saved." if result.replayed else
            f"Factory dispatch {result.dispatch.dispatch_ref} saved. Warehouse receipt is still required.")
        flash(message, "success")
        return jsonify(ok=True, replayed=result.replayed, dispatch_id=str(result.dispatch.id),
            dispatch_ref=result.dispatch.dispatch_ref,
            message=message, redirect_url=url_for("factory.confirmed_order_details", po_id=po_id))
    except PermissionError as exc:
        return jsonify(ok=False, message=str(exc)), 403
    except LookupError as exc:
        return jsonify(ok=False, message=str(exc)), 404
    except FactoryDispatchConflictError as exc:
        return jsonify(ok=False, message=str(exc)), 409
    except (FactoryDispatchValidationError, ValueError) as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.get("/confirmed-orders/<int:po_id>/dispatch-history")
@login_required
@view_required
def dispatch_history(po_id):
    try:
        po = authorized_dispatch_po(current_user, po_id)
    except PermissionError:
        abort(403)
    except LookupError:
        abort(404)
    except ValueError:
        abort(400)
    stmt = (select(PurchaseOrderDispatchLine).join(PurchaseOrderDispatch)
        .where(PurchaseOrderDispatchLine.purchase_order_id == po.id,
               PurchaseOrderDispatch.transport_mode == "LOCAL")
        .options(joinedload(PurchaseOrderDispatchLine.dispatch), joinedload(PurchaseOrderDispatchLine.purchase_order_line),
                 joinedload(PurchaseOrderDispatchLine.item))
        .order_by(PurchaseOrderDispatch.created_at.desc(), PurchaseOrderDispatch.id.desc(), PurchaseOrderDispatchLine.id))
    page = paginate(stmt, request.args.get("page", 1), per_page=10)
    ids = [int(row.id) for row in page.items]
    values = local_dispatch_receipt_values(po_ids=(po.id,)).subquery("dispatch_history_receipts")
    receipts = {int(row.dispatch_line_id): row for row in db.session.execute(select(values)
        .where(values.c.dispatch_line_id.in_(ids)))} if ids else {}
    from app.modules.procurement.dispatch_batches import local_batch_payloads
    batches = local_batch_payloads(ids)
    return jsonify(ok=True, page=page.page, pages=page.pages, per_page=10, total=page.total,
        has_next=page.has_next, has_prev=page.has_prev,
        lines=[{"dispatch_line_id": str(row.id), "dispatch_id": str(row.dispatch_id),
            "dispatch_ref": row.dispatch.dispatch_ref, "dispatch_date": row.dispatch.dispatch_date.isoformat(),
            "purchase_order_line_id": str(row.purchase_order_line_id), "line_number": row.purchase_order_line.line_number,
            "item_code": row.item.item_code, "item_name": row.item.item_name, "dispatched_qty": str(row.dispatched_qty),
            "received_qty": str(receipts[row.id].received) if row.id in receipts else "0",
            "remaining_qty": str(receipts[row.id].remaining) if row.id in receipts else "0",
            "is_active": bool(row.dispatch.is_active), "batches": batches.get(int(row.id), []),
            "details_url": url_for('factory_dispatch.dispatch_details', dispatch_id=row.dispatch_id)} for row in page.items])


@bp.get('/dispatches/<int:dispatch_id>')
@login_required
@view_required
def dispatch_details(dispatch_id):
    dispatch = db.session.scalar(select(PurchaseOrderDispatch).where(
        PurchaseOrderDispatch.id == dispatch_id, PurchaseOrderDispatch.transport_mode == 'LOCAL'))
    if dispatch is None or dispatch.purchase_order_id is None:
        abort(404)
    try:
        po = authorized_dispatch_po(current_user, dispatch.purchase_order_id)
    except PermissionError:
        abort(403)
    from app.modules.procurement.dispatch_cancellation import downstream_dispatch_exists
    from app.modules.procurement.dispatch_batches import local_batch_payloads
    from app.modules.procurement.services import dispatch_delete_eligibility
    from app.modules.shipments.models import Shipment
    allowed = factory_lines_statement(current_user, po_ids=(po.id,)).with_only_columns(PurchaseOrderLine.id)
    stmt = (select(PurchaseOrderDispatchLine).where(PurchaseOrderDispatchLine.dispatch_id == dispatch.id,
        PurchaseOrderDispatchLine.purchase_order_line_id.in_(allowed))
        .options(joinedload(PurchaseOrderDispatchLine.item), joinedload(PurchaseOrderDispatchLine.purchase_order_line))
        .order_by(PurchaseOrderDispatchLine.id))
    page = paginate(stmt, request.args.get('page', 1), per_page=10)
    batches = local_batch_payloads([row.id for row in page.items])
    has_transport = db.session.scalar(select(Shipment.id).where(Shipment.dispatch_id == dispatch.id).limit(1)) is not None
    can_delete, reason = dispatch_delete_eligibility(dispatch, None, has_later_progression=has_transport,
        has_downstream=downstream_dispatch_exists(dispatch.id))
    can_delete = can_delete and module_permissions(current_user, CONFIRMED_PERMISSION).edit
    if request.args.get('format') == 'json':
        return jsonify(ok=True, dispatch={'id': str(dispatch.id), 'dispatch_ref': dispatch.dispatch_ref,
            'purchase_order_id': str(po.id), 'po_ref': po.po_ref, 'is_active': dispatch.is_active,
            'can_delete': can_delete, 'reason': reason, 'void_reason': dispatch.void_reason},
            lines=[{'id': str(row.id), 'purchase_order_line_id': str(row.purchase_order_line_id),
                'item_id': str(row.item_id), 'quantity': str(row.dispatched_qty), 'batches': batches.get(int(row.id), [])}
                for row in page.items], page=page.page, pages=page.pages, total=page.total, per_page=10)
    return render_template('factory/dispatch_details.html', po=po, dispatch=dispatch, line_page=page,
        batches=batches, can_delete=can_delete, delete_block_reason=reason)


@bp.post('/dispatches/<int:dispatch_id>/delete')
@login_required
@edit_required
def delete_dispatch_route(dispatch_id):
    from app.modules.procurement.dispatch_cancellation import void_local_dispatch
    from app.modules.procurement.services import ProcurementValidationError, DispatchVoidBlockedError
    values = request.get_json(silent=True)
    if not isinstance(values, dict):
        return jsonify(ok=False, message='Enter the Dispatch cancellation details.'), 400
    try:
        dispatch = void_local_dispatch(dispatch_id=dispatch_id, actor=current_user,
            current_password=values.get('password'), reason=values.get('reason'))
        return jsonify(ok=True, dispatch_ref=dispatch.dispatch_ref,
            message=f'{dispatch.dispatch_ref} cancelled. Original Ready balances are restored where applicable.',
            redirect_url=url_for('factory_dispatch.dispatch_details', dispatch_id=dispatch.id))
    except PermissionError as exc:
        return jsonify(ok=False, message=str(exc)), 403
    except LookupError as exc:
        return jsonify(ok=False, message=str(exc)), 404
    except DispatchVoidBlockedError as exc:
        return jsonify(ok=False, message=str(exc)), 409
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
