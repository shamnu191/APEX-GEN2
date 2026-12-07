"""Canonical confirmation read projections; page-batched and SQL-filterable."""
from sqlalchemy import select, func, case, exists, and_, or_
from SIERRA_HEALTHCARE.app.extensions import db
from .models import PurchaseOrder, PurchaseOrderLine, PurchaseOrderCancellationAction, SupplierResponse, SupplierResponseLine, APPROVED_CANCELLATION_ACTIONS
from .confirmation_rules import STATUS_LABELS

def confirmation_lines_statement(po_ids=None, *, parent_id=None):
    ids=tuple(sorted({int(value) for value in po_ids})) if po_ids is not None else None
    cancelled=select(PurchaseOrderCancellationAction.purchase_order_line_id.label("line_id"),
        func.sum(PurchaseOrderCancellationAction.approved_cancel_qty).label("cancelled")).where(
        PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
        PurchaseOrderCancellationAction.purchase_order_line_id.is_not(None))
    if ids is not None:cancelled=cancelled.where(PurchaseOrderCancellationAction.purchase_order_id.in_(ids))
    if parent_id is not None:
        # Indexed per-line existence probes for parent-list eligibility. The
        # same approved cancellation rows and quantity expression remain canonical.
        cancelled_value = (select(func.coalesce(func.sum(PurchaseOrderCancellationAction.approved_cancel_qty), 0))
            .where(PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
                   PurchaseOrderCancellationAction.purchase_order_line_id == PurchaseOrderLine.id)
            .correlate(PurchaseOrderLine).scalar_subquery())
        cancelled = None
    else:
        cancelled=cancelled.group_by(PurchaseOrderCancellationAction.purchase_order_line_id).subquery()
        cancelled_value = func.coalesce(cancelled.c.cancelled, 0)
    active=func.greatest(0,PurchaseOrderLine.ordered_qty-cancelled_value)
    confirmed=func.coalesce(SupplierResponseLine.approved_qty,0)
    responded=func.coalesce(SupplierResponseLine.response_recorded,False)
    stmt=select(PurchaseOrderLine.purchase_order_id.label("po_id"),PurchaseOrderLine.id.label("line_id"),
        active.label("ordered"),confirmed.label("confirmed"),responded.label("responded"),
        case((responded,func.greatest(0,active-confirmed)),else_=0).label("shortfall"),
        case((responded,func.greatest(0,confirmed-active)),else_=0).label("additional"),
        case((responded,0),else_=active).label("waiting")).select_from(PurchaseOrderLine)
    if cancelled is not None:
        stmt = stmt.outerjoin(cancelled, cancelled.c.line_id == PurchaseOrderLine.id)
    stmt = stmt.outerjoin(SupplierResponse,SupplierResponse.purchase_order_id==PurchaseOrderLine.purchase_order_id).outerjoin(
        SupplierResponseLine,(SupplierResponseLine.purchase_order_line_id==PurchaseOrderLine.id)&(SupplierResponseLine.supplier_response_id==SupplierResponse.id))
    if ids is not None:stmt=stmt.where(PurchaseOrderLine.purchase_order_id.in_(ids))
    if parent_id is not None:
        stmt = stmt.where(PurchaseOrderLine.purchase_order_id == parent_id).correlate(PurchaseOrder)
    return stmt

STAGE_LABELS = dict(STATUS_LABELS, AWAITING_REQUESTER_APPROVAL="Awaiting Purchaser Decision",
    REVISION_REQUIRED="Supplier Revision Required", UNABLE_TO_SUPPLY="Unable to Supply")


