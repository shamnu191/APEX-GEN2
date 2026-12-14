"""Factory local Dispatch endpoints; Warehouse stock is received separately."""
from __future__ import annotations

from uuid import uuid4

from flask import Blueprint, abort, flash, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from SIERRA_LIFE.app.core.pagination import paginate
from SIERRA_LIFE.app.core.security import module_permissions, permission_required
from SIERRA_LIFE.app.core.timezone import business_today
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrderDispatch, PurchaseOrderDispatchLine, PurchaseOrderLine
from .dispatch import (CONFIRMED_PERMISSION, FactoryDispatchConflictError, FactoryDispatchValidationError,
    authorized_dispatch_po, create_factory_dispatch, dispatch_form_token, dispatch_line_payloads,
    local_dispatch_receipt_values, require_dispatchable_order)
from .dispatch_models import FactoryDispatchSubmission
from .queries import line_payloads, line_statement
from .routing import factory_lines_statement
from .current_status import current_po_status
from .references import factory_order_references

bp = Blueprint("factory_dispatch", __name__, url_prefix="/factory", template_folder="templates")
view_required = permission_required(CONFIRMED_PERMISSION, "view")
edit_required = permission_required(CONFIRMED_PERMISSION, "edit")


@bp.get("/confirmed-orders/<int:po_id>/dispatch")
@login_required
@view_required
def dispatch_form(po_id):
    if request.args.get("history") != "1":
        from flask import redirect, url_for
        return redirect(url_for("factory_dispatch.ready_dispatch_form", po_id=po_id))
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
        return jsonify(ok=True, order={"id": str(po.id), "po_ref": po.po_ref, **factory_order_references(po),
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
    from SIERRA_LIFE.app.modules.procurement.dispatch_batches import local_batch_payloads
    batches = local_batch_payloads(ids)
    return jsonify(ok=True, order=factory_order_references(po), page=page.page, pages=page.pages, per_page=10, total=page.total,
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
    from SIERRA_LIFE.app.modules.procurement.dispatch_cancellation import downstream_dispatch_exists
    from SIERRA_LIFE.app.modules.procurement.dispatch_batches import local_batch_payloads
    from SIERRA_LIFE.app.modules.procurement.services import dispatch_delete_eligibility
    from SIERRA_LIFE.app.modules.shipments.models import Shipment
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
            'purchase_order_id': str(po.id), 'po_ref': po.po_ref, **factory_order_references(po), 'is_active': dispatch.is_active,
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
    from SIERRA_LIFE.app.modules.procurement.dispatch_cancellation import void_local_dispatch
    from SIERRA_LIFE.app.modules.procurement.services import ProcurementValidationError, DispatchVoidBlockedError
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


@bp.get('/confirmed-orders/<int:po_id>/ready')
@login_required
@edit_required
def ready_stage_form(po_id):
    from ..flow.shipping import managed
    if managed(po_id):
        from flask import redirect
        return redirect(url_for('flow.shipping', po_id=po_id))
    from SIERRA_LIFE.app.modules.procurement import ready_service as ready
    from SIERRA_LIFE.app.modules.procurement.ready_routes import _page, _read_error
    try:
        po = authorized_dispatch_po(current_user, po_id, edit=True)
        require_dispatchable_order(po, current_user)
        q = request.args.get('q', '').strip()[:160]
        data = ready.staging_payload(current_user, po.id, request.args.get('page', 1), q)
        if request.args.get('format') == 'json':
            return jsonify(ok=True, **data)
        return render_template('procurement/ready_stage.html', data=data, po=data['po'],
            lines=data['lines'], page=_page(data), q=q, request_key=uuid4().hex,
            ready_mode='stage', factory_ready=True,
            stage_endpoint='factory_dispatch.ready_stage_form',
            stage_back_url=url_for('factory.confirmed_order_details', po_id=po.id),
            stage_review_url=url_for('factory_dispatch.ready_stage_review', po_id=po.id),
            stage_confirm_url=url_for('factory_dispatch.ready_stage_confirm', po_id=po.id))
    except (PermissionError, LookupError, ValueError) as exc:
        return _read_error(exc)


@bp.post('/confirmed-orders/<int:po_id>/ready/review')
@login_required
@edit_required
def ready_stage_review(po_id):
    from SIERRA_LIFE.app.modules.procurement import ready_service as ready
    from SIERRA_LIFE.app.modules.procurement.ready_routes import _error
    try:
        authorized_dispatch_po(current_user, po_id, edit=True)
        payload = request.get_json(silent=True) or {}
        result = ready.review_stage(current_user, po_id, payload.get('rows'),
            payload.get('request_key'), payload.get('remarks'), ready_date=payload.get('ready_date'))
        return jsonify(ok=True, **result)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.post('/confirmed-orders/<int:po_id>/ready/confirm')
@login_required
@edit_required
def ready_stage_confirm(po_id):
    from SIERRA_LIFE.app.modules.procurement import ready_service as ready
    from SIERRA_LIFE.app.modules.procurement.ready_routes import _error
    try:
        authorized_dispatch_po(current_user, po_id, edit=True)
        token = (request.get_json(silent=True) or {}).get('state_token')
        reviewed = ready._load('stage', current_user, token)
        if int(reviewed['intent']['po_id']) != po_id:
            raise PermissionError('The staging review belongs to a different PO.')
        result = ready.confirm_stage(current_user, token)
        return jsonify(ok=True, **result, redirect_url=url_for('factory_dispatch.ready_dispatch_form', po_id=po_id))
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.get('/confirmed-orders/<int:po_id>/ready-dispatch')
@login_required
@view_required
def ready_dispatch_form(po_id):
    from ..flow.shipping import managed
    if managed(po_id):
        from flask import redirect
        return redirect(url_for('flow.shipping', po_id=po_id))
    from SIERRA_LIFE.app.modules.procurement import ready_service as ready
    from SIERRA_LIFE.app.modules.procurement.ready_queries import ready_details_statement
    from SIERRA_LIFE.app.modules.procurement.ready_routes import _page, _read_error
    try:
        po = authorized_dispatch_po(current_user, po_id)
        q = request.args.get('q', '').strip()[:160]
        source = ready_details_statement(po_line_ids=select(PurchaseOrderLine.id).where(
            PurchaseOrderLine.purchase_order_id == po.id)).subquery('factory_ready_entries')
        stmt = select(source).where(source.c.active_ready_qty > 0)
        if q:
            stmt = stmt.where(or_(source.c.ready_ref.ilike('%' + q + '%'), source.c.item_name.ilike('%' + q + '%')))
        data = ready._page(stmt.order_by(source.c.ready_line_id), request.args.get('page', 1))
        data['lines'] = [ready._serial_line(row) for row in data['rows']]
        data.update(workflow='LOCAL', supplier_id=str(po.supplier_id), supplier_name=po.supplier.name,
            po={'id': str(po.id), 'po_ref': po.po_ref, **factory_order_references(po)})
        if request.args.get('format') == 'json':
            return jsonify(ok=True, **data)
        return render_template('procurement/ready_dispatch.html', factory_ready=True, po=data['po'], ready_mode='dispatch', data=data, lines=data['lines'], page=_page(data),
            q=q, request_key=uuid4().hex, supplier_id=str(po.supplier_id), po_line_ids='', ready_line_ids='',
            dispatch_date=business_today().isoformat(), dispatch_endpoint='factory_dispatch.ready_dispatch_form',
            dispatch_query_args={'po_id': po.id, 'q': q},
            dispatch_back_url=url_for('factory.confirmed_order_details', po_id=po.id),
            dispatch_review_url=url_for('factory_dispatch.ready_dispatch_review', po_id=po.id),
            dispatch_confirm_url=url_for('factory_dispatch.ready_dispatch_confirm', po_id=po.id))
    except (PermissionError, LookupError, ValueError) as exc:
        return _read_error(exc)


@bp.post('/confirmed-orders/<int:po_id>/ready-dispatch/review')
@login_required
@edit_required
def ready_dispatch_review(po_id):
    from SIERRA_LIFE.app.modules.procurement import ready_service as ready
    from SIERRA_LIFE.app.modules.procurement.ready_routes import _error
    try:
        po = authorized_dispatch_po(current_user, po_id, edit=True)
        data = request.get_json(silent=True) or {}
        result = ready.review_dispatch(current_user, data.get('rows'), data.get('request_key'),
            data.get('dispatch_date'), remarks=data.get('remarks'), supplier_id=str(po.supplier_id))
        reviewed = ready._load('dispatch', current_user, result['state_token'])
        amounts = ready._rows(reviewed['intent']['rows'], 'ready_line_id')
        values = ready._selected_values(current_user, amounts, action='dispatch')
        if {int(row['po_id']) for row in values} != {po.id}:
            raise PermissionError('Select Ready entries from this Factory PO only.')
        return jsonify(ok=True, **result)
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)


@bp.post('/confirmed-orders/<int:po_id>/ready-dispatch/confirm')
@login_required
@edit_required
def ready_dispatch_confirm(po_id):
    from SIERRA_LIFE.app.modules.procurement import ready_service as ready
    from SIERRA_LIFE.app.modules.procurement.ready_routes import _error
    try:
        authorized_dispatch_po(current_user, po_id, edit=True)
        token = (request.get_json(silent=True) or {}).get('state_token')
        reviewed = ready._load('dispatch', current_user, token)
        amounts = ready._rows(reviewed['intent']['rows'], 'ready_line_id')
        from SIERRA_LIFE.app.modules.procurement.ready_models import ReadyToShip, ReadyToShipLine
        owners = set(db.session.scalars(select(ReadyToShip.purchase_order_id).join(ReadyToShipLine)
            .where(ReadyToShipLine.id.in_(tuple(amounts)))))
        if owners != {po_id}:
            raise PermissionError('The Dispatch review belongs to another PO.')
        result = ready.confirm_dispatch(current_user, token)
        return jsonify(ok=True, **result, redirect_url=url_for('factory_dispatch.dispatch_form', po_id=po_id, history=1))
    except (PermissionError, LookupError, ValueError) as exc:
        return _error(exc)
