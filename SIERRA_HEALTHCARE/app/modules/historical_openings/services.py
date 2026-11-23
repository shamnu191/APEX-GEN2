from __future__ import annotations
from dataclasses import dataclass
from sqlalchemy import select, func
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine, INVOICE_STATUS_ACTIVE
from .models import HistoricalOpening, OpeningInvoiceMatch, OpeningCorrection
from .rules import OpeningValidationError, historical_quantity, quantity


@dataclass(frozen=True)
class OpeningState:
    opening: HistoricalOpening
    active_matched_qty: int

    @property
    def unmatched_qty(self):
        return int(self.opening.historical_invoiced_qty) - self.active_matched_qty


def require_admin(actor):
    # Do not elevate ordinary Staff merely because they can upload Orders/Invoices.
    if not getattr(actor, 'is_admin', False) or not getattr(actor, 'is_active', False):
        raise OpeningValidationError('An active Admin must authorize historical reconciliation or opening correction.')


def require_reason(value):
    reason = str(value or '').strip()
    if len(reason) < 5 or len(reason) > 2000:
        raise OpeningValidationError('Provide an audit reason of 5–2,000 characters.')
    return reason


def opening_states(line_ids, *, lock=False):
    """Batched canonical opening lookup, including ACTIVE matching quantities."""
    ids = sorted({int(x) for x in line_ids})
    result = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start+500]
        stmt = select(HistoricalOpening).where(HistoricalOpening.operations_line_id.in_(chunk)).order_by(HistoricalOpening.operations_line_id)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        openings = list(db.session.execute(stmt).scalars())
        if not openings:
            continue
        matched = dict(db.session.execute(select(OpeningInvoiceMatch.opening_id, func.sum(OpeningInvoiceMatch.matched_qty))
            .join(InvoiceLine, InvoiceLine.id == OpeningInvoiceMatch.invoice_line_id)
            .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
            .where(OpeningInvoiceMatch.opening_id.in_([o.id for o in openings]), Invoice.status == INVOICE_STATUS_ACTIVE)
            .group_by(OpeningInvoiceMatch.opening_id)).all())
        for opening in openings:
            state = OpeningState(opening, int(matched.get(opening.id, 0)))
            if state.unmatched_qty < 0:
                raise OpeningValidationError('Historical matching exceeds the opening. Admin review is required.')
            result[int(opening.operations_line_id)] = state
    return result


def add_invoice_matches(pairs, *, actor, reason, import_batch_id=None):
    """Stage validated real invoice-line matches. Caller owns commit/rollback.

    pairs: (Opening object, InvoiceLine object, matched_qty). Canonical Operations
    lines must already be locked in ascending ID order by the caller. No flush or
    query per line; reconciliation and Invoice creation share one transaction.
    """
    require_admin(actor)
    reason = require_reason(reason)
    for opening, line, matched_qty in pairs:
        if int(opening.operations_line_id) != int(line.operations_order_line_id):
            raise OpeningValidationError('Invoice Line and opening must refer to the same canonical PO Line.')
        qty = quantity(matched_qty, 'Matched Quantity', positive=True)
        if qty > int(line.invoice_qty):
            raise OpeningValidationError('Matched Quantity cannot exceed the actual Invoice Line quantity.')
        db.session.add(OpeningInvoiceMatch(opening_id=opening.id, invoice_line_id=line.id,
            matched_qty=qty, created_by=int(actor.id), reason=reason, import_batch_id=import_batch_id))


def reconcile_existing_invoice(*, invoice_line_id, matched_qty, actor, reason):
    """Explicit Admin workflow for a selected real invoice, never inferred by date."""
    require_admin(actor); reason = require_reason(reason)
    found = db.session.execute(select(InvoiceLine.operations_order_line_id).where(InvoiceLine.id == invoice_line_id)).scalar_one_or_none()
    if found is None:
        raise OpeningValidationError('Invoice Line was not found.')
    db.session.execute(select(OperationsOrderLine.id).where(OperationsOrderLine.id == found).with_for_update()).scalar_one()
    line = db.session.execute(select(InvoiceLine).where(InvoiceLine.id == invoice_line_id).execution_options(populate_existing=True)).scalar_one()
    state = opening_states([found], lock=True).get(int(found))
    if state is None:
        raise OpeningValidationError('The selected Invoice Line has no historical opening.')
    status = db.session.execute(select(Invoice.status).where(Invoice.id == line.invoice_id)).scalar_one()
    if status != INVOICE_STATUS_ACTIVE:
        raise OpeningValidationError('Only an ACTIVE real Invoice Line can be reconciled.')
    qty = quantity(matched_qty, 'Matched Quantity', positive=True)
    existing = db.session.execute(select(OpeningInvoiceMatch).where(OpeningInvoiceMatch.invoice_line_id == line.id)).scalar_one_or_none()
    if existing:
        if int(existing.opening_id) == int(state.opening.id) and int(existing.matched_qty) == qty:
            return {'unchanged': True, 'match_id': int(existing.id)}
        raise OpeningValidationError('This Invoice Line already has a different match; it cannot be silently overwritten.')
    if qty > state.unmatched_qty:
        raise OpeningValidationError('Matched Quantity exceeds the unmatched historical opening quantity.')
    add_invoice_matches([(state.opening, line, qty)], actor=actor, reason=reason)
    add_audit_event(module='operations', action='historical_invoice_reconciled', entity_type='HistoricalOpening',
        entity_id=state.opening.id, summary='Real Invoice Line explicitly reconciled to an opening.',
        actor_id=actor.id, metadata={'invoice_line_id': line.id, 'matched_qty': qty, 'reason': reason})
    return {'unchanged': False, 'matched_qty': qty}


