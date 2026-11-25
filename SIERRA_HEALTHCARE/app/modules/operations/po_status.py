"""Sierra Healthcare Sales PO operational eligibility (APEX 0213).

An Active/Inactive header field distinct from the pre-existing PO Closed state.
This module is the authority for inactivation preflight, transition and audit;
stock, delivered and invoiced quantities are never modified here.
"""
from __future__ import annotations

from collections import defaultdict
from sqlalchemy import select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from .models import OperationsOrder, OperationsOrderLine, OperationsBooking

ACTIVE = 'Active'
INACTIVE = 'Inactive'
ALLOWED = frozenset({ACTIVE, INACTIVE})
INACTIVE_MESSAGE = 'This Purchase Order is Inactive. New deliveries are not permitted.'


class POStatusError(ValueError):
    pass


def normalize_po_status(raw, *, blank_ok=False):
    text = str(raw or '').strip()
    if not text and blank_ok:
        return None
    normalized = text.casefold()
    if normalized not in ('active', 'inactive'):
        raise POStatusError('PO Status must be Active or Inactive.')
    return ACTIVE if normalized == 'active' else INACTIVE


def status_intents(rows):
    """Return one status per PO. Blank cells do not overwrite nonblank values.

    Input is the immutable, parsed workbook data, *not* the preview HTML.
    This also fences contradictory values separated by upload chunks.
    """
    intents = {}
    for row in rows:
        if 'po_status' not in (row.get('provided_fields') or ()):
            continue
        number = str(row.get('po_number') or '').strip()
        value = normalize_po_status(row.get('po_status'))
        previous = intents.get(number)
        if previous is not None and previous != value:
            raise POStatusError(f'PO {number}: conflicting Active/Inactive values in the uploaded rows. Use one PO Status for all lines.')
        intents[number] = value
    return intents


def is_active(order):
    return bool(order and order.po_status == ACTIVE and not order.is_closed)


def require_active(order, error=POStatusError):
    if order is not None and order.po_status != ACTIVE:
        raise error(INACTIVE_MESSAGE)


