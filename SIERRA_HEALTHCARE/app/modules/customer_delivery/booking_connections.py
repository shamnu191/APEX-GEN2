"""Read one current booking/invoice relationship across scheduling and delivery.

Undelivered bookings retain their permanent invoice allocation references even
after an operational cancellation or review. Once stock has
actually left, current document reconciliation owns the displayed references;
an old financial allocation must not resurrect a disconnected invoice. This
module never writes a booking, invoice, allocation or physical movement.
"""
from __future__ import annotations

from collections import defaultdict

from flask import g, has_request_context
from sqlalchemy import BigInteger, and_, cast, func, literal, or_, select, union_all
from sqlalchemy.orm import aliased
from sqlalchemy.sql.selectable import SelectBase

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer,
    DeliveryRequestOfferLine,
)
from SIERRA_HEALTHCARE.app.modules.invoices.access import invoice_line_scope_predicate
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBooking, OperationsBookingHeader, OperationsOrderLine, OperationsBatchAllocation,
)
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (
    TransferOut, TransferOutLine, TransferOutReplacementOriginalLine,
)
from .models import (
    BookingInvoiceAllocation, DeliveryCoverage, DeliveryPhysical,
    DeliveryReconciliation, DeliveryReconciliationCoverage,
    DeliveryReconciliationPhysical, DeliveryShipment,
)
from .queries import booking_invoice_allocation_subquery


PENDING_INVOICING = 'Pending Invoicing'


def _ids(values):
    return values if values is None or isinstance(values,SelectBase) else tuple(sorted({int(value) for value in values}))


def _booking_sources(name, *, booking_ids=None, header_ids=None, request_ids=None):
    owner = aliased(OperationsBooking, name=name + '_owner')
    request_id = func.coalesce(OperationsBookingHeader.source_delivery_request_id,
        DeliveryRequestLine.delivery_request_id)
    statement = (select(OperationsBooking.id.label('booking_id'),
        OperationsBooking.booking_header_id.label('header_id'), request_id.label('request_id'),
        OperationsBooking.operations_entry_id.label('operations_line_id'),
        OperationsBooking.item_id.label('item_id'), OperationsBooking.status,
        func.coalesce(OperationsBooking.fulfillment_owner_booking_id,OperationsBooking.id).label('owner_booking_id'),
        func.coalesce(OperationsBooking.transfer_out_id, owner.transfer_out_id).label('transfer_out_id'))
        .outerjoin(OperationsBookingHeader, OperationsBookingHeader.id == OperationsBooking.booking_header_id)
        .outerjoin(DeliveryRequestLine, DeliveryRequestLine.id == OperationsBooking.source_delivery_request_line_id)
        .outerjoin(owner, owner.id == OperationsBooking.fulfillment_owner_booking_id))
    filters = []
    if booking_ids is not None: filters.append(OperationsBooking.id.in_(booking_ids))
    if header_ids is not None: filters.append(OperationsBooking.booking_header_id.in_(header_ids))
    if request_ids is not None: filters.append(request_id.in_(request_ids))
    if filters: statement = statement.where(or_(*filters))
    return statement.subquery(name)


def _source_transfer_rows(source):
    """All exact physical source links; never infer a delivery by item names."""
    paths = union_all(
        select(source.c.booking_id, source.c.transfer_out_id)
            .where(source.c.transfer_out_id.is_not(None)),
        select(source.c.booking_id, TransferOutLine.transfer_out_id)
            .join(TransferOutLine, TransferOutLine.operations_booking_id == source.c.owner_booking_id),
        select(source.c.booking_id, TransferOutReplacementOriginalLine.transfer_out_id)
            .join(TransferOutReplacementOriginalLine,
                TransferOutReplacementOriginalLine.operations_booking_id == source.c.owner_booking_id),
        select(source.c.booking_id, DeliveryShipment.transfer_out_id)
            .join(DeliveryShipment, DeliveryShipment.operations_booking_id == source.c.owner_booking_id),
        select(source.c.booking_id, OperationsBatchAllocation.consumed_transfer_out_id.label('transfer_out_id'))
            .join(OperationsBatchAllocation, OperationsBatchAllocation.operations_booking_id == source.c.owner_booking_id)
            .where(OperationsBatchAllocation.consumed_transfer_out_id.is_not(None)),
    ).cte()
    return (select(paths.c.booking_id, paths.c.transfer_out_id)
        .join(TransferOut, TransferOut.id == paths.c.transfer_out_id)
        .where(TransferOut.status == 'Confirmed').distinct().cte())