def correct_opening(*, opening_id, imported_remaining_qty, expected_version, actor, reason, acknowledge_commitments=False):
    require_admin(actor); reason = require_reason(reason)
    line_id = db.session.execute(select(HistoricalOpening.operations_line_id).where(HistoricalOpening.id == opening_id)).scalar_one_or_none()
    if line_id is None:
        raise OpeningValidationError('Historical opening was not found.')
    line = db.session.execute(select(OperationsOrderLine).where(OperationsOrderLine.id == line_id)
        .with_for_update().execution_options(populate_existing=True)).scalar_one()
    state = opening_states([line_id], lock=True)[int(line_id)]
    opening = state.opening
    if type(expected_version) is not int or expected_version != opening.version:
        raise OpeningValidationError('Opening was changed by another user. Reload before correcting it.')
    new_hist = historical_quantity(opening.original_po_qty, imported_remaining_qty)
    if new_hist is None:
        raise OpeningValidationError('Correction requires an explicit Remaining Quantity; zero is allowed.')
    # Keep inactive matches valid for any subsequent authorized reactivation.
    all_matches = int(db.session.execute(select(func.coalesce(func.sum(OpeningInvoiceMatch.matched_qty), 0))
        .where(OpeningInvoiceMatch.opening_id == opening.id)).scalar_one())
    if new_hist < all_matches:
        raise OpeningValidationError('Corrected historical Quantity cannot be less than existing reconciled Invoice Quantity, including cancelled-invoice links.')
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
    snap = tracking_quantity_snapshots_by_line_ids([line_id])[int(line_id)]
    resulting = snap.invoiced_qty - opening.historical_invoiced_qty + new_hist
    if snap.doe_qty and resulting + snap.doe_qty + snap.booked_qty + snap.on_hold_qty > int(line.quantity or 0):
        raise OpeningValidationError('This correction conflicts with posted DOE and active commitments. Reverse the incorrect DOE or reconcile the opening through its authorized workflow first.')
    if (snap.booked_qty or snap.on_hold_qty) and acknowledge_commitments is not True:
        raise OpeningValidationError(f'Active Booked {snap.booked_qty} / Operations On Hold {snap.on_hold_qty}: acknowledge the projected live Remaining difference before correcting this opening.')
    # Signed historical over-invoicing is valid. Real matched-invoice dependency
    # checks above remain enforced; this does not authorize a NEW invoice.
    if new_hist == opening.historical_invoiced_qty:
        return {'unchanged': True, 'version': opening.version}
    version = opening.version + 1
    db.session.add(OpeningCorrection(opening_id=opening.id, version=version,
        old_remaining_qty=opening.imported_remaining_qty, new_remaining_qty=opening.original_po_qty - new_hist,
        old_historical_qty=opening.historical_invoiced_qty, new_historical_qty=new_hist,
        reason=reason, created_by=actor.id))
    opening.imported_remaining_qty = opening.original_po_qty - new_hist
    opening.historical_invoiced_qty = new_hist
    opening.updated_by = actor.id; opening.updated_at = utcnow(); opening.version = version
    add_audit_event(module='operations', action='historical_opening_corrected', entity_type='HistoricalOpening',
        entity_id=opening.id, actor_id=actor.id, summary='Historical opening corrected with dependency validation.',
        metadata={'version': version, 'historical_qty': new_hist, 'reason': reason,
            'effective_invoiced_qty':resulting, 'booked_qty':snap.booked_qty,'on_hold_qty':snap.on_hold_qty,
            'projected_remaining_qty':int(line.quantity or 0)-resulting-snap.booked_qty-snap.on_hold_qty-snap.doe_qty,
            'acknowledge_commitments':bool(acknowledge_commitments)})
    return {'unchanged': False, 'version': version, 'effective_invoiced_qty': resulting}
