"""Canonical confirmation read projections; page-batched and SQL-filterable."""
from sqlalchemy import select, func, case, exists
from SIERRA_LIFE.app.extensions import db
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


def waiting_confirmation_exists():
    rows=confirmation_lines_statement().subquery("waiting_supplier_line")
    return exists(select(1).select_from(rows).where(rows.c.po_id==PurchaseOrder.id,rows.c.waiting>0))

def shortfall_confirmation_exists():
    rows=confirmation_lines_statement().subquery("shortfall_supplier_line")
    return exists(select(1).select_from(rows).where(rows.c.po_id==PurchaseOrder.id,rows.c.shortfall>0))

def confirmation_summary_statement(po_ids):
    rows=confirmation_lines_statement(po_ids).subquery("confirmation_lines")
    return select(rows.c.po_id,
        func.sum(case(((rows.c.ordered>0)&rows.c.responded&(rows.c.confirmed>=rows.c.ordered),1),else_=0)).label("confirmed_lines"),
        func.sum(case(((rows.c.ordered>0)&rows.c.responded&(rows.c.shortfall>0),1),else_=0)).label("shortfall_lines"),
        func.sum(case(((rows.c.ordered>0)&~rows.c.responded,1),else_=0)).label("waiting_lines"),
        func.sum(case((rows.c.ordered==0,1),else_=0)).label("inactive_lines")).group_by(rows.c.po_id)

def confirmation_summary_map(po_ids):
    ids=tuple(po_ids)
    if not ids:return {}
    result={}
    for row in db.session.execute(confirmation_summary_statement(ids)):
        values={key:int(getattr(row,key) or 0) for key in ("confirmed_lines","shortfall_lines","waiting_lines","inactive_lines")}
        active=values["confirmed_lines"]+values["shortfall_lines"]+values["waiting_lines"]
        answered=values["confirmed_lines"]+values["shortfall_lines"]
        code="INACTIVE" if not active else "WAITING" if not answered else "PARTIALLY_CONFIRMED" if values["waiting_lines"] else "SHORTFALL" if values["shortfall_lines"] else "CONFIRMED"
        values.update(status=code,status_label=STATUS_LABELS[code],active_lines=active,answered_lines=answered)
        result[int(row.po_id)]=values
    return result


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
    from SIERRA_LIFE.app.core.workflow_actionability import filter_workflow_status
    if status not in PRE_RESPONSE_STATES:
        return filter_workflow_status(stmt,"purchase_orders",PurchaseOrder.status,status)
    summary=confirmation_summary_statement(None).subquery("filtered_response_summary")
    return stmt.outerjoin(summary,summary.c.po_id==PurchaseOrder.id).where(response_status_projection(summary)==status)
