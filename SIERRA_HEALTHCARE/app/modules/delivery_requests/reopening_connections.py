"""Carry explicitly invoiced, undelivered obligations into a fresh DRQ cycle.

Only prior connections on the same permanent request line qualify.  Financial
invoices and physical deliveries stay unchanged; each source reassignment has a
normal reconciliation correction and keeps the previous connection record.
"""
from collections import defaultdict

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import (
    BookingInvoiceAllocation, DeliveryConnectionCorrection, DeliveryCoverage, DeliveryShipment)
from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import (
    booking_invoice_allocation_subquery, invoice_coverage_by_line_ids)
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut
from .models import DeliveryRequestLine, DeliveryRequestOfferLine, DeliveryRequestOffer, DeliveryRequestReopening


def reopening_invoice_candidates(row, *, lock=False):
    if int(row.workflow_cycle or 1) <= 1:
        return []
    old_offer = aliased(DeliveryRequestOffer)
    old_line = aliased(DeliveryRequestOfferLine)
    source_line = func.coalesce(OperationsBooking.source_delivery_request_line_id, old_line.delivery_request_line_id)
    statement = (select(BookingInvoiceAllocation, InvoiceLine, Invoice,
        source_line.label('request_line_id'), OperationsBooking,
        old_line.id.label('old_offer_line_id'))
        .join(InvoiceLine, InvoiceLine.id == BookingInvoiceAllocation.invoice_line_id)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .outerjoin(OperationsBooking, OperationsBooking.id == BookingInvoiceAllocation.booking_id)
        .outerjoin(old_line, old_line.id == BookingInvoiceAllocation.delivery_request_offer_line_id)
        .outerjoin(old_offer, old_offer.id == old_line.offer_id)
        .join(DeliveryRequestLine, DeliveryRequestLine.id == source_line)
        .where(DeliveryRequestLine.delivery_request_id == row.id,
            BookingInvoiceAllocation.revoked_correction_id.is_(None), Invoice.status == 'ACTIVE',
            InvoiceLine.effective_qty > 0, InvoiceLine.item_id == DeliveryRequestLine.item_id,
            or_(and_(OperationsBooking.status == 'CANCELLED',
                     OperationsBooking.source_workflow_cycle < row.workflow_cycle,
                     InvoiceLine.operations_order_line_id == DeliveryRequestLine.operations_entry_id),
                and_(or_(and_(old_offer.status.in_(('EXPIRED', 'CANCELLED', 'REJECTED')),
                               old_offer.workflow_cycle < row.workflow_cycle),
                          and_(old_offer.status == 'CHANGES_REQUESTED', old_offer.workflow_cycle == row.workflow_cycle)),
                     or_(and_(row.is_private, InvoiceLine.operations_order_line_id.is_(None)),
                         InvoiceLine.operations_order_line_id == DeliveryRequestLine.operations_entry_id))))
        .order_by(BookingInvoiceAllocation.id))
    rows = list(db.session.execute(statement))
    if not rows:
        return []
    invoice_ids = sorted({int(value[2].id) for value in rows})
    line_ids = sorted({int(value[1].id) for value in rows})
    if lock:
        list(db.session.scalars(select(Invoice).where(Invoice.id.in_(invoice_ids)).order_by(Invoice.id)
            .with_for_update().execution_options(populate_existing=True)))
        list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.id.in_(line_ids)).order_by(InvoiceLine.id)
            .with_for_update().execution_options(populate_existing=True)))
        rows = list(db.session.execute(statement.with_for_update(of=BookingInvoiceAllocation)
            .execution_options(populate_existing=True)))
    # A cancelled outside booking does not reclaim a quantity subsequently
    # promised through a Celiac note. Its own request uses intake.connect.
    from ..celiac_notes.source import attached
    protected = attached(invoice_ids)
    rows = [row for row in rows if row[2].id not in protected]
    if not rows:
        return []
    pending = booking_invoice_allocation_subquery('reopen_current_invoice_budget', invoice_line_ids=line_ids, pending=True)
    committed = dict(db.session.execute(select(pending.c.invoice_line_id, func.sum(pending.c.effective_qty))
        .group_by(pending.c.invoice_line_id)).all())
    delivered = invoice_coverage_by_line_ids(line_ids)
    budget = {int(line.id): max(0, int(line.effective_qty) - int(delivered.get(line.id, 0)) - int(committed.get(line.id, 0)))
        for _, line, _, _, _, _ in rows}
    # Gross confirmed coverage belongs to the previous source even if the
    # financial invoice subsequently has a separate authorized correction.
    result = []
    for connection, line, invoice, request_line_id, booking, old_offer_line_id in rows:
        if invoice.status != 'ACTIVE':
            continue
        source = (DeliveryShipment.operations_booking_id == int(booking.fulfillment_owner_booking_id or booking.id)
            if booking is not None else DeliveryShipment.delivery_request_offer_line_id == int(old_offer_line_id))
        consumed = int(db.session.scalar(select(func.coalesce(func.sum(DeliveryCoverage.covered_qty), 0))
            .join(DeliveryShipment, DeliveryShipment.id == DeliveryCoverage.shipment_id)
            .join(TransferOut, TransferOut.id == DeliveryShipment.transfer_out_id)
            .where(source, DeliveryCoverage.invoice_line_id == line.id,
                DeliveryCoverage.revoked_correction_id.is_(None), TransferOut.status == 'Confirmed')) or 0)
        quantity = min(max(0, int(connection.quantity) - consumed), budget.get(int(line.id), 0))
        if quantity:
            result.append({'connection': connection, 'invoice_line': line, 'invoice': invoice,
                'request_line_id': int(request_line_id), 'quantity': quantity})
            budget[int(line.id)] -= quantity
    return result