def _private_transfer_rows(private):
    paths = union_all(
        select(TransferOut.delivery_request_id.label('request_id'), TransferOut.id.label('transfer_out_id'))
            .where(TransferOut.delivery_request_id.in_(select(private.c.request_id)), TransferOut.status == 'Confirmed'),
        select(DeliveryShipment.delivery_request_id.label('request_id'), DeliveryShipment.transfer_out_id)
            .join(TransferOut, TransferOut.id == DeliveryShipment.transfer_out_id)
            .where(DeliveryShipment.delivery_request_id.in_(select(private.c.request_id)), TransferOut.status == 'Confirmed'),
    ).cte()
    return select(paths).distinct().cte()


def _transfer_invoice_lines(name, transfer_ids=None):
    """Current direct and Delivery Note paths; retain zero-extra replacement links."""
    direct = (select(DeliveryShipment.transfer_out_id, DeliveryCoverage.invoice_line_id)
        .join(DeliveryCoverage, DeliveryCoverage.shipment_id == DeliveryShipment.id)
        .where(DeliveryCoverage.invoice_line_id.is_not(None),
            DeliveryCoverage.revoked_correction_id.is_(None)))
    reconciled = (select(DeliveryShipment.transfer_out_id, DeliveryReconciliationCoverage.invoice_line_id)
        .join(DeliveryPhysical, DeliveryPhysical.shipment_id == DeliveryShipment.id)
        .join(DeliveryReconciliationPhysical,
            DeliveryReconciliationPhysical.delivery_physical_id == DeliveryPhysical.id)
        .join(DeliveryReconciliation,
            DeliveryReconciliation.id == DeliveryReconciliationPhysical.reconciliation_id)
        .join(DeliveryReconciliationCoverage,
            DeliveryReconciliationCoverage.reconciliation_id == DeliveryReconciliation.id)
        .where(DeliveryReconciliation.revoked_correction_id.is_(None)))
    legacy = (select(TransferOut.id.label('transfer_out_id'), InvoiceLine.id.label('invoice_line_id'))
        .join(InvoiceLine, InvoiceLine.invoice_id == TransferOut.source_record_id)
        .where(TransferOut.source_type == 'Invoice', TransferOut.status == 'Confirmed',
            ~select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id == TransferOut.id).exists()))
    if transfer_ids is not None:
        direct = direct.where(DeliveryShipment.transfer_out_id.in_(transfer_ids))
        reconciled = reconciled.where(DeliveryShipment.transfer_out_id.in_(transfer_ids))
        legacy = legacy.where(TransferOut.id.in_(transfer_ids))
    paths = union_all(direct, reconciled, legacy).subquery(name + '_paths')
    return select(paths.c.transfer_out_id, paths.c.invoice_line_id).distinct().subquery(name)


