"""Centralized pre-dispatch readiness (never an Inventory/Shipment status).

No retroactive ready rows. First explicit ready event records already-dispatched
quantity as a fixed baseline. New dispatch consumption is active dispatch minus
that baseline. The PO line row serializes all readiness/dispatch mutations.
"""
from __future__ import annotations
from sqlalchemy import case, func, select
from app.extensions import db
from app.modules.procurement.models import PurchaseOrderReadyEvent, PurchaseOrderDispatch, PurchaseOrderDispatchLine

def available_ready_quantity(total_ready: int, post_cutover_dispatched: int, effective_remaining: int) -> int:
    """New dispatch capacity; old shipments never consume the new ready ledger."""
    return min(max(0, int(effective_remaining)),
               max(0, int(total_ready) - int(post_cutover_dispatched)))

def ready_states(line_ids):
    keys = sorted({int(k) for k in line_ids})
    if not keys: return {}
    ready_rollup = (select(PurchaseOrderReadyEvent.purchase_order_line_id.label("line_id"),
                          func.sum(PurchaseOrderReadyEvent.ready_qty_delta).label("total"),
                          func.max(PurchaseOrderReadyEvent.legacy_dispatched_baseline).label("baseline"),
                          func.min(PurchaseOrderReadyEvent.created_at).label("cutover_at"))
                    .where(PurchaseOrderReadyEvent.purchase_order_line_id.in_(keys))
                    .group_by(PurchaseOrderReadyEvent.purchase_order_line_id)).subquery()
    totals = {int(k): (int(q or 0), int(b or 0)) for k, q, b in db.session.execute(
        select(ready_rollup.c.line_id, ready_rollup.c.total, ready_rollup.c.baseline)).all()}
    dispatch_rows = list(db.session.execute(
        select(PurchaseOrderDispatchLine.purchase_order_line_id,
               func.sum(PurchaseOrderDispatchLine.dispatched_qty),
               func.sum(case((PurchaseOrderDispatchLine.created_at >= ready_rollup.c.cutover_at,
                                   PurchaseOrderDispatchLine.dispatched_qty), else_=0)))
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .outerjoin(ready_rollup, ready_rollup.c.line_id == PurchaseOrderDispatchLine.purchase_order_line_id)
        .where(PurchaseOrderDispatchLine.purchase_order_line_id.in_(keys), PurchaseOrderDispatch.is_active.is_(True))
        .group_by(PurchaseOrderDispatchLine.purchase_order_line_id)).all())
    dispatched = {int(k): int(q or 0) for k, q, new in dispatch_rows}
    post_ready = {int(k): int(new or 0) for k, q, new in dispatch_rows}
    output = {}
    for k in keys:
        has_events = k in totals
        total, baseline = totals.get(k, (0, 0))
        dispatched_total = dispatched.get(k, 0)
        post_ready_dispatched = post_ready.get(k, 0)
        output[k] = {
            "has_ready_record": has_events, "ready_qty": total,
            "legacy_dispatched_baseline": baseline, "already_dispatched_qty": dispatched_total,
            "ready_consumed_qty": post_ready_dispatched,
            "ready_for_dispatch": max(0, total - post_ready_dispatched),
        }
    return output

def dispatch_ready_limit(line_id, *, effective_remaining):
    state = ready_states([line_id])[int(line_id)]
    return available_ready_quantity(state["ready_qty"], state["ready_consumed_qty"], effective_remaining)

def validate_dispatch_readiness(line_id, requested_qty, *, effective_remaining):
    from app.modules.procurement.services import ProcurementValidationError
    limit = dispatch_ready_limit(line_id, effective_remaining=effective_remaining)
    if int(requested_qty) > limit:
        raise ProcurementValidationError(
            f"Ready for Dispatch is required before Dispatch. Available Ready: {limit:,} pcs. "
            "Open the Purchase Order and update Ready for Dispatch quantity."
        )
    return limit