def reopening_invoice_credit(row, *, lock=False):
    if getattr(row,"celiac_note_id",None):
        return {}
    values = defaultdict(int)
    for entry in reopening_invoice_candidates(row, lock=lock):
        values[entry['request_line_id']] += entry['quantity']
    return dict(values)


def offer_invoice_credit(offer):
    identities = [line.id for line in offer.lines]
    if not identities:
        return {}
    values = booking_invoice_allocation_subquery('reopen_offer_invoice_overlap', offer_line_ids=identities)
    return {int(identity): int(quantity or 0) for identity, quantity in db.session.execute(
        select(values.c.delivery_request_offer_line_id, func.sum(values.c.effective_qty))
        .where(values.c.delivery_request_offer_line_id.in_(identities))
        .group_by(values.c.delivery_request_offer_line_id))}


def _correction(row, actor_id, invoice_id, previous, revised, *, reason):
    actor = db.session.get(User, actor_id)
    entry = DeliveryConnectionCorrection(correction_ref=next_reference('DCC'), scope_kind='INVOICE',
        invoice_id=invoice_id, reason=reason, actor_id=actor_id,
        actor_name=actor.username if actor else 'Authorized user',
        previous_values={'request_id': str(row.id), 'connection': previous},
        new_values={'request_id': str(row.id), 'workflow_cycle': int(row.workflow_cycle), 'connection': revised})
    db.session.add(entry)
    db.session.flush()
    return entry


def _reason(row):
    entry = db.session.scalar(select(DeliveryRequestReopening).where(
        DeliveryRequestReopening.delivery_request_id == row.id,
        DeliveryRequestReopening.workflow_cycle == row.workflow_cycle))
    return 'Fresh delivery cycle: ' + (entry.reason if entry else 'authorized outstanding-delivery reconciliation')


def carry_to_offer(row, offer, actor_id):
    if row.celiac_note_id:
        from ..celiac_notes.intake import connect
        return connect(row, offer, actor_id)
    if int(row.workflow_cycle or 1) <= 1:
        return
    by_request = {int(line.delivery_request_line_id): line for line in offer.lines
                  if line.disposition == 'STOCK_PROPOSED'}
    room = {identity: int(line.original_qty_consumed) for identity, line in by_request.items()}
    for entry in reopening_invoice_candidates(row, lock=True):
        rid = entry['request_line_id']
        if rid not in by_request or room[rid] <= 0:
            continue
        old, line = entry['connection'], by_request[rid]
        quantity = min(room[rid], entry['quantity'])
        new = BookingInvoiceAllocation(allocation_ref=next_reference('BIA'),
            delivery_request_offer_line_id=line.id, invoice_line_id=entry['invoice_line'].id,
            quantity=quantity, created_by=actor_id)
        correction = _correction(row, actor_id, entry['invoice'].id,
            {'id': str(old.id), 'reference': old.allocation_ref, 'quantity': int(old.quantity)},
            {'reference': new.allocation_ref, 'offer_line_id': str(line.id), 'quantity': quantity}, reason=_reason(row))
        old.revoked_correction_id = correction.id
        db.session.add(new)
        room[rid] -= quantity
        add_audit_event(module='delivery_requests', action='reopened_invoice_connection',
            summary=f'{row.request_ref}: existing invoice {entry["invoice"].invoice_number} carried to the fresh stock response.',
            entity_type='delivery_request', entity_id=row.id, reference=correction.correction_ref, actor_id=actor_id,
            metadata={'correction_id': str(correction.id), 'previous_connection_id': str(old.id),
                'new_connection_ref': new.allocation_ref, 'coverage_qty': quantity, 'workflow_cycle': row.workflow_cycle})
    db.session.flush()


def convert_offer_connections(row, offer, bookings_by_offer_line, actor_id):
    if not bookings_by_offer_line:
        return
    rows = list(db.session.scalars(select(BookingInvoiceAllocation).where(
        BookingInvoiceAllocation.delivery_request_offer_line_id.in_(list(bookings_by_offer_line)),
        BookingInvoiceAllocation.revoked_correction_id.is_(None))
        .order_by(BookingInvoiceAllocation.id).with_for_update()))
    for old in rows:
        booking = bookings_by_offer_line[int(old.delivery_request_offer_line_id)]
        line = db.session.get(InvoiceLine, old.invoice_line_id)
        invoice = db.session.get(Invoice, line.invoice_id)
        if (invoice.status != 'ACTIVE' or line.item_id != booking.item_id
                or line.operations_order_line_id != booking.operations_entry_id or line.effective_qty < old.quantity):
            raise ValueError('An explicitly connected invoice changed. Review its current quantities before accepting fresh stock.')
        new = BookingInvoiceAllocation(allocation_ref=next_reference('BIA'), booking_id=booking.id,
            invoice_line_id=old.invoice_line_id, quantity=min(int(old.quantity), int(booking.booked_qty)), created_by=actor_id)
        correction = _correction(row, actor_id, invoice.id,
            {'id': str(old.id), 'offer_line_id': str(old.delivery_request_offer_line_id), 'quantity': int(old.quantity)},
            {'reference': new.allocation_ref, 'booking_id': str(booking.id), 'quantity': int(new.quantity)},
            reason=_reason(row))
        old.revoked_correction_id = correction.id
        db.session.add(new)
    db.session.flush()
