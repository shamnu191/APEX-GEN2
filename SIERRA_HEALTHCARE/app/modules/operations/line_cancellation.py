"""Canonical line eligibility, serialized by the existing header/line locks.
No stock, invoice, ordered quantity, or historical record is rewritten.
"""
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User


def validate_line_cancellation(line, value, *, actor_id, actor=None, snapshot=None):
    from .services import OperationsValidationError
    from .line_change_services import can_review
    from .tracking_quantities import tracking_quantity_snapshots_by_line_ids
    actor = actor or db.session.get(User, actor_id)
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
    snap = snapshot or tracking_quantity_snapshots_by_line_ids([line.id])[int(line.id)]
    if value and (snap.booked_qty or snap.on_hold_qty):
        raise OperationsValidationError('This line has active Booking/Holding quantities. Release or cancel these commitments before setting Line Status to Cancelled.')
