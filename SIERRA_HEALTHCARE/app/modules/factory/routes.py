from __future__ import annotations

from functools import wraps
from uuid import uuid4
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.excel import xlsx_response_bytes
from SIERRA_HEALTHCARE.app.modules.procurement.comments import comments_by_identity
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_models import SupplierConfirmationEvent, SupplierConfirmationEventLine
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_queries import confirmation_lines_statement
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import ConfirmationConflictError, ConfirmationValidationError, STATUS_LABELS, line_confirmation
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_service import submit_factory_response
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine, SupplierResponse, SupplierResponseLine
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from .lifecycle import REVIEW_LABELS, apply_factory_decision, factory_workflow_token, review_payload
from .lifecycle_models import FactoryOrderAction, FactoryOrderRequest
from .queries import line_payloads, line_statement, order_summaries, orders_statement
from .routing import CONFIRMED_PERMISSION, FACTORY_PERMISSION, authorized_factory_po, factory_lines_statement
from .services import save_factory_draft
from .current_status import current_po_status, current_status_statement
from .proposal_models import FactoryQuantityProposal, FactoryQuantityProposalLine
from .proposals import PROPOSAL_LABELS

bp = Blueprint("factory", __name__, url_prefix="/factory", template_folder="templates")
view_required = permission_required(FACTORY_PERMISSION, "view")
edit_required = permission_required(FACTORY_PERMISSION, "edit")
confirmed_view_required = permission_required(CONFIRMED_PERMISSION, "view")
confirmed_edit_required = permission_required(CONFIRMED_PERMISSION, "edit")


