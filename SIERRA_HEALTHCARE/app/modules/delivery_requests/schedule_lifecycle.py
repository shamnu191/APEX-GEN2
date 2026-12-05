"""Authorized schedule corrections and overdue delivery review.

The confirmed Warehouse-response window is the schedule authority.  Booking
dates are its existing operational projection; physical source allocations and
financial document connections are never rewritten by these actions.  Callers
own the transaction, including the existing backend maintenance worker.
"""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import AuditEvent, User
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBookingHeader
from .approval_services import approval_load_options, has_full_request_scope
from .delivery_timing import finalized_delivery_window, parse_delivery_window, offer_timing_snapshot
from .locking import lock_request_po_scope
from .models import DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer


EXPIRY_REASON = ('Scheduled delivery date passed without completion of the outstanding delivery. '
    'Remaining booking cancelled and applicable stock reservations released automatically.')
SCHEDULE_ACTIONS = ('delivery_request_rescheduled', 'delivery_request_delivery_expired',
                    'delivery_request_not_delivered')


class ScheduleLifecycleError(ValueError):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status_code = status


def _reason(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ScheduleLifecycleError(f'Enter {label} before confirming.', 422)
    value = value.strip().replace('\r\n', '\n').replace('\r', '\n')
    if len(value) > 2000:
        raise ScheduleLifecycleError(f'{label} must be 2,000 characters or fewer.', 422)
    return value


def can_manage_schedule(user, row):
    row = getattr(row, 'request', row)
    if not (getattr(user, 'is_active', False) and getattr(user, 'access_status', '') == 'ACTIVE'
            and not getattr(user, 'must_change_password', False)):
        return False
    permissions = [module_permissions(user, key) for key in (
        'operations_booked_qty', 'operations_delivery_request', 'warehouse_delivery_requests')]
    return bool(any(value.view and value.edit for value in permissions) and has_full_request_scope(user, row))


def _request_header_ids(request_id):
    """Retain both canonical header lineage and valid historical child lineage."""
    child_headers = select(OperationsBooking.booking_header_id).join(DeliveryRequestLine,
        DeliveryRequestLine.id == OperationsBooking.source_delivery_request_line_id).where(
        DeliveryRequestLine.delivery_request_id == request_id, OperationsBooking.booking_header_id.is_not(None))
    return select(OperationsBookingHeader.id).where(or_(
        OperationsBookingHeader.source_delivery_request_id == request_id,
        OperationsBookingHeader.id.in_(child_headers)))


def current_bookings(row, *, lock=False):
    """Current workflow's children; prior cancelled cycles stay historical."""
    line_ids = select(DeliveryRequestLine.id).where(DeliveryRequestLine.delivery_request_id == row.id)
    headers = select(OperationsBookingHeader.id).where(OperationsBookingHeader.source_delivery_request_id == row.id)
    statement = select(OperationsBooking).where(or_(
        OperationsBooking.source_delivery_request_line_id.in_(line_ids),
        OperationsBooking.booking_header_id.in_(headers)),
        OperationsBooking.source_workflow_cycle == int(row.workflow_cycle)).order_by(OperationsBooking.id)
    if lock:
        list(db.session.scalars(_request_header_ids(row.id).order_by(OperationsBookingHeader.id).with_for_update()))
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return list(db.session.scalars(statement))


def lock_schedule_sources(request_id):
    """Use the same source advisory locks as invoice creation and Holding."""
    from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import lock_booking_sources
    headers = list(db.session.scalars(_request_header_ids(request_id)))
    return lock_booking_sources({('request', int(request_id)), *(('booking', int(value)) for value in headers)})


def locked_request(request_id):
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != 'healthcare':
        raise ScheduleLifecycleError('Delivery Schedule changes belong to Sierra Healthcare.', 403)
    if isinstance(request_id, bool) or not isinstance(request_id, int) or not 0 < request_id <= 9223372036854775807:
        raise ScheduleLifecycleError('Delivery Request not found.', 404)
    lock_schedule_sources(request_id)
    lock_request_po_scope(request_id)
    row = db.session.scalar(select(DeliveryRequest).where(DeliveryRequest.id == request_id)
        .options(*approval_load_options()).with_for_update(of=DeliveryRequest)
        .execution_options(populate_existing=True))
    if row is None:
        raise ScheduleLifecycleError('Delivery Request not found.', 404)
    offer = db.session.scalar(select(DeliveryRequestOffer).where(
        DeliveryRequestOffer.delivery_request_id == row.id,
        DeliveryRequestOffer.workflow_cycle == row.workflow_cycle)
        .with_for_update().execution_options(populate_existing=True))
    return row, offer, current_bookings(row, lock=True)


def _authorize(actor_user, row):
    actor = db.session.get(User, int(actor_user.id), populate_existing=True)
    if actor is None or not can_manage_schedule(actor, row):
        raise ScheduleLifecycleError('Your account is not authorized to manage this delivery schedule.', 403)
    return actor


def _fresh(row, offer, cycle, version):
    if type(cycle) is not int or int(row.workflow_cycle) != cycle or offer is None or type(version) is not int or offer.version != version:
        raise ScheduleLifecycleError('This Delivery Request changed. Reopen its current details before confirming.')


def _scheduled_window(row, offer):
    window = finalized_delivery_window(row)
    if offer is None or not window or not offer.confirmed_delivery_to:
        raise ScheduleLifecycleError('This Delivery Request has no confirmed scheduled delivery date.')
    return window


def _audit(row, action, reason, actor_id, snapshot, *, now=None):
    reference = next_reference('DSE')
    event = add_audit_event(module='delivery_requests', action=action,
        entity_type='delivery_request', entity_id=row.id, reference=reference, actor_id=actor_id,
        summary=f'{row.request_ref}: {reason}',
        metadata={'request_ref': row.request_ref, 'workflow_cycle': int(row.workflow_cycle),
                  'reason': reason, **snapshot})
    if now is not None:
        event.created_at = now
    return event


def _document_snapshot(row, bookings):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import BookingInvoiceAllocation, DeliveryShipment, DeliveryCoverage
    from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote, DeliveryNoteLine
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut
    from .models import DeliveryRequestOfferLine
    ids = [entry.id for entry in bookings]
    offer_ids = select(DeliveryRequestOfferLine.id).join(DeliveryRequestOffer,
        DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id).where(
        DeliveryRequestOffer.delivery_request_id == row.id,
        DeliveryRequestOffer.workflow_cycle == row.workflow_cycle)
    connected_invoices = select(InvoiceLine.invoice_id).join(BookingInvoiceAllocation,
        BookingInvoiceAllocation.invoice_line_id == InvoiceLine.id).where(or_(
        BookingInvoiceAllocation.booking_id.in_(ids),
        BookingInvoiceAllocation.delivery_request_offer_line_id.in_(offer_ids)),
        BookingInvoiceAllocation.revoked_correction_id.is_(None))
    delivered_invoices = select(InvoiceLine.invoice_id).join(DeliveryCoverage,
        DeliveryCoverage.invoice_line_id == InvoiceLine.id).join(DeliveryShipment,
        DeliveryShipment.id == DeliveryCoverage.shipment_id).where(or_(
        DeliveryShipment.delivery_request_id == row.id, DeliveryShipment.operations_booking_id.in_(ids)),
        DeliveryCoverage.revoked_correction_id.is_(None))
    invoices = list(db.session.execute(select(Invoice.id, Invoice.invoice_number).where(or_(
        Invoice.id.in_(connected_invoices), Invoice.id.in_(delivered_invoices))).order_by(Invoice.id)))
    coverage_notes = select(DeliveryNoteLine.delivery_note_id).join(DeliveryCoverage,
        DeliveryCoverage.delivery_note_line_id == DeliveryNoteLine.id).join(DeliveryShipment,
        DeliveryShipment.id == DeliveryCoverage.shipment_id).where(or_(
        DeliveryShipment.delivery_request_id == row.id, DeliveryShipment.operations_booking_id.in_(ids)))
    notes = list(db.session.execute(select(DeliveryNote.id, DeliveryNote.note_ref).where(or_(
        DeliveryNote.id.in_(coverage_notes), DeliveryNote.source_booking_header_id.in_(
            [entry.booking_header_id for entry in bookings])))))
    transfers = list(db.session.execute(select(TransferOut.id, TransferOut.transfer_ref).where(
        TransferOut.id.in_(select(DeliveryShipment.transfer_out_id).where(or_(
            DeliveryShipment.delivery_request_id == row.id, DeliveryShipment.operations_booking_id.in_(ids))))
        ).order_by(TransferOut.id)))
    return {'invoices': [{'id': str(identity), 'reference': ref} for identity, ref in invoices],
            'delivery_notes': [{'id': str(identity), 'reference': ref} for identity, ref in notes],
            'transfer_outs': [{'id': str(identity), 'reference': ref} for identity, ref in transfers]}


def _progress_snapshot(row, progress):
    """Keep permanent line identities and readable items with expiry quantities."""
    lines = {int(line.id): line for line in row.lines}
    result = dict(progress)
    for group in ('bookings', 'private_lines'):
        result[group] = []
        for value in progress.get(group, ()):
            line = lines.get(int(value['request_line_id'])) if value.get('request_line_id') else None
            result[group].append({**value, 'item_id': str(line.item_id) if line else None,
                'item_name': line.item.item_name if line and line.item else 'Original booked item'})
    return result


def reschedule_request(*, request_id, actor_user, expected_cycle, expected_version, delivery, reason):
    reason = _reason(reason, 'a reason for changing the delivery date')
    try:
        # The existing selector and date validator share Saudi business dates.
        timing = parse_delivery_window(delivery)
    except ValueError as exc:
        raise ScheduleLifecycleError(str(exc), 422) from exc
    row, offer, bookings = locked_request(request_id)
    actor = _authorize(actor_user, row)
    _fresh(row, offer, expected_cycle, expected_version)
    old = _scheduled_window(row, offer)
    if row.status != 'ACCEPTED' or offer.status not in ('ACCEPTED', 'CONVERTED_TO_BOOKING'):
        raise ScheduleLifecycleError('Only an active accepted delivery can be rescheduled. Use the authorized reopening workflow for released bookings.')
    if offer.confirmed_delivery_to < business_today():
        raise ScheduleLifecycleError('The confirmed delivery window has already expired. Complete Review and use the authorized reopening workflow.')
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import request_delivery_progress
    progress = request_delivery_progress(row, bookings=bookings)
    if progress['complete'] or (not row.is_private and not any(value.status == 'AWAITING_DELIVERY' for value in bookings)):
        raise ScheduleLifecycleError('Completed or cancelled physical deliveries cannot be rescheduled.')
    proposed = {'mode': timing['mode'], 'from': timing['from'].isoformat(), 'to': timing['to'].isoformat()}
    if all(old.get(key) == proposed[key] for key in proposed):
        raise ScheduleLifecycleError('Choose a different delivery date before confirming.', 422)
    before = offer_timing_snapshot(offer)
    documents = _document_snapshot(row, bookings)
    now = utcnow()
    offer.version += 1
    offer.confirmed_delivery_mode = timing['mode']
    offer.confirmed_delivery_from = timing['from']
    offer.confirmed_delivery_to = timing['to']
    offer.delivery_confirmation_choice = 'CHANGE'
    offer.delivery_change_reason = reason
    offer.delivery_confirmed_by_user_id = actor.id
    offer.delivery_confirmed_at = now
    offer.updated_at = row.updated_at = now
    changed = []
    for booking in bookings:
        if booking.status == 'AWAITING_DELIVERY':
            booking.delivery_date = timing['from'] if timing['mode'] == 'SINGLE' else None
            booking.updated_at = now
            changed.append(str(booking.id))
    if row.booking_header:
        row.booking_header.updated_at = now
    _audit(row, 'delivery_request_rescheduled', reason, actor.id,
        {'before': before, 'after': offer_timing_snapshot(offer), 'booking_ids': changed,
         'documents': documents, 'preserved_allocations': True, 'preserved_document_connections': True})
    from .revisions import record_revision
    record_revision(offer, 'DELIVERY_RESCHEDULED', actor.id, remarks=reason)
    db.session.flush()
    return row


def expire_request(request_id, *, day=None, now=None):
    """Release only the undelivered balance; no financial or physical posting."""
    day = day or business_today()
    now = now or utcnow()
    row, offer, bookings = locked_request(request_id)
    if (row.status != 'ACCEPTED' or offer is None or offer.status not in ('ACCEPTED', 'CONVERTED_TO_BOOKING')
            or not offer.confirmed_delivery_to or offer.confirmed_delivery_to >= day):
        return None
    from .lifecycle import delivery_lifecycle
    if delivery_lifecycle(row, bookings=bookings)['code'] in {'DELIVERED', 'RETURNED', 'PARTIALLY_RETURNED'}:
        return None
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import request_delivery_progress
    progress = request_delivery_progress(row, bookings=bookings)
    if progress['complete']:
        # A completed physical delivery must not become overdue, including an
        # early shipment. The existing delivery service owns status repair.
        return None
    active = [entry for entry in bookings if entry.status == 'AWAITING_DELIVERY']
    if not row.is_private and not active:
        return None
    before = offer_timing_snapshot(offer)
    documents = _document_snapshot(row, bookings)
    if active:
        from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import cancel_outstanding_booking
        for booking in active:
            cancel_outstanding_booking(None, booking, EXPIRY_REASON, action_kind='delivery_request_expiry')
    # Accepted Private allocations are the reservation authority. Their rows
    # and current physical Holding Area positions remain intact and auditable;
    # terminalizing the offer removes only their active reservation predicate.
    offer.status = 'EXPIRED'
    offer.version += 1
    offer.updated_at = now
    row.status = 'REVIEW'
    row.updated_at = now
    pending_ids = {int(value['request_line_id']) for value in
        (*progress.get('bookings', ()), *progress.get('private_lines', ()))
        if value.get('request_line_id') is not None and (value.get('outstanding_qty', 0) > 0 or value.get('physical_outstanding_qty', 0) > 0)}
    for line in row.lines:
        if int(line.id) in pending_ids:
            line.status = 'REVIEW'
            line.updated_at = now
    _audit(row, 'delivery_request_delivery_expired', EXPIRY_REASON, None,
        {'previous_status': 'ACCEPTED', 'status': 'REVIEW', 'scheduled': before,
         'expired_at': now.isoformat(), 'business_date': day.isoformat(), 'progress': _progress_snapshot(row, progress),
         'documents': documents,
         'cancelled_booking_ids': [str(value.id) for value in active],
         'financial_documents_unchanged': True, 'physical_movements_unchanged': True}, now=now)
    db.session.flush()
    return row


def confirm_not_delivered(*, request_id, actor_user, expected_cycle, expected_version, remarks):
    reason = _reason(remarks, 'non-delivery remarks')
    row, offer, bookings = locked_request(request_id)
    actor = _authorize(actor_user, row)
    _fresh(row, offer, expected_cycle, expected_version)
    if row.status != 'REVIEW' or offer.status != 'EXPIRED':
        raise ScheduleLifecycleError('Only an expired delivery currently in Review can be confirmed Not Delivered.')
    if any(value.status == 'AWAITING_DELIVERY' for value in bookings):
        raise ScheduleLifecycleError('An outstanding booking is still active. Complete automatic expiry before confirming Review.')
    row.status = 'NOT_DELIVERED'
    row.updated_at = utcnow()
    offer.version += 1
    offer.updated_at = row.updated_at
    for line in row.lines:
        if line.status == 'REVIEW':
            line.status = 'NOT_DELIVERED'
            line.updated_at = row.updated_at
    _audit(row, 'delivery_request_not_delivered', reason, actor.id,
        {'previous_status': 'REVIEW', 'status': 'NOT_DELIVERED',
         'confirmed_at': row.updated_at.isoformat(), 'stock_released_again': False})
    db.session.flush()
    return row


def schedule_history(row):
    row = getattr(row, 'request', row)
    return list(db.session.scalars(select(AuditEvent).where(
        AuditEvent.entity_type == 'delivery_request', AuditEvent.entity_id == row.id,
        AuditEvent.action.in_(SCHEDULE_ACTIONS)).options(joinedload(AuditEvent.actor))
        .order_by(AuditEvent.id.desc()).limit(100)))


def schedule_controls(row, user):
    row = getattr(row, 'request', row)
    offer = row.offer
    final = finalized_delivery_window(row)
    allowed = can_manage_schedule(user, row)
    active = bool(allowed and row.status == 'ACCEPTED' and offer and final
        and offer.confirmed_delivery_to >= business_today()
        and (row.is_private and offer.requires_delivery_confirmation
             or any(value.status == 'AWAITING_DELIVERY' for value in current_bookings(row))))
    return {'can_reschedule': active, 'can_review': bool(allowed and row.status == 'REVIEW'),
        'version': int(offer.version) if offer else 0, 'cycle': int(row.workflow_cycle),
        'final': final, 'history': schedule_history(row) if has_full_request_scope(user, row) else []}
