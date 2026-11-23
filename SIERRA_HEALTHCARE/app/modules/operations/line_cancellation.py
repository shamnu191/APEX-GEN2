"""Canonical line eligibility, serialized by the existing header/line locks.
No stock, invoice, ordered quantity, or historical record is rewritten.
"""
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from .models import OperationsOrderLine, OperationsBooking


def validate_line_cancellation(line, value, *, actor_id):
    from .services import OperationsValidationError
    from .line_change_services import can_review
    from .tracking_quantities import tracking_quantity_snapshots_by_line_ids
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import active_requested_qty_by_entry
    actor = db.session.get(User, actor_id)
    if actor is None or not can_review(actor):
        raise PermissionError('Line cancellation or reactivation requires authorized Staff approval.')
    if not isinstance(value, bool):
        raise OperationsValidationError('Line Cancelled must be checked or unchecked.')
    if not line.is_active:
        raise OperationsValidationError('Removed lines cannot be reactivated in Edit PO.')
    if value == line.is_cancelled:
        return
    if not value and line.order.is_closed:
        raise OperationsValidationError('Reopen this PO before reactivating a cancelled line.')
    snap = tracking_quantity_snapshots_by_line_ids([line.id])[int(line.id)]
    active = active_requested_qty_by_entry([line.id]).get(line.id, 0)
    booking = db.session.scalar(select(OperationsBooking.id).where(
        OperationsBooking.operations_entry_id == line.id,
        OperationsBooking.status == 'AWAITING_DELIVERY').limit(1))
    if active or booking or snap.booked_qty or snap.on_hold_qty:
        raise OperationsValidationError('This line has active Delivery Requests, approved Warehouse responses, bookings or holds. '
            'Complete or cancel these through Delivery Requests / Delivery Schedule before changing Line Cancelled.')
    if snap.invoiced_qty or snap.doe_qty or int(line.delivered or 0):
        raise OperationsValidationError('This line has effective invoices, DOE or recorded deliveries and cannot be cancelled or reactivated here. '
            'Use the authorized invoice/delivery correction workflow to resolve those records first.')
    if not value and line.line_type == 'NORMAL' and (not line.item_id or snap.remaining_qty <= 0):
        raise OperationsValidationError('A completed or zero-requirement line cannot be reactivated. Review its quantity and history first.')
