"""Resolve a document's real pending delivery arrangement without PO guesses.

Only permanent booking/invoice allocations and a Delivery Note's recorded
booking source establish this relationship. A previous physical shipment alone
does not choose the method for another independent delivery.
"""
from sqlalchemy import and_, or_, select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestOffer, DeliveryRequestOfferLine,
)
from SIERRA_HEALTHCARE.app.modules.invoices.models import InvoiceLine
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBookingHeader
from .queries import booking_invoice_allocation_subquery


def related_arrangements(user, documents):
    """Return only authorized, actual pending arrangements for selected IDs."""
    invoice_ids = [identity for kind, identity in documents if kind == 'INVOICE']
    note_headers = {document.source_booking_header_id for (kind, _), document in documents.items()
        if kind == 'DELIVERY_NOTE' and document.source_booking_header_id is not None}
    header_ids = set(note_headers)
    request_ids = set()
    if invoice_ids:
        line_ids = select(InvoiceLine.id).where(InvoiceLine.invoice_id.in_(invoice_ids))
        links = booking_invoice_allocation_subquery('direct_source_booking_links', invoice_line_ids=line_ids)
        rows = db.session.execute(select(OperationsBooking.booking_header_id,
                DeliveryRequestOffer.delivery_request_id)
            .select_from(links)
            .outerjoin(OperationsBooking, OperationsBooking.id == links.c.booking_id)
            .outerjoin(DeliveryRequestOfferLine,
                DeliveryRequestOfferLine.id == links.c.delivery_request_offer_line_id)
            .outerjoin(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
            .where(links.c.invoice_line_id.in_(line_ids), links.c.effective_qty > 0))
        for header_id, request_id in rows:
            if header_id is not None: header_ids.add(int(header_id))
            elif request_id is not None: request_ids.add(int(request_id))

    # A same-PO booking is deliberately absent from this query. Source IDs
    # above are the complete relationship, including partially invoiced work.
    candidates = []
    if header_ids:
        headers = db.session.execute(select(OperationsBookingHeader.id,
                OperationsBookingHeader.booking_ref, OperationsBookingHeader.source_delivery_request_id)
            .join(OperationsBooking, OperationsBooking.booking_header_id == OperationsBookingHeader.id)
            .outerjoin(ASNBooking, ASNBooking.id == OperationsBookingHeader.id)
            .outerjoin(DeliveryRequest, DeliveryRequest.id == OperationsBookingHeader.source_delivery_request_id)
            .where(OperationsBookingHeader.id.in_(sorted(header_ids)),
                OperationsBooking.status == 'AWAITING_DELIVERY',
                or_(ASNBooking.id.is_(None), ASNBooking.status == 'Approved'),
                or_(DeliveryRequest.id.is_(None), and_(DeliveryRequest.status == 'ACCEPTED',
                    OperationsBooking.source_workflow_cycle == DeliveryRequest.workflow_cycle)))
            .distinct().order_by(OperationsBookingHeader.id))
        for identity, reference, request_id in headers:
            candidates.append({'key': f'BOOKING:{identity}', 'reference': reference,
                'booking_header_id': str(identity), 'request_id': str(request_id) if request_id else None})
    if request_ids:
        requests = db.session.execute(select(DeliveryRequest.id, DeliveryRequest.request_ref)
            .join(DeliveryRequestOffer, DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id)
            .where(DeliveryRequest.id.in_(sorted(request_ids)), DeliveryRequest.request_type == 'PRIVATE',
                DeliveryRequest.status == 'ACCEPTED', DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle,
                DeliveryRequestOffer.status.in_(('ACCEPTED', 'CONVERTED_TO_BOOKING')),
                DeliveryRequestOffer.requires_delivery_confirmation.is_(True))
            .distinct().order_by(DeliveryRequest.id))
        for identity, reference in requests:
            candidates.append({'key': f'REQUEST:{identity}', 'reference': reference,
                'booking_header_id': None, 'request_id': str(identity)})

    from .services import _context, _delivery_context_metadata
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import (
        booking_physical_outstanding, offer_physical_outstanding)
    options = []
    contexts = {}
    for value in candidates:
        # Never silently fall back to a direct shipment when a related pending
        # booking requires an authorization which this actor does not have.
        context = _context(user, value)
        owners = [row for row in context['bookings'] if not row.fulfillment_owner_booking_id]
        if owners:
            if not any(booking_physical_outstanding(row) > 0 for row in owners): continue
            methods = {'REPLACEMENT' if row.fulfillment_mode == 'REPLACEMENT' else 'ORIGINAL' for row in owners}
        else:
            request = context['request']
            owners = [row for row in request.offer.lines
                if row.disposition == 'STOCK_PROPOSED' and not row.fulfillment_owner_line_id]
            if not any(offer_physical_outstanding(row) > 0 for row in owners): continue
            methods = {'REPLACEMENT' if row.preparation_method == 'REPLACEMENT' or row.has_actual_replacement
                else 'ORIGINAL' for row in owners}
        metadata = _delivery_context_metadata(context)
        value = {**value, 'reference': metadata['delivery_source_reference'] or value['reference'],
            'methods': sorted(methods), 'scheduled_delivery': metadata['scheduled_delivery']}
        options.append(value)
        contexts[value['key']] = context
    return options, contexts


def resolve_source_context(user, payload, documents, *, require_selection=False):
    """Resolve exact source links; ambiguity requires an explicit actual booking."""
    from .services import _context, CustomerDeliveryError
    if any(payload.get(key) for key in ('booking_header_id', 'request_id', 'holding_id')):
        return _context(user, payload), [], dict(payload)
    options, contexts = related_arrangements(user, documents)
    if len(options) == 1:
        choice = options[0]
        resolved = {**payload, 'booking_header_id': choice['booking_header_id'], 'request_id': choice['request_id']}
        return contexts[choice['key']], options, resolved
    if len(options) > 1 and require_selection:
        raise CustomerDeliveryError('This document has more than one active delivery arrangement. Select the actual booking or Delivery Request before preparing stock.')
    return _context(user, payload), options, dict(payload)


def preparation_method_metadata(context, plans=(), *, options=()):
    """Describe the next UI step without persisting any preparation choice."""
    methods = {str(plan['method']).upper() for plan in plans}
    established = bool(context['bookings'] or context['request'])
    return {'delivery_method_required': not established and len(options) < 2,
        'delivery_method': next(iter(methods)) if len(methods) == 1 else None,
        'delivery_arrangement_selection_required': not established and len(options) > 1,
        'related_delivery_arrangements': list(options)}
