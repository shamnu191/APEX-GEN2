"""Eligibility only: closing never rewrites canonical quantities or stock.

Closure holds the PO and all of its lines until commit. Intake/fulfilment writers
hold their affected lines before reading the fresh header state. Thus a competing
close either observes their committed activity and refuses, or commits first and
the waiting writer rejects the closed header. The caller owns the transaction.
"""
from sqlalchemy import select, and_
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from .models import OperationsOrder, OperationsOrderLine, OperationsBooking

CLOSED_MESSAGE = 'This Purchase Order is closed. Reopen it before requesting delivery.'
INACTIVE_MESSAGE = 'This Purchase Order is Inactive. New allocations, bookings and deliveries are not permitted.'


def open_po_predicate(line=OperationsOrderLine):
    return and_(line.is_cancelled.is_(False), line.operations_order_id.in_(select(OperationsOrder.id).where(OperationsOrder.is_closed.is_(False), OperationsOrder.po_status == 'Active')))


def require_open_lines(lines, error=ValueError):
    lines = list(lines)
    line_ids = [line.id for line in lines]
    if line_ids and db.session.scalar(select(OperationsOrderLine.id).where(
            OperationsOrderLine.id.in_(line_ids), OperationsOrderLine.is_cancelled.is_(True)).limit(1)):
        raise error("This PO line is cancelled. Reactivate an eligible line in Edit PO before requesting delivery or booking.")
    ids = {line.operations_order_id for line in lines}
    if ids:
        # Share-lock each parent until the stock/booking/DRQ transaction ends,
        # so a concurrent PO inactivation cannot slip between validation and
        # the physical commitment. The matching status writer locks FOR UPDATE.
        headers = list(db.session.execute(select(OperationsOrder.id, OperationsOrder.po_status,
            OperationsOrder.is_closed).where(OperationsOrder.id.in_(ids))
            .order_by(OperationsOrder.id).with_for_update(read=True)).all())
        if len(headers) != len(ids):
            raise error('The Sales PO is no longer available.')
        if any(status != 'Active' for _, status, _ in headers):
            raise error(INACTIVE_MESSAGE)
        if any(closed for _, _, closed in headers):
            raise error(CLOSED_MESSAGE)


def lock_order_for_line(line_id):
    """All generic PO editors acquire header before line locks."""
    oid = db.session.scalar(select(OperationsOrderLine.operations_order_id).where(OperationsOrderLine.id == line_id))
    if oid is not None:
        return db.session.scalar(select(OperationsOrder).where(OperationsOrder.id == oid)
            .with_for_update().execution_options(populate_existing=True))


def validate_closure_scope(actor, order):
    from .sales_scope import can_access_operations_line, scope_for_user
    from .line_change_services import can_review, can_propose
    if not (can_review(actor) or can_propose(actor)):
        raise PermissionError('Sales Orders Edit permission or an authorized Sales proposal is required.')
    lines = list(db.session.scalars(select(OperationsOrderLine).where(
        OperationsOrderLine.operations_order_id == order.id, OperationsOrderLine.is_active.is_(True))
        .order_by(OperationsOrderLine.id)))
    if scope_for_user(actor).restricted and (not lines or any(not can_access_operations_line(actor, line) for line in lines)):
        raise PermissionError('Closing or reopening this PO requires access to all of its active lines.')
    return lines


def set_po_closed(order, value, *, actor, expected_version, reason, proposer_id=None):
    from .services import OperationsValidationError
    from .line_change_services import can_review
    if not can_review(actor):
        raise PermissionError('Submit the proposed PO Closed change for Staff approval.')
    if not isinstance(value, bool):
        raise OperationsValidationError('PO Closed must be checked or unchecked.')
    order = db.session.scalar(select(OperationsOrder).where(OperationsOrder.id == order.id)
        .with_for_update().execution_options(populate_existing=True))
    if str(expected_version) != str(order.closed_version):
        raise OperationsValidationError('PO Closed changed after you loaded it. Reload the PO before saving.')
    if order.is_closed == value:
        return False
    reason = str(reason or '').strip()
    if len(reason) > 1000:
        raise OperationsValidationError('Remarks must be at most 1,000 characters.')
    validate_closure_scope(actor, order)
    lines = list(db.session.scalars(select(OperationsOrderLine).where(OperationsOrderLine.operations_order_id == order.id)
        .order_by(OperationsOrderLine.id).with_for_update().execution_options(populate_existing=True)))
    if value:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import active_requested_qty_by_entry
        from .tracking_quantities import tracking_quantity_snapshots_by_line_ids
        ids = [line.id for line in lines]
        active = active_requested_qty_by_entry(ids)
        quantities = tracking_quantity_snapshots_by_line_ids(ids)
        booking = db.session.scalar(select(OperationsBooking.id).where(
            OperationsBooking.operations_entry_id.in_(ids), OperationsBooking.status == 'AWAITING_DELIVERY').limit(1))
        if any(active.values()) or booking or any(q.booked_qty or q.on_hold_qty for q in quantities.values()):
            raise OperationsValidationError('This PO has active Delivery Requests, Warehouse/requester decisions, bookings or holds. '
                'Complete or cancel them through the existing Delivery Requests / Delivery Schedule workflow before closing the PO.')
    old = order.is_closed
    order.is_closed = value
    order.closed_version += 1
    order.updated_by = actor.id
    order.updated_at = utcnow()
    add_audit_event(module='operations', action='po_closed' if value else 'po_reopened',
        summary=f'PO {order.external_po_number} {"closed" if value else "reopened"}.',
        entity_type='operations_order', entity_id=order.id, actor_id=actor.id, reference=order.operations_ref,
        metadata={'operations_order_id': order.id, 'old': old, 'new': value, 'version': order.closed_version,
            'proposer_id': proposer_id or actor.id, 'approval_user_id': actor.id if proposer_id else None, 'remarks': reason})
    return True