def inactivation_blockers(order):
    """Read canonical commitments for *every* PO line, with identifying refs.

    Caller locking a transition must lock the parent and all lines first, then
    recheck this result before mutating. No booking/hold is auto-cancelled.
    """
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
        DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine,
        DELIVERY_REQUEST_TERMINAL_STATUSES, active_offer_header_predicate,
        OFFER_LINE_STOCK_PROPOSED,
    )
    from .tracking_quantities import tracking_quantity_snapshots_by_line_ids

    lines = list(db.session.scalars(select(OperationsOrderLine).where(
        OperationsOrderLine.operations_order_id == order.id,
    ).order_by(OperationsOrderLine.id)))
    ids = [int(line.id) for line in lines]
    if not ids:
        return []
    by_id = {int(line.id): line for line in lines}
    quantities = tracking_quantity_snapshots_by_line_ids(ids)
    blockers = []

    active_bookings = db.session.execute(select(
        OperationsBooking.operations_entry_id, OperationsBooking.booking_ref,
        OperationsBooking.booked_qty, OperationsBooking.id,
    ).where(OperationsBooking.operations_entry_id.in_(ids),
            OperationsBooking.status == 'AWAITING_DELIVERY').order_by(OperationsBooking.id)).all()
    for line_id, ref, qty, booking_id in active_bookings:
        line = by_id[int(line_id)]
        blockers.append(dict(kind='Booking', reference=str(ref or f'#{booking_id}'),
            line=str(line.line_number), item=str(line.item_code or ''), quantity=int(qty),
            action='Cancel this Booking through Operations before inactivating.'))

    held = db.session.execute(select(
        DeliveryRequestLine.operations_entry_id, DeliveryRequest.request_ref,
        DeliveryRequestOfferLine.original_qty_consumed,
    ).select_from(DeliveryRequestOfferLine)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .join(DeliveryRequestLine, DeliveryRequestLine.id == DeliveryRequestOfferLine.delivery_request_line_id)
        .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestLine.delivery_request_id)
        .where(DeliveryRequestLine.operations_entry_id.in_(ids),
               active_offer_header_predicate(),
               DeliveryRequestOfferLine.disposition == OFFER_LINE_STOCK_PROPOSED,
               DeliveryRequestOfferLine.original_qty_consumed > 0)
        .order_by(DeliveryRequestLine.operations_entry_id)).all()
    for line_id, ref, qty in held:
        line = by_id[int(line_id)]
        blockers.append(dict(kind='Hold', reference=str(ref), line=str(line.line_number),
            item=str(line.item_code or ''), quantity=int(qty),
            action='Resolve or reject this active Warehouse proposal through Delivery Requests.'))

    # Unfinished requests/schedules and in-progress transfer actions cannot be
    # silently abandoned by changing the PO's status. Delivered/completed
    # requests remain historically valid and never become a blocker here.
    requests = db.session.execute(select(
        DeliveryRequestLine.operations_entry_id, DeliveryRequest.request_ref, DeliveryRequest.status,
    ).join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestLine.delivery_request_id)
        .where(DeliveryRequestLine.operations_entry_id.in_(ids),
               DeliveryRequest.status.notin_(tuple(DELIVERY_REQUEST_TERMINAL_STATUSES)))
        .distinct().order_by(DeliveryRequest.request_ref)).all()
    for line_id, ref, state in requests:
        line = by_id[int(line_id)]
        blockers.append(dict(kind='Delivery Request', reference=str(ref), line=str(line.line_number),
            item=str(line.item_code or ''), quantity=0,
            action=f'Resolve the unfinished request ({state}) and any delivery commitment before inactivating.'))

    # The quantity aggregates are an additional fail-closed guard. Unknown
    # legacy records cannot become a false zero because no named reference was
    # found; they must be investigated rather than cleared automatically.
    for line_id, snap in quantities.items():
        b = sum(int(row['quantity']) for row in blockers if row['line'] == str(by_id[line_id].line_number) and row['kind'] == 'Booking')
        h = sum(int(row['quantity']) for row in blockers if row['line'] == str(by_id[line_id].line_number) and row['kind'] == 'Hold')
        if snap.booked_qty > b or snap.on_hold_qty > h:
            blockers.append(dict(kind='Unresolved Commitment', reference=order.external_po_number,
                line=str(by_id[line_id].line_number), item=str(by_id[line_id].item_code or ''),
                quantity=max(snap.booked_qty - b, snap.on_hold_qty - h),
                action='Inspect this PO line’s authoritative Booking/Hold records.'))
    return blockers


def preview_transition(order, requested):
    requested = normalize_po_status(requested)
    blockers = inactivation_blockers(order) if requested == INACTIVE and order.po_status != INACTIVE else []
    return {'po_number': order.external_po_number, 'current': order.po_status,
            'requested': requested, 'blockers': blockers, 'ready': not blockers}


def apply_po_status(order, requested, *, actor_id, source, import_reference=None, remarks=None):
    """Caller owns one atomic transaction and its row locks; never commits here."""
    requested = normalize_po_status(requested)
    if order.po_status == requested:
        return False
    if requested == INACTIVE:
        blockers = inactivation_blockers(order)
        if blockers:
            details = '; '.join(f"{row['kind']} {row['reference']} / Line {row['line']}: {row['quantity']}" for row in blockers[:12])
            raise POStatusError(f'Cannot Inactivate PO {order.external_po_number}. Active commitments exist: {details}. '
                                'Cancel or release these commitments through their authorized workflow first.')
    old = order.po_status
    order.po_status = requested
    order.updated_by = actor_id
    order.updated_at = utcnow()
    db.session.flush()
    add_audit_event(module='operations', action='sales_po_status_updated',
        entity_type='operations_order', entity_id=order.id,
        reference=order.external_po_number, actor_id=actor_id,
        summary=f'PO {order.external_po_number} status changed from {old} to {requested}.',
        metadata={'old_po_status': old, 'new_po_status': requested,
            'source': source, 'import_reference': import_reference, 'remarks': remarks})
    return True