def any_factory_view(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        if not any(module_permissions(current_user, key).view for key in (FACTORY_PERMISSION, CONFIRMED_PERMISSION)):
            abort(403)
        return function(*args, **kwargs)
    return wrapped


def _view_key():
    return FACTORY_PERMISSION if module_permissions(current_user, FACTORY_PERMISSION).view else CONFIRMED_PERMISSION


def _filters():
    return {"search": request.args.get("q", "").strip()[:300],
            "status": request.args.get("status", "").strip(),
            "sort": request.args.get("sort", "newest").strip()}


def _list(queue):
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import factory_facets
        return factory_facets(current_user, queue)
    filters = _filters()
    try:
        page = paginate(orders_statement(current_user, queue=queue, **filters), request.args.get("page", 1), per_page=10)
        summaries = order_summaries(current_user, [row.id for row in page.items])
    except PermissionError:
        abort(403)
    return render_template("factory/order_requests.html", po_page=page, summaries=summaries, queue=queue,
        q=filters["search"], status_filter=filters["status"], sort=filters["sort"], status_labels=STATUS_LABELS,
        review_labels=REVIEW_LABELS, can_requests=module_permissions(current_user, FACTORY_PERMISSION).view,
        can_confirmed=module_permissions(current_user, CONFIRMED_PERMISSION).view)


@bp.get("/order-requests")
@login_required
@view_required
def order_requests():
    return _list("requests")


@bp.get("/confirmed-orders")
@login_required
@confirmed_view_required
def confirmed_orders():
    return _list("confirmed")


def _detail(po_id, *, confirmed=False):
    permission = CONFIRMED_PERMISSION if confirmed else _view_key()
    try:
        po = authorized_factory_po(current_user, po_id, permission_key=permission, lock=True)
        # Existing placed orders gain their immutable internal attachment only
        # after scope authorization. This does not publish unissued corrections.
        from .documents import FactoryDocumentConflict, issued_factory_document
        pdf_issue = None
        try:
            document = issued_factory_document(po, current_user.id)
            db.session.commit()
        except FactoryDocumentConflict as exc:
            db.session.rollback()
            document = None
            pdf_issue = str(exc)
        summary = order_summaries(current_user, (po.id,)).get(po.id, {})
        current_status = current_po_status(po)
        summary.update(current_status=current_status["status"], current_status_label=current_status["status_label"])
        if confirmed and not summary.get("confirmed_queue"):
            if module_permissions(current_user, FACTORY_PERMISSION).view:
                if request.args.get("format") == "json":
                    confirmed = False
                else:
                    return redirect(url_for("factory.order_details", po_id=po.id))
            else:
                abort(403)
        if not confirmed and summary.get("confirmed_queue") and module_permissions(current_user, CONFIRMED_PERMISSION).view:
            if request.args.get("format") == "json":
                confirmed = True
            else:
                return redirect(url_for("factory.confirmed_order_details", po_id=po.id, **({"mode": "revision"} if request.args.get("mode") == "revision" else {})))
        if not confirmed and not summary.get("confirmed_queue") and not module_permissions(current_user, FACTORY_PERMISSION).view:
            abort(403)
        q = request.args.get("q", "").strip()[:300]
        waiting = request.args.get("waiting") == "1"
        page = paginate(line_statement(current_user, po_id, search=q, waiting_only=waiting), request.args.get("page", 1), per_page=10)
        lines = line_payloads(current_user, po, page.items)
        review = review_payload(po)
    except LookupError:
        abort(404)
    except PermissionError:
        abort(403)
    detail_endpoint = "factory.confirmed_order_details" if confirmed else "factory.order_details"
    permission = CONFIRMED_PERMISSION if confirmed else FACTORY_PERMISSION
    allowed_edit = module_permissions(current_user, permission).edit and po.status != "CANCELLED"
    blocked = bool(review["needs_internal_resend"] or review["review_status"] in {"REJECTED", "EDIT_REQUESTED"} or pdf_issue)
    accepted = review["review_status"] == "ACCEPTED" or bool(summary.get("fully_responded") and review["review_status"] == "NEW")
    revision_mode = request.args.get("mode") == "revision"
    revision_allowed = module_permissions(current_user, CONFIRMED_PERMISSION).edit and po.status != "CANCELLED"
    if revision_mode and not revision_allowed:
        abort(403)
    can_revise = bool(revision_allowed and accepted and not blocked and summary.get("answered_lines", 0))
    can_edit = bool(can_revise if revision_mode else allowed_edit and accepted and not blocked and not summary.get("fully_responded"))
    for line in lines:
        line["editable"] = bool(can_edit and not (line.get("proposal") and line["proposal"]["status"] == "PENDING") and int(line["effective_ordered_qty"]) > 0 and
                                (line["response_recorded"] if revision_mode else not line["response_recorded"]))
    has_editable_lines = any(line["editable"] for line in lines)
    can_decide = bool(module_permissions(current_user, FACTORY_PERMISSION).edit and not blocked and po.status != "CANCELLED"
        and (not summary.get("fully_responded") or review["review_status"] == "RECONFIRMATION"))
    can_accept = can_decide and review["review_status"] in {"NEW", "RECONFIRMATION"}
    dispatch_values = {}
    if confirmed:
        from .dispatch import dispatch_line_payloads
        dispatch_values = dispatch_line_payloads(po.id, [int(line["purchase_order_line_id"]) for line in lines])
    workflow_token = factory_workflow_token(po, current_user.id)
    if request.args.get("format") == "json":
        return jsonify(ok=True, order={"id": str(po.id), "po_ref": po.po_ref, "supplier": po.supplier.name,
            "document_version": int(po.document_version), "issued_version": int(po.issued_version),
            "status": summary.get("current_status"), "status_label": summary.get("current_status_label"), "confirmation_status": summary.get("confirmation_status"), "can_edit": can_edit, "queue": "confirmed" if confirmed else "requests",
            "review": review, "can_accept": can_accept, "can_revise": can_revise, "revision_mode": revision_mode,
            "workflow_token": workflow_token, "document_id": str(document.id) if document else None},
            lines=lines, page=page.page, pages=page.pages, total=page.total, per_page=page.per_page,
            has_next=page.has_next, has_prev=page.has_prev)
    return render_template("factory/order_details.html", po=po, line_page=page, lines=lines, summary=summary,
        status_labels=STATUS_LABELS, review_labels=REVIEW_LABELS, review=review, q=q, waiting=waiting,
        can_edit=can_edit, has_editable_lines=has_editable_lines, can_accept=can_accept, can_decide=can_decide,
        can_revise=can_revise, revision_mode=revision_mode, confirmed=confirmed, detail_endpoint=detail_endpoint,
        request_key=uuid4().hex, workflow_token=workflow_token, document=document, pdf_issue=pdf_issue,
        dispatch_values=dispatch_values, can_dispatch=bool(confirmed and allowed_edit and accepted and not blocked),
        pagination_args={"po_id": po.id, "q": q, "waiting": "1" if waiting else "", "mode": "revision" if revision_mode else ""})


@bp.get("/order-requests/<int:po_id>")
@login_required
@any_factory_view
def order_details(po_id):
    return _detail(po_id)


@bp.get("/confirmed-orders/<int:po_id>")
@login_required
@confirmed_view_required
def confirmed_order_details(po_id):
    return _detail(po_id, confirmed=True)


def _after_response(po_id):
    summary = order_summaries(current_user, (po_id,)).get(po_id, {})
    if summary.get("confirmed_queue") and module_permissions(current_user, CONFIRMED_PERMISSION).view:
        return url_for("factory.confirmed_order_details", po_id=po_id)
    return url_for("factory.order_details", po_id=po_id, waiting="1" if summary.get("waiting_lines") else "")


@bp.post("/order-requests/<int:po_id>/decision")
@login_required
@edit_required
def decide_order(po_id):
    payload = request.get_json(silent=True) or {}
    try:
        saved, replayed = apply_factory_decision(po_id=po_id, actor_id=current_user.id,
            action=payload.get("action"), remarks=payload.get("remarks"), request_key=payload.get("request_key"),
            workflow_token=payload.get("workflow_token"))
        message = "This decision was already saved." if replayed else {"ACCEPT": "Purchase Order accepted. Enter confirmed quantities and ETA.",
            "REJECT": "Purchase Order rejected. Procurement has been notified.",
            "SEND_FOR_EDIT": "Purchase Order returned for edit. Procurement has been notified."}[saved.action]
        flash(message, "success")
        return jsonify(ok=True, message=message, replayed=replayed, action_id=str(saved.id), redirect_url=_after_response(po_id))
    except LookupError: return jsonify(ok=False, message="Purchase Order was not found."), 404
    except PermissionError as exc: return jsonify(ok=False, message=str(exc)), 403
    except ConfirmationConflictError as exc: return jsonify(ok=False, message=str(exc)), 409
    except ConfirmationValidationError as exc: return jsonify(ok=False, message=str(exc)), 400


def _response_payload():
    payload = request.get_json(silent=True) or {}
    if not payload.get("workflow_token"):
        raise ConfirmationConflictError("Reopen the current Factory order before saving a response.")
    mode = payload.get("response_mode", "initial")
    if mode not in {"initial", "revision"}:
        raise ConfirmationValidationError("Choose the initial response or authorized Edit Confirmation action.")
    return payload, mode == "revision"


def _save_draft(po_id, *, confirmed=False):
    try:
        payload, revision = _response_payload()
        if revision != confirmed:
            raise ConfirmationValidationError("Use the authorized Edit Confirmation action for revisions and the Order Request form for unanswered lines.")
        count = save_factory_draft(po_id=po_id, actor_id=current_user.id, lines=payload.get("lines"),
            workflow_token=payload["workflow_token"], revision_mode=revision,
            permission_key=CONFIRMED_PERMISSION if confirmed else FACTORY_PERMISSION)
        return jsonify(ok=True, message=f"Draft saved for {count} line(s). No Factory response has been submitted.", saved_lines=count)
    except LookupError: return jsonify(ok=False, message="Purchase Order was not found."), 404
    except PermissionError as exc: return jsonify(ok=False, message=str(exc)), 403
    except ConfirmationConflictError as exc: return jsonify(ok=False, message=str(exc)), 409
    except ConfirmationValidationError as exc: return jsonify(ok=False, message=str(exc)), 400


@bp.post("/order-requests/<int:po_id>/draft")
@login_required
@edit_required
def save_draft(po_id):
    return _save_draft(po_id)


@bp.post("/confirmed-orders/<int:po_id>/draft")
@login_required
@confirmed_edit_required
def save_confirmed_draft(po_id):
    return _save_draft(po_id, confirmed=True)


def _submit_response(po_id, *, confirmed=False):
    try:
        payload, revision = _response_payload()
        if revision != confirmed:
            raise ConfirmationValidationError("Use the authorized Edit Confirmation action for revisions and the Order Request form for unanswered lines.")
        result = submit_factory_response(po_id=po_id, actor_id=current_user.id, confirmations=payload.get("lines"),
            request_key=payload.get("request_key"), remarks=payload.get("remarks"), workflow_token=payload["workflow_token"],
            revision_mode=revision, permission_key=CONFIRMED_PERMISSION if confirmed else FACTORY_PERMISSION)
        message = ("This response was already saved." if result.replayed else
            "Factory quantity differences submitted for requester confirmation. Equal-quantity responses, if any, were accepted." if result.proposal else
            "Factory confirmation revised." if revision else "Factory response submitted.")
        flash(message, "success")
        return jsonify(ok=True, event_id=str(result.event.id) if result.event else None, proposal_id=str(result.proposal.id) if result.proposal else None,
            awaiting_requester_confirmation=bool(result.proposal and result.proposal.status == "PENDING"), replayed=result.replayed, message=message,
            warnings=list(result.warnings), redirect_url=_after_response(po_id))
    except LookupError: return jsonify(ok=False, message="Purchase Order was not found."), 404
    except PermissionError as exc: return jsonify(ok=False, message=str(exc)), 403
    except ConfirmationConflictError as exc: return jsonify(ok=False, message=str(exc)), 409
    except ConfirmationValidationError as exc: return jsonify(ok=False, message=str(exc)), 400


@bp.post("/order-requests/<int:po_id>/respond")
@login_required
@edit_required
def submit_response(po_id):
    return _submit_response(po_id)


@bp.post("/confirmed-orders/<int:po_id>/respond")
@login_required
@confirmed_edit_required
def revise_confirmation(po_id):
    return _submit_response(po_id, confirmed=True)


@bp.get("/order-requests/<int:po_id>/history")
@login_required
@any_factory_view
def response_history(po_id):
    try: authorized_factory_po(current_user, po_id, permission_key=_view_key())
    except LookupError: abort(404)
    except PermissionError: abort(403)
    eligible = factory_lines_statement(current_user, po_ids=(po_id,)).with_only_columns(PurchaseOrderLine.id)
    event_ids = select(SupplierConfirmationEventLine.event_id).where(SupplierConfirmationEventLine.purchase_order_line_id.in_(eligible))
    statement = select(SupplierConfirmationEvent).where(SupplierConfirmationEvent.purchase_order_id == po_id,
        SupplierConfirmationEvent.response_mode.in_(("FACTORY_RESPONSE", "FACTORY_REVISION")),
        SupplierConfirmationEvent.id.in_(event_ids)).order_by(SupplierConfirmationEvent.created_at.desc(), SupplierConfirmationEvent.id.desc())
    page = paginate(statement, request.args.get("page", 1), per_page=10)
    rows = list(db.session.execute(select(SupplierConfirmationEventLine, PurchaseOrderLine.line_number).join(PurchaseOrderLine,
        PurchaseOrderLine.id == SupplierConfirmationEventLine.purchase_order_line_id).where(
        SupplierConfirmationEventLine.event_id.in_([row.id for row in page.items]),
        SupplierConfirmationEventLine.purchase_order_line_id.in_(eligible)).order_by(SupplierConfirmationEventLine.id)))
    by_event = {}
    for row, number in rows:
        by_event.setdefault(row.event_id, []).append({"purchase_order_line_id": str(row.purchase_order_line_id), "line_number": number,
            "old_confirmed_qty": str(row.previous_qty), "new_confirmed_qty": str(row.current_qty),
            "old_eta": row.previous_eta.isoformat() if row.previous_eta else None,
            "new_eta": row.current_eta.isoformat() if row.current_eta else None,
            "old_remarks": row.previous_remarks or "", "new_remarks": row.current_remarks or ""})
    return jsonify(ok=True, events=[{"id": str(row.id), "timestamp": row.created_at.isoformat(),
        "response_mode": row.response_mode, "remarks": row.remarks or "", "lines": by_event.get(row.id, [])}
        for row in page.items], page=page.page, pages=page.pages, total=page.total, has_next=page.has_next, has_prev=page.has_prev)


@bp.get("/order-requests/<int:po_id>/decisions")
@login_required
@any_factory_view
def decision_history(po_id):
    try: authorized_factory_po(current_user, po_id, permission_key=_view_key())
    except LookupError: abort(404)
    except PermissionError: abort(403)
    statement = select(FactoryOrderAction).join(FactoryOrderRequest,
        FactoryOrderRequest.id == FactoryOrderAction.factory_order_request_id).where(
        FactoryOrderRequest.purchase_order_id == po_id).order_by(FactoryOrderAction.created_at.desc(), FactoryOrderAction.id.desc())
    page = paginate(statement, request.args.get("page", 1), per_page=10)
    return jsonify(ok=True, actions=[{"id": str(row.id), "action": row.action, "document_version": int(row.document_version),
        "timestamp": row.created_at.isoformat(), "remarks": row.remarks or "", "previous_status": row.previous_status,
        "review_status": row.current_status} for row in page.items], page=page.page, pages=page.pages, total=page.total, has_next=page.has_next, has_prev=page.has_prev)


@bp.get("/order-requests/export.xlsx")
@login_required
@any_factory_view
def export_orders():
    from SIERRA_HEALTHCARE.app.modules.procurement.reporting import ProcurementReportSupplement, SUMMARY_HEADERS, summary_values
    supplement = ProcurementReportSupplement()
    from apex_runtime.report_filters import validate
    from sqlalchemy import func
    validate(ids=('po_id',), choices={'queue': ('requests', 'confirmed'),
        'sort': ('newest', 'oldest', 'eta', 'po'),
        'status': set(STATUS_LABELS) | set(REVIEW_LABELS) | {'AWAITING_REQUESTER_CONFIRMATION', 'ABOVE_ORDERED'}})
    try:
        filters = _filters()
        queue = "confirmed" if request.args.get("queue") == "confirmed" else "requests"
        if request.args.get("po_id"):
            po = authorized_factory_po(current_user, int(request.args["po_id"]), permission_key=_view_key())
            eligible = factory_lines_statement(current_user, po_ids=(po.id,)).with_only_columns(PurchaseOrderLine.id)
        else:
            from ...core.queue_sort import preference
            if request.args.get('queue_order'):
                filters['sort'] = request.args['queue_order']
            elif not request.args.get('sort'):
                endpoint = 'factory.confirmed_orders' if queue == 'confirmed' else 'factory.order_requests'
                filters['sort'] = preference(endpoint).get('order', 'newest')
            visible = orders_statement(current_user, queue=queue, **filters)
            ranked = visible.with_only_columns(PurchaseOrder.id.label('id'),
                func.row_number().over(order_by=tuple(visible._order_by_clauses)).label('position')).order_by(None).cte('factory_export_scope')
            eligible = factory_lines_statement(current_user).where(PurchaseOrder.id.in_(select(ranked.c.id))).with_only_columns(PurchaseOrderLine.id)
        quantities = confirmation_lines_statement().where(PurchaseOrderLine.id.in_(eligible)).subquery("export_factory_quantities")
        current_statuses = current_status_statement().subquery("export_current_factory_status")
        statement = (select(PurchaseOrder.id.label('canonical_po_id'), PurchaseOrderLine.id.label('canonical_line_id'), PurchaseOrder.po_ref, PurchaseOrderLine.line_number, Item.item_code, Item.nupco_code, Item.item_name,
            quantities.c.ordered.label("ordered_qty"), quantities.c.confirmed, quantities.c.responded, SupplierResponseLine.eta,
            quantities.c.shortfall, quantities.c.waiting, quantities.c.ordered.label("active_ordered"),
            quantities.c.additional, SupplierResponseLine.remarks, Supplier.name.label("supplier_name"),
            current_statuses.c.status_label.label("current_status_label"), FactoryQuantityProposalLine.proposed_qty,
            FactoryQuantityProposalLine.proposed_eta, FactoryQuantityProposal.status.label("proposal_status"))
            .select_from(PurchaseOrder).join(PurchaseOrderLine, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id)
            .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
            .join(Item, Item.id == PurchaseOrderLine.item_id)
            .join(quantities, quantities.c.line_id == PurchaseOrderLine.id)
            .join(current_statuses, current_statuses.c.po_id == PurchaseOrder.id)
            .outerjoin(FactoryQuantityProposalLine, (FactoryQuantityProposalLine.purchase_order_line_id == PurchaseOrderLine.id)
                & FactoryQuantityProposalLine.is_current.is_(True))
            .outerjoin(FactoryQuantityProposal, FactoryQuantityProposal.id == FactoryQuantityProposalLine.proposal_id)
            .outerjoin(SupplierResponse, SupplierResponse.purchase_order_id == PurchaseOrder.id)
            .outerjoin(SupplierResponseLine, (SupplierResponseLine.supplier_response_id == SupplierResponse.id)
                & (SupplierResponseLine.purchase_order_line_id == PurchaseOrderLine.id))
            .where(quantities.c.ordered > 0)
            .order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc(), PurchaseOrderLine.id)
            .execution_options(yield_per=500))
        if not request.args.get('po_id'):
            statement = statement.join(ranked, ranked.c.id == PurchaseOrder.id).order_by(None).order_by(ranked.c.position, PurchaseOrderLine.id)
        def excel_quantity(value):
            # Excel numeric cells retain only15 significant decimal digits.
            # Preserve valid BIGINT quantities as text beyond that boundary.
            number = int(value)
            return str(number) if abs(number) > 999999999999999 else number
        def values():
            from itertools import islice
            cursor = iter(db.session.execute(statement))
            while True:
                batch = list(islice(cursor, 350))
                if not batch:
                    break
                po_map, line_map, ready_map = supplement.collect(
                    (row.canonical_po_id for row in batch),
                    line_ids=(row.canonical_line_id for row in batch))
                for row in batch:
                    yield (row.po_ref, row.line_number, row.item_code, row.nupco_code, row.item_name, excel_quantity(row.ordered_qty),
                    excel_quantity(row.confirmed) if row.responded else "Not Yet Responded", row.eta,
                    PROPOSAL_LABELS[row.proposal_status] if row.proposal_status in {"PENDING", "REJECTED", "CHANGES_REQUESTED"}
                        else line_confirmation(int(row.active_ordered),int(row.confirmed),responded=bool(row.responded))["status_label"],
                    row.remarks or "", row.supplier_name, excel_quantity(row.additional), excel_quantity(row.shortfall),
                    0 if row.proposal_status == "PENDING" else excel_quantity(row.waiting), row.current_status_label,
                    excel_quantity(row.proposed_qty) if row.proposal_status in {"PENDING", "REJECTED", "CHANGES_REQUESTED"} else None,
                    row.proposed_eta if row.proposal_status in {"PENDING", "REJECTED", "CHANGES_REQUESTED"} else None,
                    row.proposal_status or "", po_map.get(int(row.canonical_po_id),''),
                    line_map.get(int(row.canonical_line_id),''), *summary_values(ready_map, row.canonical_line_id))
        output = supplement.xlsx(["PO Number", "PO Line", "Item Code", "NUPCO Code", "Item", "Ordered Quantity",
            "Accepted Confirmed Quantity", "ETA", "Line Confirmation", "Remarks", "Supplier", "Additional Confirmed Quantity", "Shortfall Quantity",
            "Waiting for Confirmation", "Current PO Status", "Factory Proposed Quantity", "Proposed ETA", "Requester Decision", "PO Comments", "Line Comments", *SUMMARY_HEADERS], values(), report_name="Factory Confirmed Orders" if queue == "confirmed" else "Factory Order Requests",
            filters={"Search": filters["search"], "Status": STATUS_LABELS.get(filters["status"], REVIEW_LABELS.get(filters["status"], "All"))})
        response = send_file(output, as_attachment=True, download_name="Factory_Confirmed_Orders.xlsx" if queue == "confirmed" else "Factory_Order_Requests.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response.headers["Cache-Control"] = "private, no-store"
        return response
    except LookupError: abort(404)
    except PermissionError: abort(403)
    except (TypeError, ValueError): abort(400)
