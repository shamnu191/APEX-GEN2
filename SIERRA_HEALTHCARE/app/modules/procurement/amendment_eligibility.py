"""Read-only, line-identity eligibility for adding a previously cancelled Item.

The same SQL projection drives lookup and the locked amendment writer. A parent
status alone is never evidence of full cancellation; physical commitments and
unreleased Ready entries continue to block a conflicting re-addition.
"""
from sqlalchemy import and_, func, select
from SIERRA_HEALTHCARE.app.extensions import db
from .models import PurchaseOrderLine, PurchaseOrderCancellationAction, APPROVED_CANCELLATION_ACTIONS
from .receiving_balance import commitment_totals_by_po_line
from .ready_queries import raw_ready_by_po_line


def historical_line_state(po_id):
    ids = select(PurchaseOrderLine.id).where(PurchaseOrderLine.purchase_order_id == po_id)
    cancelled = (select(PurchaseOrderCancellationAction.purchase_order_line_id.label('line_id'),
        func.sum(PurchaseOrderCancellationAction.approved_cancel_qty).label('quantity'))
        .where(PurchaseOrderCancellationAction.purchase_order_id == po_id,
            PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)))
        .group_by(PurchaseOrderCancellationAction.purchase_order_line_id).subquery('amend_cancelled'))
    committed = commitment_totals_by_po_line(ids, (po_id,), cte_prefix='amend_readd_')
    ready = raw_ready_by_po_line(ids)
    safe = and_(func.coalesce(cancelled.c.quantity, 0) == PurchaseOrderLine.ordered_qty,
        func.coalesce(committed.c.committed, 0) == 0,
        func.coalesce(ready.c.raw_ready_qty, 0) == 0)
    return (select(PurchaseOrderLine.id.label('line_id'), PurchaseOrderLine.item_id,
        PurchaseOrderLine.line_number, safe.label('safe_readd'))
        .outerjoin(cancelled, cancelled.c.line_id == PurchaseOrderLine.id)
        .outerjoin(committed, committed.c.line_id == PurchaseOrderLine.id)
        .outerjoin(ready, ready.c.line_id == PurchaseOrderLine.id)
        .where(PurchaseOrderLine.purchase_order_id == po_id))


def blocked_item_ids(po_id):
    rows = historical_line_state(po_id).subquery('amend_previous_lines')
    return select(rows.c.item_id).where(~rows.c.safe_readd).distinct()


def fully_cancelled_without_obligations(po_id):
    rows = list(db.session.execute(historical_line_state(po_id)))
    return bool(rows) and all(row.safe_readd for row in rows)
