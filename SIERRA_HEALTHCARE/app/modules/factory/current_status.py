"""One SQL-derived current PO status shared by Procurement and Factory.

Underlying confirmation and dispatch metrics remain separate facts. The current
badge expresses the required action from the canonical records, never a second
independently editable status flag. Queries are batchable and SQL-filterable.
"""
from __future__ import annotations

from sqlalchemy import case, func, select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_queries import confirmation_lines_statement
from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import sierra_supplier_condition
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderCancellationRequest, PO_STATUS_LABELS
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from .lifecycle_models import FactoryOrderRequest
from .proposal_models import FactoryQuantityProposal, FactoryQuantityProposalLine

CURRENT_STATUS_LABELS = dict(PO_STATUS_LABELS, FULLY_DISPATCHED="Dispatched", PARTIALLY_RECEIVED="Partially Received",
    AWAITING_FACTORY_REVIEW="Awaiting Factory Review", RETURNED_FOR_EDIT="Returned for Edit",
    AWAITING_REQUESTER_CONFIRMATION="Awaiting Requester Confirmation",
    FACTORY_RESPONSE_REJECTED="Factory Response Rejected",
    FACTORY_RESPONSE_CHANGES_REQUESTED="Factory Response Changes Requested",
    FACTORY_REJECTED="Rejected by Factory", AWAITING_INTERNAL_RESUBMISSION="Awaiting Internal Resubmission",
    WAITING_FACTORY_RESPONSE="Waiting for Factory Response")


