"""Outstanding approved coverage and exact remaining physical allocations.

The approved quantities stay immutable. Progress is recorded under the same
booking/offer locks as the actual Transfer Out; moving stock never changes it.
"""
from sqlalchemy import select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event


def remaining_allocation(row):
    return max(0, int(row.allocated_qty or 0) - int(getattr(row, 'issued_qty', 0) or 0))


def booking_delivered(booking):
    if booking.status in {'DELIVERED', 'RETURNED'} and not booking.delivered_coverage_qty:
        return int(booking.booked_qty or 0)
    return int(booking.delivered_coverage_qty or 0)


def booking_outstanding(booking):
    return max(0, int(booking.booked_qty or 0) - booking_delivered(booking))


def booking_physical_outstanding(booking):
    if booking.fulfillment_owner_booking_id or booking.status in {'DELIVERED', 'RETURNED'}:
        return 0
    issued = sum(int(line.issued_qty or 0) for group in booking.batch_allocations
                 for line in group.lines)
    return max(0, int(booking.physical_delivery_qty) - issued)


def offer_outstanding(line):
    return max(0, int(line.original_qty_consumed or 0) - int(line.delivered_coverage_qty or 0))


def offer_physical_outstanding(line):
    return max(0, int(line.actual_fulfillment_qty or 0) -
               sum(int(child.issued_qty or 0) for child in line.allocation_lines))


def request_delivery_progress(row, bookings=None):
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import current_cycle_offer
    if bookings is None:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.schedule_lifecycle import current_bookings
        bookings = current_bookings(row)
    entries = [{'booking_id': int(b.id), 'request_line_id': b.source_delivery_request_line_id,
                'booked_qty': int(b.booked_qty), 'delivered_qty': booking_delivered(b),
                'outstanding_qty': booking_outstanding(b),
                'physical_outstanding_qty': booking_physical_outstanding(b)} for b in bookings]
    private = []
    offer = current_cycle_offer(row)
    if row.is_private and offer:
        for line in offer.lines:
            if line.disposition != 'STOCK_PROPOSED':
                continue
            completed = not offer.requires_delivery_confirmation and row.status == 'COMPLETED'
            delivered = int(line.original_qty_consumed) if completed else int(line.delivered_coverage_qty or 0)
            private.append({'request_line_id': int(line.delivery_request_line_id), 'offer_line_id': int(line.id),
                            'booked_qty': int(line.original_qty_consumed), 'delivered_qty': delivered,
                            'outstanding_qty': max(0, int(line.original_qty_consumed) - delivered),
                            'physical_outstanding_qty': 0 if completed else offer_physical_outstanding(line)})
    rows = entries + private
    return {'bookings': entries, 'private_lines': private,
            'complete': bool(rows) and all(r['outstanding_qty'] == 0 and r['physical_outstanding_qty'] == 0 for r in rows)}


def cancel_outstanding_booking(user, booking, remarks, action_kind='operations_booking_cancelled', *, _closure_capability=None):
    """Internal lifecycle mutation; caller owns authorization and outer transaction."""
    from .models import OperationsBooking, OperationsOrderLine
    from .booking_services import _lock_booking_po_context, release_active_booking_allocation, BookingValidationError
    from .booking_quantities import release_booking
    from ..asn_booking.lifecycle import _EXCEL_CLOSURE, reason_value
    reason = (reason_value(remarks, capability=_closure_capability) if _closure_capability is _EXCEL_CLOSURE
              else ' '.join(str(remarks or '').split()))
    if not reason and _closure_capability is not _EXCEL_CLOSURE:
        raise BookingValidationError('A reason is required to release outstanding delivery quantities.')
    _lock_booking_po_context(booking.id)
    booking = db.session.scalar(select(OperationsBooking).where(OperationsBooking.id == booking.id)
                                .with_for_update().execution_options(populate_existing=True))
    if booking.status != 'AWAITING_DELIVERY':
        return booking
    quantity = booking_outstanding(booking)
    physical = booking_physical_outstanding(booking)
    actor_id = getattr(user, 'id', None)
    release_active_booking_allocation(booking=booking, reason=reason, actor_id=actor_id)
    line = db.session.scalar(select(OperationsOrderLine).where(OperationsOrderLine.id == booking.operations_entry_id)
                             .with_for_update().execution_options(populate_existing=True))
    if quantity:
        previous_updated = line.updated_at
        release_booking(line, quantity)
        line.updated_at = previous_updated
    now = utcnow()
    booking.status = 'CANCELLED'
    booking.cancelled_by = actor_id
    booking.cancelled_at = now
    booking.cancellation_reason = reason
    booking.updated_at = now
    add_audit_event(module='operations', action=action_kind,
        summary=f'{booking.booking_ref}: {quantity:,} outstanding booked units released.',
        entity_type='operations_booking', entity_id=booking.id, reference=booking.booking_ref, actor_id=actor_id,
        metadata={'booking_id': booking.id, 'operations_line_id': line.id,
                  'booked_qty': int(booking.booked_qty), 'delivered_qty': booking_delivered(booking),
                  'released_qty': quantity, 'released_physical_qty': physical, 'reason': reason})
    return booking
