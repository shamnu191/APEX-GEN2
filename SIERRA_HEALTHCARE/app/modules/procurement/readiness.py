"""Compatibility reads for normalized Ready staging; historical events stay intact."""
from __future__ import annotations
from sqlalchemy import case, func, select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderReadyEvent, PurchaseOrderDispatch, PurchaseOrderDispatchLine

def available_ready_quantity(total_ready: int, post_cutover_dispatched: int, effective_remaining: int) -> int:
    """New dispatch capacity; old shipments never consume the new ready ledger."""
    return min(max(0, int(effective_remaining)),
               max(0, int(total_ready) - int(post_cutover_dispatched)))

def ready_states(line_ids):
    """Compatibility read projection of the normalized queue, never the old ledger.

    Revision126 preserves original events and copies their outstanding balance
    once. Counting those events again here would duplicate staging authority.
    """
    from .ready_queries import ready_line_balances, active_ready_by_po_line
    keys=tuple(sorted({int(key) for key in line_ids}))
    if not keys: return {}
    rows=ready_line_balances(po_line_ids=keys).subquery('ready_compatibility_lines')
    totals={int(row.line_id):row for row in db.session.execute(select(rows.c.line_id,
        func.sum(rows.c.staged_qty).label('staged'),func.sum(rows.c.released_qty).label('released'),
        func.sum(rows.c.dispatched_qty).label('consumed')).group_by(rows.c.line_id))}
    active={int(row.line_id):int(row.active_ready_qty) for row in db.session.execute(select(active_ready_by_po_line(keys)))}
    dispatched={int(line_id):int(qty) for line_id,qty in db.session.execute(select(
        PurchaseOrderDispatchLine.purchase_order_line_id,func.sum(PurchaseOrderDispatchLine.dispatched_qty))
        .join(PurchaseOrderDispatch,PurchaseOrderDispatch.id==PurchaseOrderDispatchLine.dispatch_id)
        .where(PurchaseOrderDispatchLine.purchase_order_line_id.in_(keys),PurchaseOrderDispatch.is_active.is_(True))
        .group_by(PurchaseOrderDispatchLine.purchase_order_line_id))}
    result={}
    for key in keys:
        row=totals.get(key)
        result[key]={'has_ready_record':row is not None,'ready_qty':int(row.staged-row.released) if row else 0,
            'legacy_dispatched_baseline':0,'already_dispatched_qty':dispatched.get(key,0),
            'ready_consumed_qty':int(row.consumed) if row else 0,'ready_for_dispatch':active.get(key,0)}
    return result

def dispatch_ready_limit(line_id, *, effective_remaining):
    state = ready_states([line_id])[int(line_id)]
    return min(int(state["ready_for_dispatch"]), max(0,int(effective_remaining)))

def validate_dispatch_readiness(line_id, requested_qty, *, effective_remaining):
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    limit = dispatch_ready_limit(line_id, effective_remaining=effective_remaining)
    if int(requested_qty) > limit:
        raise ProcurementValidationError(
            f"Ready for Dispatch is required before Dispatch. Available Ready: {limit:,} pcs. "
            "Open the Purchase Order and update Ready for Dispatch quantity."
        )
    return limit