def source_invoice_rows_subquery(name='booking_current_invoices', *, booking_ids=None,
        header_ids=None, request_ids=None, user=None, invoice_pattern=None):
    """Composable indexed source-to-invoice references for searches and exports.

    Optional source IDs bound page hydration. No full booking ORM collection is
    downloaded. SQL users may omit IDs for a server-side search predicate.
    """
    booking_ids, header_ids, request_ids = map(_ids, (booking_ids, header_ids, request_ids))
    # These bounded source sets are reused by the effective-coverage window,
    # both physical paths and the authorization predicate. Keeping one CTE per
    # set prevents the SQL planner from expanding that same tree repeatedly.
    source = select(_booking_sources(name + '_sources', booking_ids=booking_ids,
        header_ids=header_ids, request_ids=request_ids)).cte()
    matching_lines=None;matching_transfers=None
    if invoice_pattern:
        matching_line_rows=(select(InvoiceLine.id).join(Invoice,Invoice.id==InvoiceLine.invoice_id)
            .where(Invoice.invoice_number.ilike(invoice_pattern),Invoice.status=='ACTIVE',InvoiceLine.effective_qty>0)).cte()
        matching_lines=select(matching_line_rows.c.id)
        transfer_paths=_transfer_invoice_lines(name+'_search_transfer_paths')
        matching_transfer_rows=select(transfer_paths.c.transfer_out_id).where(transfer_paths.c.invoice_line_id.in_(matching_lines)).cte()
        matching_transfers=select(matching_transfer_rows.c.transfer_out_id)
        linked_transfers = _source_transfer_rows(source)
        source=(select(source).where(or_(source.c.booking_id.in_(select(BookingInvoiceAllocation.booking_id)
            .where(BookingInvoiceAllocation.invoice_line_id.in_(matching_lines),BookingInvoiceAllocation.revoked_correction_id.is_(None))),
            source.c.booking_id.in_(select(linked_transfers.c.booking_id)
                .where(linked_transfers.c.transfer_out_id.in_(matching_transfers))))).cte())
    source_ids = select(source.c.booking_id)
    private = (select(DeliveryRequestOfferLine.id.label('offer_line_id'),
        DeliveryRequest.id.label('request_id'), DeliveryRequestLine.item_id,
        and_(DeliveryRequestOffer.workflow_cycle==DeliveryRequest.workflow_cycle,
            DeliveryRequest.status=='ACCEPTED',DeliveryRequestOffer.requires_delivery_confirmation.is_(True),
            DeliveryRequestOffer.status.in_(('ACCEPTED','CONVERTED_TO_BOOKING'))).label('pending_current_offer'))
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
        .join(DeliveryRequestLine, DeliveryRequestLine.id == DeliveryRequestOfferLine.delivery_request_line_id)
        .where(DeliveryRequest.request_type == 'PRIVATE'))
    if request_ids is not None: private = private.where(DeliveryRequest.id.in_(request_ids))
    elif booking_ids is not None or header_ids is not None: private = private.where(literal(False))
    if matching_lines is not None:
        private=private.where(or_(DeliveryRequestOfferLine.id.in_(select(BookingInvoiceAllocation.delivery_request_offer_line_id)
            .where(BookingInvoiceAllocation.invoice_line_id.in_(matching_lines),BookingInvoiceAllocation.revoked_correction_id.is_(None))),
            DeliveryRequest.id.in_(select(TransferOut.delivery_request_id).where(TransferOut.id.in_(matching_transfers))),
            DeliveryRequest.id.in_(select(DeliveryShipment.delivery_request_id)
                .where(DeliveryShipment.transfer_out_id.in_(matching_transfers)))))
    private = private.cte()
    allocated = select(booking_invoice_allocation_subquery(name + '_allocated', booking_ids=source_ids,
        offer_line_ids=select(private.c.offer_line_id))).cte()
    null_id = cast(literal(None), BigInteger)
    pending_booking = (select(source.c.booking_id, source.c.header_id, source.c.request_id,
        allocated.c.invoice_line_id)
        .join(allocated, allocated.c.booking_id == source.c.booking_id)
        .where(allocated.c.effective_qty > 0, source.c.status=='AWAITING_DELIVERY'))
    pending_private = (select(null_id.label('booking_id'), null_id.label('header_id'),
        private.c.request_id, allocated.c.invoice_line_id)
        .join(allocated, allocated.c.delivery_request_offer_line_id == private.c.offer_line_id)
        .where(allocated.c.effective_qty > 0,private.c.pending_current_offer.is_(True)))
    source_transfers = _source_transfer_rows(source)
    private_transfers = _private_transfer_rows(private)
    # Operational release deliberately removes financial overlap credit, but
    # it does not disconnect the existing invoice. These display-only paths
    # retain that explicit ledger identity while the source has no physical
    # delivery. Delivered sources keep live reconciliation authoritative.
    retained_booking = (select(source.c.booking_id, source.c.header_id, source.c.request_id,
        BookingInvoiceAllocation.invoice_line_id)
        .join(BookingInvoiceAllocation, BookingInvoiceAllocation.booking_id == source.c.booking_id)
        .join(InvoiceLine, InvoiceLine.id == BookingInvoiceAllocation.invoice_line_id)
        .where(source.c.status != 'AWAITING_DELIVERY',
            BookingInvoiceAllocation.revoked_correction_id.is_(None), BookingInvoiceAllocation.quantity > 0,
            InvoiceLine.item_id == source.c.item_id,
            InvoiceLine.operations_order_line_id == source.c.operations_line_id,
            ~select(source_transfers.c.booking_id).where(
                source_transfers.c.booking_id == source.c.booking_id).exists()))
    retained_private = (select(null_id.label('booking_id'), null_id.label('header_id'),
        private.c.request_id, BookingInvoiceAllocation.invoice_line_id)
        .join(BookingInvoiceAllocation, BookingInvoiceAllocation.delivery_request_offer_line_id == private.c.offer_line_id)
        .join(InvoiceLine, InvoiceLine.id == BookingInvoiceAllocation.invoice_line_id)
        .where(private.c.pending_current_offer.is_(False),
            BookingInvoiceAllocation.revoked_correction_id.is_(None), BookingInvoiceAllocation.quantity > 0,
            InvoiceLine.item_id == private.c.item_id, InvoiceLine.operations_order_line_id.is_(None),
            ~select(private_transfers.c.request_id).where(
                private_transfers.c.request_id == private.c.request_id).exists()))
    transfer_ids=select(source_transfers.c.transfer_out_id)
    delivered=_transfer_invoice_lines(name+'_delivered',transfer_ids=transfer_ids)
    delivered_booking=(select(source.c.booking_id,source.c.header_id,source.c.request_id,
        delivered.c.invoice_line_id).join(source_transfers,source_transfers.c.booking_id==source.c.booking_id)
        .join(delivered,delivered.c.transfer_out_id==source_transfers.c.transfer_out_id)
        .join(TransferOut,TransferOut.id==delivered.c.transfer_out_id).where(TransferOut.status=='Confirmed'))
    private_transfer_ids = select(private_transfers.c.transfer_out_id)
    private_delivered = _transfer_invoice_lines(name + '_private_delivered', transfer_ids=private_transfer_ids)
    delivered_private = (select(null_id.label('booking_id'), null_id.label('header_id'),
        private_transfers.c.request_id, private_delivered.c.invoice_line_id)
        .join(private_transfers, private_transfers.c.transfer_out_id == private_delivered.c.transfer_out_id))
    paths = union_all(pending_booking, pending_private, retained_booking, retained_private,
        delivered_booking, delivered_private).cte()
    statement = (select(paths.c.booking_id, paths.c.header_id, paths.c.request_id,
        Invoice.id.label('invoice_id'), Invoice.invoice_number, InvoiceLine.id.label('invoice_line_id'))
        .join(InvoiceLine, InvoiceLine.id == paths.c.invoice_line_id)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .where(Invoice.status == 'ACTIVE', InvoiceLine.effective_qty > 0))
    if invoice_pattern:statement=statement.where(Invoice.invoice_number.ilike(invoice_pattern))
    if user is not None:
        candidates = select(InvoiceLine.invoice_id).where(InvoiceLine.id.in_(select(paths.c.invoice_line_id)))
        authorized = (select(InvoiceLine.invoice_id)
            .join(Item, Item.id == InvoiceLine.item_id)
            .outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
            .where(InvoiceLine.invoice_id.in_(candidates)).group_by(InvoiceLine.invoice_id)
            .having(func.bool_and(func.coalesce(invoice_line_scope_predicate(user), False))))
        statement = statement.where(Invoice.id.in_(authorized))
    return statement.distinct().subquery(name)


