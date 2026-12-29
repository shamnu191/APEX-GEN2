"""Ordered transaction locks for the existing booking/invoice relationships."""
from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.extensions import db


def invoice_booking_sources(invoice_ids):
    """Bounded source identities, including live links with temporarily zero cover."""
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import BookingInvoiceAllocation
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequestOffer, DeliveryRequestOfferLine
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    from .models import InvoiceLine
    ids = sorted({int(value) for value in invoice_ids})
    if not ids:
        return set()
    lines = select(InvoiceLine.id).where(InvoiceLine.invoice_id.in_(ids))
    rows = db.session.execute(select(OperationsBooking.booking_header_id, DeliveryRequestOffer.delivery_request_id)
        .select_from(BookingInvoiceAllocation)
        .outerjoin(OperationsBooking, OperationsBooking.id == BookingInvoiceAllocation.booking_id)
        .outerjoin(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == BookingInvoiceAllocation.delivery_request_offer_line_id)
        .outerjoin(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .where(BookingInvoiceAllocation.invoice_line_id.in_(lines), BookingInvoiceAllocation.revoked_correction_id.is_(None)))
    return {('booking', int(header)) if header is not None else ('request', int(request))
        for header, request in rows if header is not None or request is not None}


def lock_booking_sources(sources, *, bulk=False):
    """Take after physical advisory locks, before any PO, invoice or source row.

    These locks coordinate financial creation, correction and cancellation;
    they never release, reserve or move physical inventory.
    """
    normalized = sorted({(str(kind), int(identity)) for kind, identity in sources})
    if bulk:
        from sqlalchemy import text
        if any(k not in ('booking','request') or i <= 0 for k,i in normalized):
            raise ValueError('Invalid booking source lock.')
        keys = [f'booking-invoice:{kind}:{identity}' for kind,identity in normalized]
        db.session.execute(text('''
            SELECT pg_advisory_xact_lock(hashtextextended(k, 0))
            FROM unnest(CAST(:keys AS text[])) WITH ORDINALITY AS selected(k, seq)
            ORDER BY seq
        '''), dict(keys=keys)).all()
        return set(normalized)
    for kind, identity in normalized:
        if kind not in ('booking', 'request') or identity <= 0:
            raise ValueError('Invalid booking source lock.')
        db.session.execute(select(func.pg_advisory_xact_lock(
            func.hashtextextended(f'booking-invoice:{kind}:{identity}', 0))))
    return set(normalized)


def lock_invoice_booking_sources(invoice_ids):
    sources = invoice_booking_sources(invoice_ids)
    lock_booking_sources(sources)
    return sources


def lock_private_booking_source_rows(sources):
    """Serialize with legacy Private request lifecycle actions.

    Take these bounded Request -> Offer row locks after the financial locks.
    Private requests have no PO; their existing cancellation/reopening paths
    take this same row order without acquiring invoice locks. The advisory
    source lock alone cannot coordinate those older lifecycle actions.
    """
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
        DeliveryRequest, DeliveryRequestOffer)
    request_ids = sorted({int(identity) for kind, identity in sources if kind == 'request'})
    if not request_ids:
        return
    requests = list(db.session.scalars(select(DeliveryRequest)
        .where(DeliveryRequest.id.in_(request_ids),
            DeliveryRequest.request_type == 'PRIVATE',
            DeliveryRequest.operations_order_id.is_(None),
            DeliveryRequest.source_order_id.is_(None))
        .order_by(DeliveryRequest.id).with_for_update()
        .execution_options(populate_existing=True)))
    if not requests:
        return
    list(db.session.scalars(select(DeliveryRequestOffer)
        .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
        .where(DeliveryRequest.id.in_([row.id for row in requests]),
            DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle)
        .order_by(DeliveryRequestOffer.id).with_for_update(of=DeliveryRequestOffer)
        .execution_options(populate_existing=True)))


def assert_invoice_booking_sources(invoice_ids, locked_sources):
    from .services import InvoiceValidationError
    if invoice_booking_sources(invoice_ids) - set(locked_sources):
        raise InvoiceValidationError('A booking connection changed while this action was opening. Review the current invoice and retry.')
