"""Warehouse decisions on an unanswered Delivery Request.

Both Warehouse UI entry points invoke the same locked service.  The caller owns
commit/rollback; audit and requester notification participate in that transaction.
No stock, booking, Operations quantity or offer records are created or updated.
"""
from __future__ import annotations

from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DELIVERY_REQUEST_PENDING,
    DELIVERY_REQUEST_PENDING_WAREHOUSE,
    DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE,
    DeliveryRequest,
    current_cycle_offer,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.workflow_notifications import emit_event


class WarehouseRejectionError(ValueError):
    """Invalid reason or request payload (HTTP 400)."""


class WarehouseRejectionConflict(WarehouseRejectionError):
    """The canonical request state changed (HTTP 409)."""


class WarehouseRejectionNotFound(WarehouseRejectionError):
    """The canonical request does not exist (HTTP 404)."""


ELIGIBLE_STATES = frozenset({DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE})


def can_warehouse_reject(row, actor_user) -> bool:
    """Presentation hint only: the service repeats all checks under a row lock."""
    if row is None or actor_user is None:
        return False
    permissions = module_permissions(actor_user, "warehouse_delivery_requests")
    if (not actor_user.is_active or actor_user.access_status != "ACTIVE"
            or not permissions.view or not permissions.edit):
        return False
    if row.status not in ELIGIBLE_STATES or current_cycle_offer(row) is not None or row.booking_header is not None:
        return False
    if row.approval_required is not False and (row.approval is None or row.approval.status != "APPROVED"):
        return False
    return True


def reject_warehouse_delivery_request(*, request_id: int, actor_user, reason: str, expected_cycle=1):
    """Return (canonical row, changed). Identical committed retries are read-only.

    Lock ordering begins with the DRQ header, matching Warehouse response,
    requester cancellation and Celiac selection transaction boundaries. This
    serializes rejection against a competing stock-response submission.
    """
    if not isinstance(reason, str):
        raise WarehouseRejectionError("Please enter a reason for rejecting this Delivery Request.")
    reason = reason.strip().replace("\r\n", "\n").replace("\r", "\n")
    if not reason:
        raise WarehouseRejectionError("Please enter a reason for rejecting this Delivery Request.")
    if len(reason) > 2000:
        raise WarehouseRejectionError("Rejection Reason must be 2,000 characters or fewer.")

    actor, row = _locked_request(request_id, actor_user, expected_cycle)
    if row.status == DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE:
        if row.warehouse_rejected_by_user_id == actor.id and row.warehouse_rejection_reason == reason:
            return row, False
        raise WarehouseRejectionConflict("This request has already been rejected by Warehouse. Reload its history.")
    _check_pending(row)
    previous = row.status
    row.status = DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE
    row.warehouse_rejection_reason = reason
    row.warehouse_rejected_by_user_id = int(actor.id)
    row.warehouse_rejected_by = actor
    row.warehouse_rejected_at = utcnow()
    db.session.flush()
    add_audit_event(
        module="delivery_requests", action="warehouse_request_rejected",
        summary=f"Warehouse rejected Delivery Request {row.request_ref} before stock preparation.",
        entity_type="DELIVERY_REQUEST", entity_id=int(row.id), reference=row.request_ref,
        actor_id=int(actor.id),
        metadata={"from_status": previous, "to_status": DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE,
                  "rejection_reason": reason, "request_type": row.request_type,
                  "requested_by_user_id": str(row.requested_by_user_id),
                  "rejected_at": row.warehouse_rejected_at.isoformat()},
    )
    emit_event(
        event_code="DELIVERY_REQUEST_WAREHOUSE_REJECTED",
        user_ids=(int(row.requested_by_user_id),), permission_key="operations_delivery_request",
        capability="view", message=f"Delivery Request {row.request_ref} was rejected by Warehouse. Reason: {reason}",
        source_type="DELIVERY_REQUEST", source_id=int(row.id),
        target_action="DELIVERY_REQUESTER_REVIEW",
        event_key=f"delivery-request-warehouse-rejected:{row.id}:{row.workflow_cycle}", reference=row.request_ref,
    )
    return row, True


