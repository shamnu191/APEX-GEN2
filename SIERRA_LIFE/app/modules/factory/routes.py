from __future__ import annotations

from functools import wraps
from uuid import uuid4
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import select

from SIERRA_LIFE.app.core.excel import xlsx_response_bytes
from SIERRA_LIFE.app.core.pagination import paginate
from SIERRA_LIFE.app.core.security import module_permissions, permission_required
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.procurement.confirmation_models import SupplierConfirmationEvent, SupplierConfirmationEventLine
from SIERRA_LIFE.app.modules.procurement.confirmation_queries import confirmation_lines_statement
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import ConfirmationConflictError, ConfirmationValidationError, STATUS_LABELS, line_confirmation
from SIERRA_LIFE.app.modules.procurement.confirmation_service import submit_factory_response
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine, SupplierResponse, SupplierResponseLine
from SIERRA_LIFE.app.modules.suppliers.models import Supplier
from .lifecycle import REVIEW_LABELS, apply_factory_decision, factory_workflow_token, review_payload
from .lifecycle_models import FactoryOrderAction, FactoryOrderRequest
from .queries import line_payloads, line_statement, order_summaries, orders_statement
from .routing import CONFIRMED_PERMISSION, FACTORY_PERMISSION, authorized_factory_po, factory_lines_statement
from .services import save_factory_draft
from .current_status import current_po_status, current_status_statement
from .proposal_models import FactoryQuantityProposal, FactoryQuantityProposalLine
from .proposals import PROPOSAL_LABELS
from .http import json_payload
from .references import factory_order_references
from .synchronization import synchronization_state, decision_sync_message

bp = Blueprint("factory", __name__, url_prefix="/factory", template_folder="templates")
view_required = permission_required(FACTORY_PERMISSION, "view")
edit_required = permission_required(FACTORY_PERMISSION, "edit")
confirmed_view_required = permission_required(CONFIRMED_PERMISSION, "view")
confirmed_edit_required = permission_required(CONFIRMED_PERMISSION, "edit")


@bp.before_request
def protect_managed_confirmation():
    pk = (request.view_args or {}).get('po_id')
    if request.endpoint == 'factory.export_orders':
        pk = request.args.get('po_id',type=int)
    if pk and request.endpoint not in ('factory.order_details','factory.confirmed_order_details'):
        from ..flow.models import Work
        if db.session.scalar(select(Work.id).where(Work.po_id == pk).limit(1)):
            abort(409 if request.method=='POST' else 404,
                  description='Use the assigned production line to review this order.')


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
    if request.args.get('legacy') != '1' and request.args.get('_facets') != '1':
        from ..flow.orders import order_list
        return order_list(queue)
    if request.args.get("_facets") == "1":
        from SIERRA_LIFE.app.core.facets import factory_facets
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
    return redirect(url_for('operations.order_tracking'))