def source_invoice_search_query(user, pattern):
    """Share immutable SQL structure across a schedule's branches and facets.

    Only the SELECT object is request-local. PostgreSQL reads current canonical
    relationships on every execution; no invoice reference or result is cached.
    """
    cache = None
    if has_request_context():
        cache = getattr(g, '_booking_invoice_search_queries', None)
        if cache is None:
            cache = g._booking_invoice_search_queries = {}
    key = (getattr(user, 'id', None), str(pattern))
    if cache is not None and key in cache:
        return cache[key]
    result = select(source_invoice_rows_subquery('booking_invoice_search_refs',
        user=user, invoice_pattern=pattern)).cte()
    if cache is not None:
        cache[key] = result
    return result


def reference_summary(rows):
    invoices = {int(row['invoice_id']): str(row['invoice_number']) for row in rows}
    ordered = [{'id': str(identity), 'number': invoices[identity]} for identity in sorted(invoices)]
    first = ordered[0]['number'] if ordered else PENDING_INVOICING
    return {'invoice_number': first + (f' (+{len(ordered)-1})' if len(ordered) > 1 else ''),
        'invoice_numbers': ', '.join(row['number'] for row in ordered) or PENDING_INVOICING,
        'invoice_count': len(ordered), 'invoices': ordered}