def _locked_request(request_id, actor_user, expected_cycle):
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != "healthcare":
        raise PermissionError("Warehouse Delivery Request review belongs to Sierra Healthcare.")
    actor = db.session.get(User, int(actor_user.id), populate_existing=True)
    if actor is None or not actor.is_active or actor.access_status != "ACTIVE":
        raise PermissionError("You do not have Warehouse permission to respond to Delivery Requests.")
    permissions = module_permissions(actor, "warehouse_delivery_requests")
    if not permissions.view or not permissions.edit:
        raise PermissionError("You do not have Warehouse permission to respond to Delivery Requests.")
    row = db.session.execute(select(DeliveryRequest).where(DeliveryRequest.id == int(request_id))
        .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if row is None:
        raise WarehouseRejectionNotFound("Delivery Request not found.")
    # Recheck entire canonical request's existing visibility; no partial-line
    # decision can reveal hidden Delivery Cost or another Sales area.
    from .approval_services import has_full_request_scope
    if not has_full_request_scope(actor, row):
        raise PermissionError("This Delivery Request is outside your authorized Warehouse scope.")
    if type(expected_cycle) is not int or expected_cycle != row.workflow_cycle:
        raise WarehouseRejectionConflict('This Delivery Request was reopened. Reload its current cycle before responding.')
    return actor, row


def _check_pending(row):
    if row.status not in ELIGIBLE_STATES or current_cycle_offer(row) is not None or row.booking_header is not None:
        raise WarehouseRejectionConflict("This Delivery Request is no longer eligible for a Warehouse decision. Reload its current status.")
    from .approval_services import assert_warehouse_approved
    try:
        assert_warehouse_approved(row)
    except ValueError as exc:
        raise WarehouseRejectionConflict(str(exc)) from exc


def confirm_delivered(*, request_id, actor_user, values):
    """Close a pending request with a reply. Never post or reconstruct a shipment."""
    from datetime import datetime
    from .models import WarehouseDeliveryConfirmation
    from apex_runtime.notification_changes import signal_closed_request

    actor, row = _locked_request(request_id, actor_user, values.get('workflow_cycle'))
    def field(key, size):
        text = values.get(key, '')
        if not isinstance(text, str) or len(text.strip()) > size or '\x00' in text:
            raise WarehouseRejectionError('Check ' + key.replace('_', ' ') + '.')
        return text.strip() or None
    number = field('invoice_number', 200)
    remarks = field('remarks', 2000)
    day = field('delivery_date', 10)
    if not (day or number or remarks):
        raise WarehouseRejectionError('Enter an invoice number, a delivery date or remarks.')
    if day:
        try:
            if len(day)!=10 or not day.isascii():
                raise ValueError
            day = datetime.strptime(day, '%d-%m-%Y').date()
        except ValueError:
            raise WarehouseRejectionError('Enter a valid delivery date in DD-MM-YYYY format.') from None
    if row.status == 'DELIVERED':
        saved = row.warehouse_confirmation
        if saved and (saved.actor_id, saved.invoice_number, saved.delivery_date, saved.remarks) == (
                actor.id, number, day, remarks):
            return row, False
        raise WarehouseRejectionConflict('A delivery confirmation already exists for this request.')
    _check_pending(row)
    previous = row.status
    reply = WarehouseDeliveryConfirmation(request_id=row.id, workflow_cycle=row.workflow_cycle,
        actor_id=actor.id, confirmed_at=utcnow(), invoice_number=number, delivery_date=day, remarks=remarks)
    signal_closed_request(db.session, row.id)
    row.status = 'DELIVERED'
    db.session.add(reply)
    db.session.flush()
    add_audit_event(module='delivery_requests', action='warehouse_delivery_confirmed',
        summary=f'Warehouse confirmed Delivery Request {row.request_ref} as delivered.',
        entity_type='DELIVERY_REQUEST', entity_id=row.id, reference=row.request_ref, actor_id=actor.id,
        metadata=dict(confirmation_id=str(reply.id), cycle=str(row.workflow_cycle),
            from_status=previous,to_status=row.status, invoice_number=number, remarks=remarks,
            delivery_date=day.isoformat() if day else None, confirmed_at=reply.confirmed_at.isoformat()))
    emit_event(event_code='DELIVERY_REQUEST_WAREHOUSE_DELIVERED',
        user_ids=(int(row.requested_by_user_id),), permission_key='operations_delivery_request',
        capability='view', message=f'Delivery Request {row.request_ref} was confirmed delivered by Warehouse.',
        source_type='DELIVERY_REQUEST', source_id=int(row.id), target_action='DELIVERY_REQUESTER_REVIEW',
        event_key=f'delivery-request-warehouse-delivered:{row.id}:{row.workflow_cycle}', reference=row.request_ref)
    return row, True
