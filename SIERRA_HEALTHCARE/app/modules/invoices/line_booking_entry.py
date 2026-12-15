"""Exact per-PO-line active booking selection for normal manual invoice entry.

Booking invoicing transfers only the *financial* overlap, through the existing
BookingInvoiceAllocation ledger. It never changes a physical stock reservation.
All quantities are recomputed from canonical records before the final insert.
"""
from collections import defaultdict
from contextvars import ContextVar
from contextlib import contextmanager

from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBooking, OperationsBookingHeader, OperationsOrderLine,
)
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import can_access_operations_line
from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import BookingInvoiceAllocation
from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import booking_invoiced_subquery
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from .services import InvoiceValidationError

BIGINT = 9223372036854775807
_selected_credits = ContextVar("invoice_line_booking_credits", default=None)

@contextmanager
def credit_scope(credits):
    token = _selected_credits.set(credits)
    try:
        yield
    finally:
        _selected_credits.reset(token)

def current_credits():
    return _selected_credits.get()


def _positive(value, label):
    if isinstance(value, bool):
        raise InvoiceValidationError(f'Invalid {label}.')
    raw = str(value if value is not None else '')
    if not raw.isascii() or not raw.isdigit() or len(raw) > 19 or not (0 < int(raw) <= BIGINT):
        raise InvoiceValidationError(f'Invalid {label}.')
    return int(raw)


