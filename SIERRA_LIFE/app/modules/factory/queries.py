"""Bounded Factory views of the canonical Procurement response projections."""
from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination
from flask import has_request_context, request

from sqlalchemy import and_, case, exists, false, func, literal, or_, select
from sqlalchemy.orm import joinedload

from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.independent.models import LifeCustomer, LifeCustomerOrder
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.procurement.confirmation_queries import confirmation_lines_statement
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import confirmation_summary, line_confirmation
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine, SupplierResponse, SupplierResponseLine
from SIERRA_LIFE.app.modules.suppliers.models import Supplier
from .models import FactoryResponseDraftLine
from .proposal_models import FactoryQuantityDecision, FactoryQuantityProposal
from .proposals import current_proposals_for_lines, pending_proposal_exists
from .current_status import current_po_statuses
from .lifecycle_models import FactoryOrderRequest
from .routing import CONFIRMED_PERMISSION, FACTORY_PERMISSION, factory_lines_statement, require_factory_actor, factory_parent_conditions


def summary_subquery(actor, po_ids=None):
    eligible = factory_lines_statement(actor, po_ids=po_ids).with_only_columns(PurchaseOrderLine.id)
    values = confirmation_lines_statement(po_ids).where(PurchaseOrderLine.id.in_(eligible)).subquery("factory_confirmation_values")
    answered = func.sum(case((values.c.responded & (values.c.ordered > 0), 1), else_=0))
    waiting = func.sum(case((~values.c.responded & (values.c.ordered > 0), 1), else_=0))
    shortfall = func.sum(case((values.c.responded & (values.c.shortfall > 0), 1), else_=0))
    state = case((answered + waiting == 0, "INACTIVE"), (answered == 0, "WAITING"),
                 (waiting > 0, "PARTIALLY_CONFIRMED"), (shortfall > 0, "SHORTFALL"), else_="CONFIRMED")
    return (select(values.c.po_id, func.count(values.c.line_id).label("item_count"),
                   waiting.label("waiting_lines"), shortfall.label("shortfall_lines"),
                   answered.label("answered_lines"), state.label("confirmation_status"),
                   func.coalesce(func.sum(values.c.ordered), 0).label("ordered_qty"),
                   func.coalesce(func.sum(values.c.ordered), 0).label("active_ordered_qty"),
                   func.coalesce(func.sum(case((values.c.responded, values.c.confirmed), else_=0)), 0).label("confirmed_qty"),
                   func.coalesce(func.sum(values.c.additional), 0).label("additional_confirmed_qty"),
                   func.min(SupplierResponseLine.eta).label("earliest_eta"),
                   func.max(SupplierResponseLine.eta).label("latest_eta"))
            .select_from(values).join(PurchaseOrderLine, PurchaseOrderLine.id == values.c.line_id)
            .outerjoin(SupplierResponse, SupplierResponse.purchase_order_id == values.c.po_id)
            .outerjoin(SupplierResponseLine, (SupplierResponseLine.supplier_response_id == SupplierResponse.id)
                       & (SupplierResponseLine.purchase_order_line_id == values.c.line_id))
            .where(values.c.ordered > 0)
            .group_by(values.c.po_id).subquery("factory_summary"))