def current_status_statement(po_ids=None):
    ids = tuple(int(value) for value in po_ids) if po_ids is not None else None
    from SIERRA_HEALTHCARE.app.modules.procurement.operational_status import operational_progress_statement, fulfillment_status_expression
    progress = operational_progress_statement(ids).subquery('current_po_fulfillment')
    fulfillment = fulfillment_status_expression(progress)
    rows = confirmation_lines_statement(ids).subquery("current_status_line_quantities")
    quantities = select(rows.c.po_id,
        func.sum(case((rows.c.ordered > 0, 1), else_=0)).label("active_lines"),
        func.sum(case(((rows.c.ordered > 0) & rows.c.responded, 1), else_=0)).label("answered_lines"),
        func.sum(case(((rows.c.ordered > 0) & rows.c.responded & (rows.c.confirmed > 0), 1), else_=0)).label("positive_lines"),
        func.sum(case(((rows.c.ordered > 0) & ~rows.c.responded, 1), else_=0)).label("waiting_lines"),
        func.sum(case(((rows.c.ordered > 0) & rows.c.responded & (rows.c.shortfall > 0), 1), else_=0)).label("shortfall_lines"),
        func.sum(case((rows.c.ordered > 0, rows.c.additional), else_=0)).label("additional_confirmed_qty"))
    quantities = quantities.group_by(rows.c.po_id).subquery("current_status_response_totals")
    proposals = (select(FactoryQuantityProposal.purchase_order_id.label("po_id"),
        func.count(func.distinct(case((FactoryQuantityProposal.status == "PENDING", FactoryQuantityProposal.id), else_=None))).label("pending_proposals"),
        func.sum(case((FactoryQuantityProposal.status == "CHANGES_REQUESTED", 1), else_=0)).label("changes_requested"),
        func.sum(case((FactoryQuantityProposal.status == "REJECTED", 1), else_=0)).label("rejected_proposals"))
        .join(FactoryQuantityProposalLine, FactoryQuantityProposalLine.proposal_id == FactoryQuantityProposal.id)
        .where(FactoryQuantityProposalLine.is_current.is_(True)))
    if ids is not None: proposals = proposals.where(FactoryQuantityProposal.purchase_order_id.in_(ids))
    proposals = proposals.group_by(FactoryQuantityProposal.purchase_order_id).subquery("current_status_proposals")
    review = func.coalesce(FactoryOrderRequest.review_status, "NEW")
    active = func.coalesce(quantities.c.active_lines, 0)
    from ..procurement.factory_progress import Progress
    pending = func.coalesce(proposals.c.pending_proposals, 0) + case((
        Progress.pending.is_(True) & (Progress.issued_version == PurchaseOrder.issued_version) &
        (PurchaseOrder.issued_version == PurchaseOrder.document_version), 1), else_=0)
    pending_cancellation = (select(PurchaseOrderCancellationRequest.id)
        .where(PurchaseOrderCancellationRequest.purchase_order_id == PurchaseOrder.id,
               PurchaseOrderCancellationRequest.status == "PENDING")
        .correlate(PurchaseOrder).exists())
    # The terminal cancellation state and unresolved required actions take
    # precedence over older supplier/dispatch labels. Partial cancellation is
    # represented by active quantities; it never invents a supplier shortfall.
    local = case(
        (PurchaseOrder.status == "CANCELLED", "CANCELLED"),
        ((PurchaseOrder.issued_version > 0) & (active == 0), "CANCELLED"),
        (pending_cancellation | (PurchaseOrder.status == "CANCELLATION_REQUESTED"), "CANCELLATION_REQUESTED"),
        (review == "EDIT_REQUESTED", "RETURNED_FOR_EDIT"),
        (review == "REJECTED", "FACTORY_REJECTED"),
        (pending > 0, "AWAITING_REQUESTER_CONFIRMATION"),
        ((PurchaseOrder.document_version > PurchaseOrder.issued_version) & (PurchaseOrder.issued_version > 0), "AWAITING_INTERNAL_RESUBMISSION"),
        (PurchaseOrder.issued_version == 0, PurchaseOrder.status),
        (func.coalesce(proposals.c.changes_requested, 0) > 0, "FACTORY_RESPONSE_CHANGES_REQUESTED"),
        (func.coalesce(proposals.c.rejected_proposals, 0) > 0, "FACTORY_RESPONSE_REJECTED"),
        (review.in_(("NEW", "RECONFIRMATION")), "AWAITING_FACTORY_REVIEW"),
        (fulfillment.is_not(None), fulfillment),
        (func.coalesce(quantities.c.answered_lines, 0) == 0, "WAITING_FACTORY_RESPONSE"),
        ((func.coalesce(quantities.c.waiting_lines, 0) > 0) & (func.coalesce(quantities.c.positive_lines, 0) > 0), "SUPPLIER_PARTIALLY_CONFIRMED"),
        (func.coalesce(quantities.c.waiting_lines, 0) > 0, "WAITING_FACTORY_RESPONSE"),
        (func.coalesce(quantities.c.positive_lines, 0) == 0, "SUPPLIER_NOT_CONFIRMED"),
        else_="SUPPLIER_CONFIRMED")
    international = case(
        (PurchaseOrder.status == 'CANCELLED', 'CANCELLED'),
        ((PurchaseOrder.issued_version > 0) & (active == 0), 'CANCELLED'),
        (pending_cancellation | (PurchaseOrder.status == 'CANCELLATION_REQUESTED'), 'CANCELLATION_REQUESTED'),
        (fulfillment.is_not(None), fulfillment),
        (PurchaseOrder.status.in_(('DRAFT', 'EMAIL_FAILED')) & (PurchaseOrder.issued_version == 0), PurchaseOrder.status),
        (func.coalesce(quantities.c.answered_lines, 0) == 0, 'WAITING_SUPPLIER_REVIEW'),
        ((func.coalesce(quantities.c.waiting_lines, 0) > 0) & (func.coalesce(quantities.c.positive_lines, 0) > 0), 'SUPPLIER_PARTIALLY_CONFIRMED'),
        (func.coalesce(quantities.c.waiting_lines, 0) > 0, 'WAITING_SUPPLIER_REVIEW'),
        (func.coalesce(quantities.c.positive_lines, 0) == 0, 'SUPPLIER_NOT_CONFIRMED'),
        (func.coalesce(quantities.c.shortfall_lines, 0) > 0, 'SUPPLIER_SHORTFALL'),
        else_='SUPPLIER_CONFIRMED')
    code = case((sierra_supplier_condition(Supplier.name), local), else_=international)
    label = case(CURRENT_STATUS_LABELS, value=code, else_=func.initcap(func.replace(code, "_", " ")))
    label = case((sierra_supplier_condition(Supplier.name) & (code == "SUPPLIER_CONFIRMED") &
        (func.coalesce(quantities.c.additional_confirmed_qty, 0) > 0), "Confirmed — Above Ordered Quantity"), else_=label)
    stmt = (select(PurchaseOrder.id.label("po_id"), code.label("status"), label.label("status_label"),
        review.label("review_status"), pending.label("pending_proposals"), active.label("active_lines"))
        .select_from(PurchaseOrder).join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .outerjoin(FactoryOrderRequest, FactoryOrderRequest.purchase_order_id == PurchaseOrder.id)
        .outerjoin(progress, progress.c.po_id == PurchaseOrder.id)
        .outerjoin(quantities, quantities.c.po_id == PurchaseOrder.id)
        .outerjoin(Progress, Progress.po_id == PurchaseOrder.id)
        .outerjoin(proposals, proposals.c.po_id == PurchaseOrder.id))
    if ids is not None: stmt = stmt.where(PurchaseOrder.id.in_(ids))
    return stmt


def current_po_statuses(po_ids):
    ids = tuple(int(value) for value in po_ids)
    if not ids: return {}
    return {int(row["po_id"]): dict(row) for row in db.session.execute(current_status_statement(ids)).mappings()}


def current_po_status(po):
    return current_po_statuses((po.id,)).get(int(po.id),
        {"po_id": int(po.id), "status": po.status, "status_label": po.status_label, "pending_proposals": 0})


def filter_current_po_status(statement, status):
    projection = current_status_statement().subquery("filtered_current_po_status")
    return statement.join(projection, projection.c.po_id == PurchaseOrder.id).where(projection.c.status == str(status))