def confirmation_stage_lines_statement(po_ids=None):
    """Line stage, without treating a proposed Factory change as an accepted answer.

    The original SupplierResponseLine balance remains the accepted ledger. The
    current proposal is a separate required decision, keyed by the canonical
    line ID. Its unique current-line index prevents multiplied rows/counts.
    """
    po_ids = tuple(int(value) for value in po_ids) if po_ids is not None else None
    from SIERRA_HEALTHCARE.app.modules.factory.proposal_models import FactoryQuantityProposal, FactoryQuantityProposalLine
    rows = confirmation_lines_statement(po_ids).subquery("supplier_stage_answers")
    proposals = (select(FactoryQuantityProposalLine.purchase_order_line_id.label("line_id"),
        FactoryQuantityProposal.status.label("proposal_status"))
        .join(FactoryQuantityProposal, FactoryQuantityProposal.id == FactoryQuantityProposalLine.proposal_id)
        .where(FactoryQuantityProposalLine.is_current.is_(True)))
    if po_ids is not None:
        proposals = proposals.where(FactoryQuantityProposalLine.purchase_order_id.in_(tuple(po_ids)))
    proposals = proposals.subquery("supplier_stage_proposals")
    active = rows.c.ordered > 0
    buyer = and_(active, func.coalesce(proposals.c.proposal_status == "PENDING", False))
    revision = and_(active, func.coalesce(proposals.c.proposal_status.in_(("REJECTED", "CHANGES_REQUESTED")), False))
    unresolved = and_(active, or_(~rows.c.responded, buyer, revision))
    final = and_(active, rows.c.responded, ~buyer, ~revision)
    accepted = and_(final, rows.c.confirmed > 0)
    code = case((~active, "INACTIVE"), (buyer, "AWAITING_REQUESTER_APPROVAL"),
        (revision, "REVISION_REQUIRED"), (~rows.c.responded, "WAITING"),
        (rows.c.confirmed == 0, "UNABLE_TO_SUPPLY"), (rows.c.shortfall > 0, "SHORTFALL"), else_="CONFIRMED")
    return (select(rows, proposals.c.proposal_status, buyer.label("awaiting_requester"),
        revision.label("revision_required"), unresolved.label("unresolved"),
        final.label("final_response"), accepted.label("accepted"), code.label("stage_status"))
        .outerjoin(proposals, proposals.c.line_id == rows.c.line_id))


def waiting_confirmation_exists():
    rows=confirmation_stage_lines_statement().subquery("waiting_supplier_line")
    return exists(select(1).select_from(rows).where(rows.c.po_id==PurchaseOrder.id,rows.c.unresolved.is_(True)))

def shortfall_confirmation_exists():
    rows=confirmation_lines_statement().subquery("shortfall_supplier_line")
    return exists(select(1).select_from(rows).where(rows.c.po_id==PurchaseOrder.id,rows.c.shortfall>0))

def confirmation_summary_statement(po_ids):
    rows=confirmation_stage_lines_statement(po_ids).subquery("confirmation_lines")
    return select(rows.c.po_id,
        func.sum(case((rows.c.final_response&(rows.c.confirmed>=rows.c.ordered),1),else_=0)).label("confirmed_lines"),
        func.sum(case((rows.c.final_response&(rows.c.shortfall>0),1),else_=0)).label("shortfall_lines"),
        func.sum(case(((rows.c.ordered>0)&~rows.c.responded&~rows.c.awaiting_requester&~rows.c.revision_required,1),else_=0)).label("waiting_lines"),
        func.sum(case((rows.c.accepted,1),else_=0)).label("accepted_lines"),
        func.sum(case((rows.c.final_response&(rows.c.confirmed==0),1),else_=0)).label("zero_response_lines"),
        func.sum(case((rows.c.awaiting_requester,1),else_=0)).label("awaiting_requester_lines"),
        func.sum(case((rows.c.revision_required,1),else_=0)).label("revision_required_lines"),
        func.sum(case((rows.c.unresolved,1),else_=0)).label("unresolved_lines"),
        func.sum(case((rows.c.ordered==0,1),else_=0)).label("inactive_lines")).group_by(rows.c.po_id)

def confirmation_summary_map(po_ids):
    ids=tuple(po_ids)
    if not ids:return {}
    result={}
    for row in db.session.execute(confirmation_summary_statement(ids)):
        values={key:int(getattr(row,key) or 0) for key in ("confirmed_lines","shortfall_lines","waiting_lines","inactive_lines",
            "accepted_lines","zero_response_lines","awaiting_requester_lines","revision_required_lines","unresolved_lines")}
        active=values["confirmed_lines"]+values["shortfall_lines"]+values["unresolved_lines"]
        answered=values["confirmed_lines"]+values["shortfall_lines"]
        code=("INACTIVE" if not active else "AWAITING_REQUESTER_APPROVAL" if values["awaiting_requester_lines"]
            else "PARTIALLY_CONFIRMED" if values["unresolved_lines"] and values["accepted_lines"]
            else "REVISION_REQUIRED" if values["revision_required_lines"] else "WAITING" if values["unresolved_lines"]
            else "UNABLE_TO_SUPPLY" if not values["accepted_lines"] else "SHORTFALL" if values["shortfall_lines"] else "CONFIRMED")
        values.update(status=code,status_label=STAGE_LABELS[code],active_lines=active,answered_lines=answered,
            fully_confirmed_lines=values["confirmed_lines"], total_lines=active+values["inactive_lines"])
        result[int(row.po_id)]=values
    return result