def orders_statement(actor, *, search="", status="", sort="newest", queue="requests"):
    require_factory_actor(actor, permission_key=CONFIRMED_PERMISSION if queue == "confirmed" else FACTORY_PERMISSION)
    from ..flow.models import Work
    # Parent authorization stays in SQL; only its issued lines are probed.
    # Item identity is guaranteed by the canonical line's required foreign key.
    lines = confirmation_lines_statement(parent_id=PurchaseOrder.id).where(
        PurchaseOrderLine.added_version <= PurchaseOrder.issued_version)
    quantities = lines.selected_columns
    def active_exists(*conditions):
        return lines.with_only_columns(literal(1)).where(quantities.ordered > 0, *conditions).limit(1).offset(0).exists()
    has_active = active_exists()
    answered = active_exists(quantities.responded.is_(True))
    waiting = active_exists(quantities.responded.is_(False))
    shortfall = active_exists(quantities.responded.is_(True), quantities.shortfall > 0)
    review = func.coalesce(select(FactoryOrderRequest.review_status).where(
        FactoryOrderRequest.purchase_order_id == PurchaseOrder.id).correlate(PurchaseOrder).scalar_subquery(), "NEW")
    complete = and_(answered, ~waiting,
                    review.notin_(("REJECTED", "EDIT_REQUESTED", "RECONFIRMATION")),
                    PurchaseOrder.document_version <= PurchaseOrder.issued_version,
                    pending_proposal_exists(PurchaseOrder.id).is_(False))
    stmt = (select(PurchaseOrder)
            .options(joinedload(PurchaseOrder.supplier)).where(PurchaseOrder.status != "CANCELLED",
                *factory_parent_conditions(actor), has_active,
                ~select(Work.id).where(Work.po_id==PurchaseOrder.id).exists()))
    if not (has_request_context() and request.args.get('action_required')):
        # The registered source also includes explicit revision responsibilities
        # after a previously recorded response. Its exact parent/line set owns
        # this action view; the ordinary tab gate remains unchanged otherwise.
        if queue == "confirmed":
            stmt = stmt.where(complete)
        elif queue == "requests":
            stmt = stmt.where(~complete)
    if search:
        needle = "%" + str(search).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        matching = factory_lines_statement(actor)
        matching = matching.with_only_columns(PurchaseOrderLine.purchase_order_id).where(or_(
            Item.item_code.ilike(needle, escape="\\"), Item.nupco_code.ilike(needle, escape="\\"),
            Item.item_name.ilike(needle, escape="\\"), PurchaseOrderLine.line_number.ilike(needle, escape="\\")))
        stmt = stmt.where(or_(PurchaseOrder.po_ref.ilike(needle, escape="\\"),
            PurchaseOrder.life_customer_order.has(or_(
                LifeCustomerOrder.customer_order_reference.ilike(needle, escape="\\"),
                LifeCustomerOrder.customer.has(LifeCustomer.name.ilike(needle, escape="\\")))),
            PurchaseOrder.supplier.has(Supplier.name.ilike(needle, escape="\\")), PurchaseOrder.id.in_(matching)))
    if status == "AWAITING_REQUESTER_CONFIRMATION":
        stmt = stmt.where(pending_proposal_exists(PurchaseOrder.id))
    elif status in {"WAITING", "PARTIALLY_CONFIRMED", "SHORTFALL", "CONFIRMED", "INACTIVE"}:
        conditions = {"WAITING": ~answered, "PARTIALLY_CONFIRMED": and_(answered, waiting),
            "SHORTFALL": and_(answered, ~waiting, shortfall),
            "CONFIRMED": and_(answered, ~waiting, ~shortfall), "INACTIVE": false()}
        stmt = stmt.where(conditions[status])
    elif status in {"NEW", "ACCEPTED", "REJECTED", "EDIT_REQUESTED", "RECONFIRMATION"}:
        stmt = stmt.where(review == status)
    elif status == "ABOVE_ORDERED":
        stmt = stmt.where(active_exists(quantities.additional > 0))
    ordering = {"oldest": (PurchaseOrder.created_at.asc(), PurchaseOrder.id.asc()),
                "po": (PurchaseOrder.po_ref.asc(), PurchaseOrder.id.asc())}
    if sort == "eta":
        # ETA is a global derived sort. Compute its metadata only when selected.
        summary = summary_subquery(actor)
        stmt = stmt.join(summary, summary.c.po_id == PurchaseOrder.id)
        ordering["eta"] = (summary.c.earliest_eta.asc().nulls_last(), PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc())
    return action_destination((stmt.order_by(*ordering.get(sort, (PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc())))), 'factory_order', PurchaseOrder.id, user=actor)


def order_summaries(actor, po_ids):
    ids = tuple(po_ids)
    if not ids:
        return {}
    query = summary_subquery(actor, ids)
    records = db.session.execute(select(query, FactoryOrderRequest.review_status,
        FactoryOrderRequest.document_version.label("review_document_version"),
        (PurchaseOrder.document_version > PurchaseOrder.issued_version).label("needs_internal_resend"))
        .select_from(query)
        .join(PurchaseOrder, PurchaseOrder.id == query.c.po_id)
        .outerjoin(FactoryOrderRequest, FactoryOrderRequest.purchase_order_id == query.c.po_id)).mappings()
    current_statuses = current_po_statuses(ids)
    result = {}
    for row in records:
        value = dict(row)
        value["review_status"] = value["review_status"] or "NEW"
        value["fully_responded"] = value["answered_lines"] > 0 and value["waiting_lines"] == 0
        current = current_statuses.get(int(row["po_id"]), {})
        value["current_status"] = current.get("status")
        value["current_status_label"] = current.get("status_label")
        value["pending_proposals"] = int(current.get("pending_proposals", 0))
        value["confirmed_queue"] = bool(not value["pending_proposals"] and value["fully_responded"] and not value["needs_internal_resend"]
            and value["review_status"] not in {"REJECTED", "EDIT_REQUESTED", "RECONFIRMATION"})
        value["confirmation_label"] = ("Confirmed — Above Ordered Quantity" if value["confirmation_status"] == "CONFIRMED"
            and int(value["additional_confirmed_qty"]) > 0 else None)
        result[int(row["po_id"])] = value
    return result


def line_statement(actor, po_id, *, search="", waiting_only=False):
    stmt = factory_lines_statement(actor, po_ids=(int(po_id),)).options(joinedload(PurchaseOrderLine.item))
    active = confirmation_lines_statement((int(po_id),)).subquery("factory_active_operational_lines")
    stmt = stmt.where(PurchaseOrderLine.id.in_(select(active.c.line_id).where(active.c.ordered > 0)))
    if search:
        needle = "%" + str(search).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(or_(Item.item_code.ilike(needle, escape="\\"), Item.item_name.ilike(needle, escape="\\"),
                              Item.nupco_code.ilike(needle, escape="\\"), PurchaseOrderLine.line_number.ilike(needle, escape="\\")))
    if waiting_only:
        answered = exists(select(SupplierResponseLine.id).join(SupplierResponse,
            SupplierResponse.id == SupplierResponseLine.supplier_response_id).where(
            SupplierResponse.purchase_order_id == PurchaseOrderLine.purchase_order_id,
            SupplierResponseLine.purchase_order_line_id == PurchaseOrderLine.id,
            SupplierResponseLine.response_recorded.is_(True)))
        stmt = stmt.where(~answered)
    return action_destination((stmt.order_by(PurchaseOrderLine.added_version.desc(), PurchaseOrderLine.id.asc())), 'factory_line', PurchaseOrderLine.id, user=actor)