def invoice_reference_summaries(user, *, booking_ids=None, header_ids=None, request_ids=None):
    booking_ids, header_ids, request_ids = map(_ids, (booking_ids, header_ids, request_ids))
    result = {'bookings': {}, 'headers': {}, 'requests': {}}
    if not any((booking_ids, header_ids, request_ids)): return result
    query = source_invoice_rows_subquery('booking_reference_page', booking_ids=booking_ids,
        header_ids=header_ids, request_ids=request_ids, user=user)
    grouped = {key: defaultdict(list) for key in result}
    for row in db.session.execute(select(query)).mappings():
        for key, field in (('bookings', 'booking_id'), ('headers', 'header_id'), ('requests', 'request_id')):
            if row[field] is not None: grouped[key][int(row[field])].append(row)
    for key, ids in (('bookings', booking_ids), ('headers', header_ids), ('requests', request_ids)):
        for identity in set(ids or ()) | set(grouped[key]):
            result[key][identity] = reference_summary(grouped[key][identity])
    return result


def pending_connection_rows(context):
    """Exact existing allocation quantities for one authorized preparation scope."""
    booking_ids = [booking.id for booking in context['bookings']]
    request = context.get('request')
    private_ids = (select(DeliveryRequestOfferLine.id)
        .where(DeliveryRequestOfferLine.offer_id == request.offer.id)) if request and request.is_private and request.offer else []
    allocated = booking_invoice_allocation_subquery('booking_preparation_connections',
        booking_ids=booking_ids, offer_line_ids=private_ids)
    statement = (select(allocated.c.id.label('connection_id'), allocated.c.booking_id,
        allocated.c.delivery_request_offer_line_id.label('offer_line_id'),
        allocated.c.invoice_line_id, allocated.c.effective_qty.label('quantity'),
        InvoiceLine.invoice_id, InvoiceLine.operations_order_line_id.label('operations_line_id'),
        InvoiceLine.item_id, Invoice.invoice_number)
        .join(InvoiceLine, InvoiceLine.id == allocated.c.invoice_line_id)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .where(allocated.c.effective_qty > 0, or_(allocated.c.booking_id.in_(booking_ids),
            allocated.c.delivery_request_offer_line_id.in_(private_ids)))
        .order_by(allocated.c.id))
    consumed = delivered_connection_quantities(context)
    result = []
    for row in db.session.execute(statement).mappings():
        value = dict(row)
        kind, identity = ('BOOKING', value['booking_id']) if value['booking_id'] else ('PRIVATE', value['offer_line_id'])
        value['total_quantity'] = int(value['quantity'])
        value['delivered_quantity'] = min(value['total_quantity'], consumed.get((kind, int(identity), int(value['invoice_line_id'])), 0))
        value['quantity'] = max(0, value['total_quantity'] - value['delivered_quantity'])
        result.append(value)
    return result


def delivered_connection_quantities(context):
    """Current physical coverage for bounded, exact booking/invoice sources."""
    bookings = context.get('bookings', ())
    owner_members = defaultdict(list)
    for booking in bookings:
        owner_members[int(booking.fulfillment_owner_booking_id or booking.id)].append(booking)
    request = context.get('request')
    private_ids = [line.id for line in request.offer.lines] if request and request.is_private and request.offer else []
    if not owner_members and not private_ids:
        return {}
    rows = db.session.execute(select(DeliveryShipment.operations_booking_id,
        DeliveryShipment.delivery_request_offer_line_id, DeliveryCoverage.invoice_line_id,
        InvoiceLine.operations_order_line_id, func.sum(DeliveryCoverage.covered_qty))
        .join(DeliveryCoverage, DeliveryCoverage.shipment_id == DeliveryShipment.id)
        .join(InvoiceLine, InvoiceLine.id == DeliveryCoverage.invoice_line_id)
        .join(TransferOut, TransferOut.id == DeliveryShipment.transfer_out_id)
        .where(TransferOut.status == 'Confirmed', DeliveryCoverage.revoked_correction_id.is_(None),
            or_(DeliveryShipment.operations_booking_id.in_(tuple(owner_members)),
                DeliveryShipment.delivery_request_offer_line_id.in_(private_ids)))
        .group_by(DeliveryShipment.operations_booking_id, DeliveryShipment.delivery_request_offer_line_id,
                  DeliveryCoverage.invoice_line_id, InvoiceLine.operations_order_line_id))
    result = defaultdict(int)
    for owner, offer_id, invoice_line, po_line, quantity in rows:
        if owner:
            for booking in owner_members[int(owner)]:
                if booking.operations_entry_id == po_line:
                    result[('BOOKING', int(booking.id), int(invoice_line))] += int(quantity)
        elif offer_id:
            result[('PRIVATE', int(offer_id), int(invoice_line))] += int(quantity)
    return dict(result)
