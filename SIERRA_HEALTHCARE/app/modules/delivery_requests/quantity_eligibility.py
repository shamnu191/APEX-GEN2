"""Live preparation limits, separate from the financial Sales PO balance."""
from collections import defaultdict
from dataclasses import dataclass
from types import SimpleNamespace
from sqlalchemy import select, func, exists, case
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from .models import (DeliveryRequest as R, DeliveryRequestLine as L, DeliveryRequestOffer as Offer,
    DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_PENDING_WAREHOUSE,
    DELIVERY_REQUEST_REVISION, DELIVERY_REQUEST_RETURNED, DELIVERY_REQUEST_TERMINAL_STATUSES,
    DELIVERY_REQUEST_ACCEPTED, REQUEST_TYPE_CELIAC, active_offer_header_predicate, rollout_stage)


def pending_celiac_by_entry(line_ids, *, exclude_request_id=None):
    """Pending, unoffered demand on these PO lines. Call after the PO write locks.

    An offer with a live reservation is covered by canonical hold totals instead.
    Once a proposal has been sent, its actual coverage replaces the requested
    quantity. Bookings, invoice overlap and delivery already come from tracking.
    Never charge a delivery against an already invoiced note to its PO again.
    """
    if not line_ids:
        return {}
    pending_states = (DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED,
                      DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_REVISION)
    active_offer = exists(select(Offer.id).where(Offer.delivery_request_id == R.id,
        Offer.workflow_cycle == R.workflow_cycle, active_offer_header_predicate()))
    conditions = [
        L.operations_entry_id.in_(line_ids), R.request_type == REQUEST_TYPE_CELIAC,
        L.status.notin_(tuple(DELIVERY_REQUEST_TERMINAL_STATUSES | {DELIVERY_REQUEST_ACCEPTED})),
        R.status.in_(pending_states), ~active_offer]
    if exclude_request_id:
        conditions.append(R.id != int(exclude_request_id))
    if rollout_stage() != 'bridge':
        conditions.append(R.celiac_note_id.is_(None))
    # Aggregate ordinary requests in SQL. Only reopened cycles need original
    # line identities to subtract earlier deliveries and linked invoice credit.
    parent = case((R.workflow_cycle > 1, R.id))
    detail = case((R.workflow_cycle > 1, L.id))
    stmt = (select(L.operations_entry_id, parent, R.workflow_cycle, detail, func.sum(L.requested_qty))
            .join(R, R.id == L.delivery_request_id).where(*conditions)
            .group_by(L.operations_entry_id, parent, R.workflow_cycle, detail))
    from .request_quantities import prior_delivered_quantities
    from .reopening_connections import reopening_invoice_credit
    totals, reopened = defaultdict(int), {}
    for entry, request_id, cycle, request_line, qty in db.session.execute(stmt):
        if request_id is not None:
            if request_id not in reopened:
                parent_row = SimpleNamespace(id=request_id, workflow_cycle=cycle, is_private=False)
                reopened[request_id] = (prior_delivered_quantities(parent_row), reopening_invoice_credit(parent_row))
            delivered, credit = reopened[request_id]
            qty = max(0, qty - delivered.get(request_line, 0) - credit.get(request_line, 0))
        totals[entry] += int(qty)
    return dict(totals)


@dataclass(frozen=True)
class DeliveryPreparationQuantity:
    canonical: object
    delivery_note_committed_qty: int
    pending_celiac_qty: int = 0

    @property
    def canonical_bookable_qty(self):
        return int(self.canonical.bookable_qty)

    @property
    def bookable_qty(self):
        return self.canonical_bookable_qty - int(self.delivery_note_committed_qty) - self.pending_celiac_qty

    def __getattr__(self,name):
        return getattr(self.canonical,name)


def preparation_quantity_snapshots_by_line_ids(line_ids, *, celiac_request_id=None, **kwargs):
    identities = sorted({int(value) for value in line_ids})
    canonical = tracking_quantity_snapshots_by_line_ids(identities, **kwargs)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import additional_note_delivery_commitments_by_line_ids
    committed = additional_note_delivery_commitments_by_line_ids(identities)
    pending = (pending_celiac_by_entry(identities, exclude_request_id=celiac_request_id)
               if celiac_request_id is not None else {})
    return {identity: DeliveryPreparationQuantity(snapshot, max(0, int(committed.get(identity, 0))), pending.get(identity, 0))
            for identity, snapshot in canonical.items()}