def line_payloads(actor, po, lines):
    """Three page-bounded reads, independent of the number of rendered lines."""
    ids = tuple(int(line.id) for line in lines)
    if not ids:
        return []
    quantities = {int(row.line_id): row for row in db.session.execute(
        confirmation_lines_statement((int(po.id),)).where(PurchaseOrderLine.id.in_(ids)))}
    responses = {int(row.purchase_order_line_id): row for row in db.session.execute(
        select(SupplierResponseLine).join(SupplierResponse).where(
            SupplierResponse.purchase_order_id == po.id, SupplierResponseLine.purchase_order_line_id.in_(ids))).scalars()}
    drafts = {int(row.purchase_order_line_id): row for row in db.session.execute(select(FactoryResponseDraftLine).where(
        FactoryResponseDraftLine.user_id == actor.id, FactoryResponseDraftLine.purchase_order_line_id.in_(ids))).scalars()}
    proposals = current_proposals_for_lines(ids)
    decisions = {int(row.proposal_id): row for row in db.session.scalars(select(FactoryQuantityDecision).where(
        FactoryQuantityDecision.proposal_id.in_([proposal.id for _, proposal in proposals.values()])))} if proposals else {}
    from .departments import department_context
    department_values = department_context(actor, ids)
    result = []
    for line in lines:
        value = quantities[int(line.id)]
        response = responses.get(int(line.id))
        draft = drafts.get(int(line.id))
        state = line_confirmation(int(value.ordered), int(value.confirmed), responded=bool(value.responded))
        pending = proposals.get(int(line.id))
        proposal_value = None
        if pending and pending[1].status in {"PENDING", "REJECTED", "CHANGES_REQUESTED"}:
            from .proposals import PROPOSAL_LABELS
            from SIERRA_LIFE.app.core.workspaces import workspace_url_for
            proposed_line, proposal = pending
            decision = decisions.get(int(proposal.id))
            proposal_value = {"id": str(proposal.id), "status": proposal.status, "label": PROPOSAL_LABELS[proposal.status],
                "quantity": str(proposed_line.proposed_qty), "proposal_change_type": proposed_line.proposal_change_type, "eta": proposed_line.proposed_eta.isoformat() if proposed_line.proposed_eta else "",
                "remarks": proposed_line.proposed_remarks or "", "decision_remarks": decision.remarks or "" if decision else "",
                "url": workspace_url_for("factory_proposals.proposal_details", proposal_id=proposal.id)}
            state["status"] = "AWAITING_REQUESTER_CONFIRMATION" if proposal.status == "PENDING" else "CHANGES_REQUESTED"
            state["status_label"] = PROPOSAL_LABELS[proposal.status]
            if proposal.status == "PENDING": state["waiting"] = 0
        stamp = response.updated_at.isoformat() if response else None
        stale = bool(draft and (draft.expected_ordered_qty != int(value.ordered)
            or draft.expected_confirmed_qty != int(value.confirmed)
            or draft.expected_response_recorded != bool(value.responded)
            or draft.expected_response_updated_at != (response.updated_at if response else None)))
        result.append({**department_values.get(int(line.id), {}), "purchase_order_line_id": str(line.id), "line_number": line.line_number,
            "item_id": str(line.item_id), "item_code": line.item.item_code, "nupco_code": line.item.nupco_code,
            "item_name": line.item.item_name, "ordered_qty": str(value.ordered), "proposal": proposal_value,
            "effective_ordered_qty": str(value.ordered), "confirmed_qty": str(value.confirmed) if value.responded else None,
            "response_recorded": bool(value.responded), "status": state["status"], "status_label": state["status_label"],
            "shortfall_qty": str(state["shortfall"]), "waiting_qty": str(state["waiting"]),
            "additional_confirmed_qty": str(state["additional"]),
            "eta": response.eta.isoformat() if response and response.eta else None,
            "remarks": response.remarks or "" if response else "", "added_version": int(line.added_version),
            "is_new": int(line.added_version) > 1 and not value.responded,
            "expected_ordered_qty": str(value.ordered), "expected_confirmed_qty": str(value.confirmed),
            "expected_response_recorded": bool(value.responded), "expected_response_updated_at": stamp,
            "draft": {"quantity": str(draft.draft_qty) if draft.draft_qty is not None else "",
                      "eta": draft.eta.isoformat() if draft.eta else "", "remarks": draft.remarks or "",
                      "stale": stale} if draft else None})
    return result