def filter_confirmation_stage(stmt, status):
    """Filter once per canonical parent, with no one-to-many join duplication."""
    aliases={"SUPPLIER_PARTIALLY_CONFIRMED":"PARTIALLY_CONFIRMED", "SUPPLIER_CONFIRMED":"CONFIRMED",
        "WAITING_SUPPLIER_REVIEW":"WAITING", "SUPPLIER_SHORTFALL":"SHORTFALL",
        "AWAITING_REQUESTER_CONFIRMATION":"AWAITING_REQUESTER_APPROVAL"}
    status=aliases.get(str(status or "").upper(), str(status or "").upper())
    if status in ("", "ALL"):
        return stmt
    summary=confirmation_summary_statement(None).subquery("supplier_stage_filter")
    conditions={
        "WAITING": (summary.c.waiting_lines>0)&(summary.c.accepted_lines==0)&(summary.c.awaiting_requester_lines==0),
        "PARTIALLY_CONFIRMED": (summary.c.accepted_lines>0)&(summary.c.unresolved_lines>0),
        "AWAITING_REQUESTER_APPROVAL": summary.c.awaiting_requester_lines>0,
        "REVISION_REQUIRED": summary.c.revision_required_lines>0,
        "CONFIRMED": (summary.c.accepted_lines>0)&(summary.c.unresolved_lines==0)&(summary.c.shortfall_lines==0),
        "SHORTFALL": summary.c.shortfall_lines>0,
        "UNABLE_TO_SUPPLY": (summary.c.zero_response_lines>0)&(summary.c.accepted_lines==0)&(summary.c.unresolved_lines==0),
    }
    if status not in conditions:
        return stmt
    return stmt.where(exists(select(1).select_from(summary).where(summary.c.po_id==PurchaseOrder.id,conditions[status])))


def accepted_confirmed_summary_statement(po_ids=None):
    """Actual accepted supplier answers; an unanswered PO is NULL, not zero.

    Factory proposals are stored separately until requester approval applies
    them to these canonical response rows. No Ordered-Quantity cap is applied to the
    displayed response, and this read never changes dispatch authority.
    """
    rows = confirmation_lines_statement(po_ids).subquery('accepted_confirmed_answers')
    answered = func.sum(case((rows.c.responded, 1), else_=0))
    quantity = func.sum(case((rows.c.responded, rows.c.confirmed), else_=0))
    return select(rows.c.po_id, answered.label('responded_lines'),
        quantity.label('confirmed_qty'),
        case((answered > 0, quantity), else_=None).label('display_confirmed_qty')
    ).group_by(rows.c.po_id)


PRE_RESPONSE_STATES=("OPEN","WAITING_SUPPLIER_REVIEW","SUPPLIER_CONFIRMED","SUPPLIER_PARTIALLY_CONFIRMED","SUPPLIER_NOT_CONFIRMED","SUPPLIER_SHORTFALL")
def response_status_projection(summary):
    """Current response classification without rewriting historical PO statuses."""
    exists_response=exists(select(1).select_from(SupplierResponse).where(SupplierResponse.purchase_order_id==PurchaseOrder.id).correlate(PurchaseOrder))
    answered=func.coalesce(summary.c.confirmed_lines,0)+func.coalesce(summary.c.shortfall_lines,0)
    derived=case((answered==0,"WAITING_SUPPLIER_REVIEW"),(summary.c.waiting_lines>0,"SUPPLIER_PARTIALLY_CONFIRMED"),(summary.c.shortfall_lines>0,"SUPPLIER_SHORTFALL"),else_="SUPPLIER_CONFIRMED")
    return case((PurchaseOrder.status.in_(PRE_RESPONSE_STATES)&exists_response,derived),else_=PurchaseOrder.status)

def filter_response_status(stmt,status):
    from SIERRA_HEALTHCARE.app.core.workflow_actionability import filter_workflow_status
    if status not in PRE_RESPONSE_STATES:
        return filter_workflow_status(stmt,"purchase_orders",PurchaseOrder.status,status)
    summary=confirmation_summary_statement(None).subquery("filtered_response_summary")
    return stmt.outerjoin(summary,summary.c.po_id==PurchaseOrder.id).where(response_status_projection(summary)==status)