def parse_selections(raw, allowed_lines):
    """Only exact server line IDs may be credited. A booking can appear once."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 500:
        raise InvoiceValidationError('Select up to 500 exact active booking lines.')
    allowed = {int(line_id) for line_id in allowed_lines}
    seen = set()
    rows = []
    for value in raw:
        if not isinstance(value, dict) or set(value) != {'operations_line_id', 'booking_id', 'qty'}:
            raise InvoiceValidationError('The selected booking connection has an invalid structure.')
        line_id = _positive(value['operations_line_id'], 'Sales PO line')
        booking_id = _positive(value['booking_id'], 'booking identity')
        qty = _positive(value['qty'], 'booking quantity')
        if line_id not in allowed:
            raise InvoiceValidationError('A selected booking belongs to a different invoice PO line.')
        if booking_id in seen:
            raise InvoiceValidationError('Each booking line can be selected only once per invoice.')
        seen.add(booking_id)
        rows.append({'operations_line_id': line_id, 'booking_id': booking_id, 'qty': qty})
    return sorted(rows, key=lambda row: (row['operations_line_id'], row['booking_id']))


def _used(booking_ids):
    if not booking_ids:
        return {}
    invoiced = booking_invoiced_subquery('manual_line_booked_overlap', booking_ids=booking_ids, pending=True)
    return {int(identity): int(qty) for identity, qty in db.session.execute(
        select(invoiced.c.booking_id, invoiced.c.invoiced_qty)) if identity is not None}


def _eligibility(booking):
    if booking.status != 'AWAITING_DELIVERY':
        return False
    if booking.booking_header_id is None:
        return False
    header = db.session.get(OperationsBookingHeader, booking.booking_header_id)
    if header is None:
        return False
    asn = db.session.get(ASNBooking, booking.booking_header_id)
    if asn is not None and asn.status != 'Approved':
        return False
    if header.source_delivery_request_id:
        request = db.session.get(DeliveryRequest, header.source_delivery_request_id)
        if request is None or request.status != 'ACCEPTED':
            return False
        if booking.source_workflow_cycle != request.workflow_cycle:
            return False
    return True


def _reference(booking):
    header = db.session.get(OperationsBookingHeader, booking.booking_header_id)
    asn = db.session.get(ASNBooking, booking.booking_header_id)
    return (asn.asn_number if asn else None) or (header.booking_ref if header else None) or f'Booking #{booking.id}'


def candidates(user, order_id, line_id, *, page=1, per_page=50):
    """Only active, accessible bookings of the exact selected Sales PO line."""
    authorize(user, 'invoices', edit=True)
    order_id = _positive(order_id, 'Sales PO')
    line_id = _positive(line_id, 'Sales PO line')
    line = db.session.get(OperationsOrderLine, line_id)
    if line is None or line.operations_order_id != order_id or not can_access_operations_line(user, line):
        raise PermissionError('This Sales PO line is outside your authorized scope.')
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
    snap = tracking_quantity_snapshots_by_line_ids([line_id]).get(line_id)
    if snap is None:
        raise InvoiceValidationError('The selected Sales PO line no longer exists.')
    all_bookings = list(db.session.scalars(select(OperationsBooking).where(
        OperationsBooking.operations_entry_id == line_id,
        OperationsBooking.status == 'AWAITING_DELIVERY').order_by(OperationsBooking.id)))
    used = _used([booking.id for booking in all_bookings])
    eligible = []
    for booking in all_bookings:
        available = max(0, int(booking.booked_qty or 0) - int(booking.delivered_coverage_qty or 0) - used.get(booking.id, 0))
        if not available or not _eligibility(booking):
            continue
        eligible.append({'booking_id': str(booking.id), 'operations_line_id': str(line_id),
            'booking_ref': _reference(booking), 'status': 'Active',
            'delivery_date': booking.delivery_date.isoformat() if booking.delivery_date else None,
            'remaining_qty': str(available)})
    try:
        page, per_page = max(1, int(page)), min(100, max(1, int(per_page)))
    except (TypeError, ValueError):
        raise InvoiceValidationError('Invalid booking page.') from None
    total = len(eligible)
    last = max(1, (total + per_page - 1) // per_page)
    page = min(page, last)
    return {'results': eligible[(page-1)*per_page:page*per_page],
        'total': total, 'page': page, 'pages': last, 'per_page': per_page,
        'operations_order_id': str(order_id), 'operations_line_id': str(line_id),
        'ordered_qty': str(snap.quantity), 'invoiced_qty': str(snap.invoiced_qty),
        'active_booking_qty': str(snap.booked_qty), 'on_hold_qty': str(snap.on_hold_qty),
        'invoiceable_qty': str(max(0, snap.remaining_qty))}


def lock_selected_sources(raw):
    """Take source advisory locks before the normal PO/line row locks."""
    if not raw:
        return
    from .booking_locks import lock_booking_sources
    ids = [_positive(row['booking_id'], 'booking') for row in raw]
    headers = set(db.session.scalars(select(OperationsBooking.booking_header_id).where(
        OperationsBooking.id.in_(ids))))
    if None in headers or not headers:
        raise InvoiceValidationError('A selected booking no longer exists.')
    lock_booking_sources([('booking', header) for header in headers])


def invoice_selections(rows, raw, *, direct=False):
    """Validate normalized invoice identities before looking up or locking a booking.

    Manual entry authorizes the no-PO mode and normalizes those rows to item
    IDs. These IDs can never become PO line IDs, even when the numbers match.
    """
    lines = []
    for row in rows:
        if not isinstance(row, dict):
            raise InvoiceValidationError('Invalid invoice line.')
        if row.get('operations_line_id') is None:
            _positive(row.get('item_id'), 'item or required Sales PO line')
        else:
            lines.append(_positive(row['operations_line_id'], 'Sales PO line'))
    if lines and len(lines) != len(rows):
        raise InvoiceValidationError('Choose either Sales PO lines or Direct Customers items without a PO.')
    if (direct or not lines) and raw is not None and raw != []:
        raise InvoiceValidationError('Direct Customers booking connections use their existing workflow.')
    return parse_selections(raw, lines)


def validate_selections(user, rows, raw, *, lock=False, direct=False):
    """Returns trusted credits and exact allocation rows for the saved invoice."""
    selected = invoice_selections(rows, raw, direct=direct)
    if not selected:
        return {}, []
    ids = [row['booking_id'] for row in selected]
    statement = select(OperationsBooking).where(OperationsBooking.id.in_(ids)).order_by(OperationsBooking.id)
    if lock:
        statement = statement.with_for_update(of=OperationsBooking).execution_options(populate_existing=True)
    bookings = {book.id: book for book in db.session.scalars(statement)}
    if len(bookings) != len(ids):
        raise InvoiceValidationError('A selected booking no longer exists. Reopen Select Booking.')
    used = _used(ids)
    credits = defaultdict(int)
    verified = []
    for selection in selected:
        booking = bookings[selection['booking_id']]
        line_id = selection['operations_line_id']
        if (booking.operations_entry_id != line_id or not can_access_operations_line(user, booking.operations_entry)
                or not _eligibility(booking)):
            raise InvoiceValidationError('A selected booking is inactive or belongs to a different Sales PO line.')
        max_qty = max(0, int(booking.booked_qty or 0) - int(booking.delivered_coverage_qty or 0) - used.get(booking.id, 0))
        if selection['qty'] > max_qty:
            raise InvoiceValidationError(f'{_reference(booking)} has only {max_qty:,} remaining active booked units on this PO line.')
        credits[line_id] += selection['qty']
        verified.append({**selection, 'booking_ref': _reference(booking)})
    return dict(credits), verified


def apply_selections(actor, invoice, verified):
    """Atomically record exact booking overlap, never move physical stock."""
    if not verified:
        return
    from .models import InvoiceLine
    lines = {int(line.operations_order_line_id): line for line in db.session.scalars(
        select(InvoiceLine).where(InvoiceLine.invoice_id == invoice.id).order_by(InvoiceLine.id)
        .with_for_update(of=InvoiceLine)) if line.operations_order_line_id is not None}
    totals = defaultdict(int)
    for row in verified:
        totals[row['operations_line_id']] += row['qty']
    for line_id, qty in totals.items():
        target = lines.get(line_id)
        if target is None or qty > int(target.effective_qty):
            raise InvoiceValidationError('Booking selection exceeds its matching saved invoice line.')
    for row in verified:
        db.session.add(BookingInvoiceAllocation(
            allocation_ref=next_serial_reference('BIA'),
            booking_id=row['booking_id'], invoice_line_id=lines[row['operations_line_id']].id,
            quantity=row['qty'], created_by=actor.id))
    db.session.flush()
