"""Read-only provenance for validated original-unit coverage declarations.

Physical replacement quantities never establish a conversion ratio. New shared
proposals explicitly record each original's covered quantity through existing
group relationships. Older equivalence history retains its original meaning.
"""
from __future__ import annotations

from flask import g, has_request_context
from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.models import AuditEvent
from SIERRA_HEALTHCARE.app.extensions import db


DECLARED_GROUP_REMARKS = (
    "Validated declared coverage is recorded for each original request line. "
    "Selected physical stock belongs to this shared proposal; no item-to-item conversion ratio is implied."
)


def group_coverage_is_declared(group, members, requested_by_id, visible_ids):
    """Verify persisted original/offer/physical relationships, without SQL."""
    if (group is None or group.mapping_mode != "COLLECTIVE"
            or group.equivalence_remarks != DECLARED_GROUP_REMARKS):
        return False
    originals = list(group.originals)
    required = {int(value.request_line_id): int(value.qty_to_satisfy) for value in originals}
    decisions = {int(value.delivery_request_line_id): value for value in members}
    if (not required or len(required) != len(originals) or set(required) != set(decisions)
            or not set(required) <= set(visible_ids) or not set(required) <= set(requested_by_id)):
        return False
    owner_id = int(group.allocation_owner_request_line_id or 0)
    if owner_id != min(required):
        return False
    owner = decisions[owner_id]
    for rid, covered in required.items():
        original, decision = requested_by_id[rid], decisions[rid]
        entry = original.operations_entry
        if (not 0 < covered <= int(original.requested_qty) or not decision.is_stock_proposed
                or int(decision.original_qty_consumed or 0) != covered
                or int(decision.offer_id) != int(group.offer_id)
                or int(decision.replacement_group_id or 0) != int(group.id)
                or entry is None or int(entry.operations_order_id) != int(group.operations_order_id)):
            return False
        if rid == owner_id:
            if decision.fulfillment_owner_line_id is not None or int(decision.actual_fulfillment_qty or 0) <= 0:
                return False
        elif decision.fulfillment_owner_line_id != owner.id or int(decision.actual_fulfillment_qty or 0) != 0:
            return False
    recorded = {int(value.item_id): int(value.quantity) for value in group.items}
    physical = {int(value["item_id"]): int(value["quantity"]) for value in owner.fulfillment_groups}
    return bool(recorded and recorded == physical and all(value > 0 for value in recorded.values())
        and sum(recorded.values()) == int(owner.actual_fulfillment_qty)
        and sum(int(value.allocated_qty) for value in owner.allocation_lines) == int(owner.actual_fulfillment_qty))


def private_coverage_is_declared(offer):
    """One indexed provenance read per response; survives actual delivery.

    The audit is display provenance only. Stock authority remains the existing
    offer allocations and fulfillment service. The releaseable delivery marker
    is deliberately not used to reinterpret a historical quantity after delivery.
    """
    if offer is None or not offer.delivery_request.is_private:
        return False
    identity = (int(offer.id), int(offer.version))
    cache = getattr(g, "warehouse_declared_coverage", {}) if has_request_context() else {}
    if identity not in cache:
        cache[identity] = db.session.scalar(select(AuditEvent.id).where(
            AuditEvent.module == "delivery_requests", AuditEvent.entity_type == "delivery_request",
            AuditEvent.entity_id == int(offer.delivery_request_id),
            AuditEvent.action == "warehouse_preparation_submitted",
            AuditEvent.event_metadata["offer_id"].astext == str(offer.id),
        ).order_by(AuditEvent.id.desc()).limit(1)) is not None
        if has_request_context():
            g.warehouse_declared_coverage = cache
    return bool(cache[identity])