def _detail(po_id, *, confirmed=False):
    from ..flow.models import Work
    if db.session.scalar(select(Work.id).where(Work.po_id == po_id).limit(1)):
        if confirmed:
            from ..flow.sales import SalesLink
            linked=db.session.scalar(select(SalesLink.sales_order_id).where(SalesLink.po_id==po_id))
            return redirect(url_for('operations.order_tracking',po_id=linked))
        return redirect(url_for('flow.orders', po_id=po_id))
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
                    return redirect(url_for("factory.order_details", po_id=po.id,
                        **{key: request.args[key] for key in ('mode','action_required') if key in request.args}))
            else:
                abort(403)
        if not confirmed and summary.get("confirmed_queue") and module_permissions(current_user, CONFIRMED_PERMISSION).view:
            if request.args.get("format") == "json":
                confirmed = True
            else:
                return redirect(url_for("factory.confirmed_order_details", po_id=po.id,
                    **{key: request.args[key] for key in ('mode','action_required') if key in request.args}))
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
        line["editable"] = bool(can_edit and line.get("can_respond", False) and not (line.get("proposal") and line["proposal"]["status"] == "PENDING") and int(line["effective_ordered_qty"]) > 0 and
                                (line["response_recorded"] if revision_mode else not line["response_recorded"]))
    has_editable_lines = any(line["editable"] for line in lines)
    can_decide = bool(module_permissions(current_user, FACTORY_PERMISSION).edit and not blocked and po.status != "CANCELLED"
        and (not summary.get("fully_responded") or review["review_status"] == "RECONFIRMATION"))
    from .departments import require_parent_decision_scope
    if can_decide:
        try:
            require_parent_decision_scope(current_user, po, "ACCEPT")
        except PermissionError:
            can_decide = False
    can_accept = can_decide and review["review_status"] in {"NEW", "RECONFIRMATION"}
    dispatch_values = {}
    if confirmed:
        from .dispatch import dispatch_line_payloads
        dispatch_values = dispatch_line_payloads(po.id, [int(line["purchase_order_line_id"]) for line in lines])
    workflow_token = factory_workflow_token(po, current_user.id)
    sync = synchronization_state(po.id)
    if request.args.get("format") == "json":
        return jsonify(ok=True, order={**factory_order_references(po), "id": str(po.id), "po_ref": po.po_ref, "supplier": po.supplier.name,
            "document_version": int(po.document_version), "issued_version": int(po.issued_version),
            "status": summary.get("current_status"), "status_label": summary.get("current_status_label"), "confirmation_status": summary.get("confirmation_status"), "can_edit": can_edit, "queue": "confirmed" if confirmed else "requests",
            "review": review, "can_accept": can_accept, "can_decide": can_decide, "can_revise": can_revise, "revision_mode": revision_mode, "synchronization": sync,
            "workflow_token": workflow_token, "document_id": str(document.id) if document else None},
            lines=lines, page=page.page, pages=page.pages, total=page.total, per_page=page.per_page,
            has_next=page.has_next, has_prev=page.has_prev)
    return render_template("factory/order_details.html", po=po, line_page=page, lines=lines, summary=summary,
        status_labels=STATUS_LABELS, review_labels=REVIEW_LABELS, review=review, synchronization=sync, q=q, waiting=waiting,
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
    try:
        payload = json_payload()
        saved, replayed = apply_factory_decision(po_id=po_id, actor_id=current_user.id,
            action=payload.get("action"), remarks=payload.get("remarks"), request_key=payload.get("request_key"),
            workflow_token=payload.get("workflow_token"))
        po = db.session.get(PurchaseOrder, int(po_id))
        sync = synchronization_state(po_id)
        message = "This decision was already saved." if replayed else {
            "ACCEPT": "Purchase Order accepted for departmental review. Confirm only your assigned PO lines.",
            "REJECT": "Purchase Order rejection saved.",
            "SEND_FOR_EDIT": "Purchase Order returned for customer review."}[saved.action]
        sync_message = decision_sync_message(sync)
        if sync_message:
            message += " " + sync_message
        authoritative_review = review_payload(po)
        return jsonify(ok=True, message=message, replayed=replayed, action_id=str(saved.id),
            decision=saved.action, status=authoritative_review["review_status"], decision_result=saved.current_status,
            factory_order_id=str(po.id),
            factory_order_request_id=str(saved.factory_order_request_id),
            document_version=int(po.issued_version), review=authoritative_review,
            synchronization=sync, **factory_order_references(po), redirect_url=_after_response(po_id))
    except LookupError: return jsonify(ok=False, message="Purchase Order was not found."), 404
    except PermissionError as exc: return jsonify(ok=False, message=str(exc)), 403
    except ConfirmationConflictError as exc: return jsonify(ok=False, message=str(exc)), 409
    except ConfirmationValidationError as exc: return jsonify(ok=False, message=str(exc)), 400


def _response_payload():
    payload = json_payload()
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
            raise ConfirmationValidationError("Use the authorized Edit Confirmation action for revisions and the Review PO Request form for unanswered lines.")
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
            raise ConfirmationValidationError("Use the authorized Edit Confirmation action for revisions and the Review PO Request form for unanswered lines.")
        result = submit_factory_response(po_id=po_id, actor_id=current_user.id, confirmations=payload.get("lines"),
            request_key=payload.get("request_key"), remarks=payload.get("remarks"), workflow_token=payload["workflow_token"],
            revision_mode=revision, permission_key=CONFIRMED_PERMISSION if confirmed else FACTORY_PERMISSION)
        message = ("This response was already saved." if result.replayed else
            "Factory quantity, date or condition changes submitted for customer approval. Unchanged commitments, if any, were accepted." if result.proposal else
            "Factory confirmation revised." if revision else "Factory response submitted.")
        po = db.session.get(PurchaseOrder, int(po_id))
        sync = synchronization_state(po_id)
        if decision_sync_message(sync):
            message += " " + decision_sync_message(sync)
        summary = order_summaries(current_user, (po_id,)).get(po_id, {})
        return jsonify(ok=True, **factory_order_references(po), factory_order_id=str(po.id),
            purchase_order_line_ids=[str(value["purchase_order_line_id"]) for value in payload["lines"]],
            status=summary.get("current_status"), status_label=summary.get("current_status_label"),
            review=review_payload(po), synchronization=sync,
            event_id=str(result.event.id) if result.event else None, proposal_id=str(result.proposal.id) if result.proposal else None,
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
    from .departments import department_context
    department_values = department_context(current_user, [row.purchase_order_line_id for row, _ in rows])
    by_event = {}
    for row, number in rows:
        by_event.setdefault(row.event_id, []).append({**department_values.get(int(row.purchase_order_line_id), {}),
            "purchase_order_line_id": str(row.purchase_order_line_id), "line_number": number,
            "old_confirmed_qty": str(row.previous_qty), "new_confirmed_qty": str(row.current_qty),
            "old_eta": row.previous_eta.isoformat() if row.previous_eta else None,
            "new_eta": row.current_eta.isoformat() if row.current_eta else None,
            "old_remarks": row.previous_remarks or "", "new_remarks": row.current_remarks or ""})
    return jsonify(ok=True, **factory_order_references(db.session.get(PurchaseOrder, po_id)),
        events=[{"id": str(row.id), "actor_id": str(row.actor_id), "timestamp": row.created_at.isoformat(),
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
    return jsonify(ok=True, **factory_order_references(db.session.get(PurchaseOrder, po_id)),
        actions=[{"id": str(row.id), "actor_id": str(row.actor_id) if row.actor_id else None,
        "action": row.action, "document_version": int(row.document_version),
        "timestamp": row.created_at.isoformat(), "remarks": row.remarks or "", "previous_status": row.previous_status,
        "review_status": row.current_status} for row in page.items], page=page.page, pages=page.pages, total=page.total, has_next=page.has_next, has_prev=page.has_prev)


@bp.get("/order-requests/export.xlsx")
@login_required
@any_factory_view
def export_orders():
    from SIERRA_LIFE.app.independent.models import LifeCustomer, LifeCustomerOrder
    from .departments import department_context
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
        statement = (select(PurchaseOrder.po_ref, LifeCustomerOrder.customer_order_reference.label("customer_po_reference"),
            LifeCustomer.name.label("customer_name"), LifeCustomer.intercompany, PurchaseOrderLine.id.label("line_id"), PurchaseOrderLine.line_number, Item.item_code, Item.nupco_code, Item.item_name,
            quantities.c.ordered.label("ordered_qty"), quantities.c.confirmed, quantities.c.responded, SupplierResponseLine.eta,
            quantities.c.shortfall, quantities.c.waiting, quantities.c.ordered.label("active_ordered"),
            quantities.c.additional, SupplierResponseLine.remarks, Supplier.name.label("supplier_name"),
            current_statuses.c.status_label.label("current_status_label"), FactoryQuantityProposalLine.proposed_qty,
            FactoryQuantityProposalLine.proposed_eta, FactoryQuantityProposalLine.proposal_change_type, FactoryQuantityProposal.status.label("proposal_status"))
            .select_from(PurchaseOrder).join(PurchaseOrderLine, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id)
            .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
            .outerjoin(LifeCustomerOrder, LifeCustomerOrder.purchase_order_id == PurchaseOrder.id)
            .outerjoin(LifeCustomer, LifeCustomer.id == LifeCustomerOrder.customer_id)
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
            for batch in db.session.execute(statement).partitions(500):
                departments = department_context(current_user, [row.line_id for row in batch])
                for row in batch:
                    yield (row.po_ref, row.customer_po_reference or "", row.customer_name or "",
                        "Sierra Healthcare" if row.intercompany else "External Customer" if row.customer_name else "",
                        row.line_number, departments.get(int(row.line_id), {}).get("department_label", "Not assigned"),
                        row.item_code, row.nupco_code, row.item_name, excel_quantity(row.ordered_qty),
                    excel_quantity(row.confirmed) if row.responded else "Not Yet Responded", row.eta,
                    PROPOSAL_LABELS[row.proposal_status] if row.proposal_status in {"PENDING", "REJECTED", "CHANGES_REQUESTED"}
                        else line_confirmation(int(row.active_ordered),int(row.confirmed),responded=bool(row.responded))["status_label"],
                    row.remarks or "", row.supplier_name, excel_quantity(row.additional), excel_quantity(row.shortfall),
                    0 if row.proposal_status == "PENDING" else excel_quantity(row.waiting), row.current_status_label,
                    excel_quantity(row.proposed_qty) if row.proposal_status in {"PENDING", "REJECTED", "CHANGES_REQUESTED"} else None,
                    row.proposed_eta if row.proposal_status in {"PENDING", "REJECTED", "CHANGES_REQUESTED"} else None,
                    row.proposal_status or "", {"QUANTITY": "Quantity", "DATE": "Delivery Date", "CONDITIONS": "Agreed Conditions"}.get(row.proposal_change_type, ""))
        output = xlsx_response_bytes(["Sierra Life PO Number", "Customer PO Reference", "Customer Name", "Source Workspace", "PO Line", "Department", "Item Code", "NUPCO Code", "Item", "Ordered Quantity",
            "Accepted Confirmed Quantity", "ETA", "Line Confirmation", "Remarks", "Supplier", "Additional Confirmed Quantity", "Shortfall Quantity",
            "Waiting for Confirmation", "Current PO Status", "Factory Proposed Quantity", "Proposed ETA", "Requester Decision", "Proposal Change Type"], values(), report_name="Factory Confirmed Orders" if queue == "confirmed" else "Review PO Request",
            filters={"Search": filters["search"], "Status": STATUS_LABELS.get(filters["status"], REVIEW_LABELS.get(filters["status"], "All"))})
        return send_file(output, as_attachment=True, download_name="Factory_Confirmed_Orders.xlsx" if queue == "confirmed" else "Review_PO_Request.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    except LookupError: abort(404)
    except PermissionError: abort(403)
    except (TypeError, ValueError): abort(400)
