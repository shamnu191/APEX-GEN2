"""Controlled new approval cycles on existing rejected Healthcare requests.

The caller owns the transaction. A reopening never creates stock, bookings or
delivery movements, and no previous response is made active again.
"""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from .models import (DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer,
    DeliveryRequestReopening, DELIVERY_REQUEST_PENDING_APPROVAL,
    DELIVERY_REQUEST_REJECTED, DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE,
    current_cycle_offer)
from .approval_models import DeliveryRequestApproval
from .approval_services import (ApprovalConflict, ApprovalNotFound, ApprovalPermissionError,
    approval_load_options, has_full_request_scope, request_snapshot, request_fingerprint,
    validate_original_request, _event, _notify_approvers)
from .services import DeliveryRequestValidationError

REOPENABLE = frozenset({DELIVERY_REQUEST_REJECTED, DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE,
                      'REVIEW', 'NOT_DELIVERED'})
EXPIRED_DELIVERIES = frozenset({'REVIEW', 'NOT_DELIVERED'})


def _can_request(user):
    request = module_permissions(user, 'operations_delivery_request')
    sales = module_permissions(user, 'operations_order_tracking')
    return bool(user.is_active and user.access_status == 'ACTIVE' and not user.must_change_password and request.view
                and (request.edit or (sales.view and sales.edit)))


def can_reopen_request(user, row):
    row = getattr(row, 'request', row)
    allowed = bool(row and row.status in REOPENABLE and row.requested_by_user_id == user.id
                and _can_request(user) and (row.booking_header is None or row.status in EXPIRED_DELIVERIES or int(row.workflow_cycle) > 1)
                and has_full_request_scope(user, row))
    if allowed:
        try:
            _require_reopenable_fulfillment(row)
        except ApprovalConflict:
            return False
    return allowed


def rejection_reason(row):
    if row.status in EXPIRED_DELIVERIES:
        from .schedule_lifecycle import schedule_history
        event = next((event for event in schedule_history(row) if
            event.action in {'delivery_request_delivery_expired', 'delivery_request_not_delivered'}), None)
        return (event.event_metadata or {}).get('reason') if event else None
    if row.status == DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE:
        return row.warehouse_rejection_reason
    if row.approval is not None and row.approval.status == 'REJECTED':
        return row.approval.remarks
    return row.offer.rejection_reason if row.offer is not None else None


def reopening_timing(row):
    """Only ask for replacement dates when current canonical rules require it."""
    from .delivery_timing import requested_delivery_payload, parse_delivery_window
    saved = requested_delivery_payload(row)
    if row.asn_task and row.asn_task.source == 'REQUEST':
        from datetime import timedelta
        from apex_runtime.business_dates import today
        from .asn_intake import require_future
        earliest = (today() + timedelta(days=1)).isoformat()
        try:
            require_future(parse_delivery_window(saved))
        except ValueError as exc:
            return {'required': True, 'error': str(exc), 'current': saved, 'earliest': earliest}
        return {'required': False, 'error': None, 'current': saved, 'earliest': earliest}
    if row.status in EXPIRED_DELIVERIES:
        return {'required': True, 'error': 'Select a new future delivery date for the fresh allocation workflow.', 'current': saved}
    try:
        parse_delivery_window(saved)
    except ValueError as exc:
        return {'required': True, 'error': str(exc), 'current': saved}
    return {'required': False, 'error': None, 'current': saved}


def reopen_history(row, user):
    row = getattr(row, 'request', row)
    if int(getattr(row, 'workflow_cycle', 1) or 1) <= 1 or not has_full_request_scope(user, row):
        return []
    return list(db.session.scalars(select(DeliveryRequestReopening).where(
        DeliveryRequestReopening.delivery_request_id == row.id).options(
        joinedload(DeliveryRequestReopening.actor)).order_by(
        DeliveryRequestReopening.workflow_cycle.desc()).limit(100)))


def _require_no_fulfillment(row):
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBookingHeader
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut
    lines = select(DeliveryRequestLine.id).where(DeliveryRequestLine.delivery_request_id == row.id)
    headers = select(OperationsBookingHeader.id).where(OperationsBookingHeader.source_delivery_request_id == row.id)
    # A fresh approval cycle may itself be rejected. Its already released,
    # earlier expiry history must not make that new uncommitted cycle a dead
    # end. Current-cycle fulfillment still blocks rejected-request reopening.
    prior_expiry = int(row.workflow_cycle or 1) > 1 and db.session.scalar(select(DeliveryRequestReopening.id).where(
        DeliveryRequestReopening.delivery_request_id == row.id,
        DeliveryRequestReopening.previous_status.in_(EXPIRED_DELIVERIES)).limit(1)) is not None
    if prior_expiry:
        from .schedule_lifecycle import current_bookings
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryShipment
        from .models import DeliveryRequestOfferLine
        current_offer_lines = select(DeliveryRequestOfferLine.id).join(DeliveryRequestOffer,
            DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id).where(
            DeliveryRequestOffer.delivery_request_id == row.id, DeliveryRequestOffer.workflow_cycle == row.workflow_cycle)
        if (current_bookings(row) or db.session.scalar(select(DeliveryShipment.id).where(
                DeliveryShipment.delivery_request_offer_line_id.in_(current_offer_lines)).limit(1)) is not None
                or db.session.scalar(select(OperationsBooking.id).where(or_(
                    OperationsBooking.source_delivery_request_line_id.in_(lines),
                    OperationsBooking.booking_header_id.in_(headers)),
                    OperationsBooking.status == 'AWAITING_DELIVERY').limit(1)) is not None):
            raise ApprovalConflict('The current cycle has fulfillment or an earlier booking is still active. Complete its authorized reconciliation before reopening.')
        return
    # A confirmed physical movement is irreversible here, including legacy
    # child-level lineage. Remaining booking history requires its existing
    # reconciliation workflow and cannot be silently reused for a new cycle.
    if db.session.scalar(select(TransferOut.id).where(TransferOut.delivery_request_id == row.id).limit(1)) is not None:
        raise ApprovalConflict('This Delivery Request has delivery movement history and cannot be reopened.')
    if db.session.scalar(select(OperationsBooking.id).where(or_(
        OperationsBooking.source_delivery_request_line_id.in_(lines),
        OperationsBooking.booking_header_id.in_(headers))).limit(1)) is not None or row.booking_header is not None:
        raise ApprovalConflict('This Delivery Request has Booking or delivery history. Reconcile it through the existing fulfillment workflow; reopening cannot recreate its commitments.')


def _require_reopenable_fulfillment(row):
    if row.status not in EXPIRED_DELIVERIES:
        return _require_no_fulfillment(row)
    from .schedule_lifecycle import current_bookings
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import request_delivery_progress
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBatchAllocation
    bookings = current_bookings(row)
    if any(value.status == 'AWAITING_DELIVERY' for value in bookings):
        raise ApprovalConflict('Complete expiry of every outstanding booking before reopening this request.')
    if db.session.scalar(select(OperationsBatchAllocation.id).where(
        OperationsBatchAllocation.operations_booking_id.in_([value.id for value in bookings]),
        OperationsBatchAllocation.status == 'ACTIVE').limit(1)) is not None:
        raise ApprovalConflict('The old booking still has an active allocation. Complete its release before reopening.')
    if row.offer is None or row.offer.status != 'EXPIRED':
        raise ApprovalConflict('This request has no completed delivery expiry to reopen.')
    progress = request_delivery_progress(row, bookings=bookings)
    if progress['complete'] or not any(value['outstanding_qty'] > 0 for value in
        (*progress['bookings'], *progress['private_lines'])):
        raise ApprovalConflict('The original request has no outstanding undelivered quantity to reopen.')


def reopen_request(*, request_id, actor_user, reason, expected_cycle, requested_delivery=None):
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != 'healthcare':
        raise ApprovalPermissionError('Delivery Request reopening belongs to Sierra Healthcare.')
    actor = db.session.get(User, int(actor_user.id), populate_existing=True)
    if actor is None or not _can_request(actor):
        raise ApprovalPermissionError('Your account is not authorized to reopen Delivery Requests.')
    if not isinstance(reason, str) or not reason.strip():
        raise DeliveryRequestValidationError('Enter a Reopening Reason before confirming.')
    reason = reason.strip().replace('\r\n', '\n').replace('\r', '\n')
    if len(reason) > 2000:
        raise DeliveryRequestValidationError('Reopening Reason must be 2,000 characters or fewer.')
    if type(expected_cycle) is not int or expected_cycle < 1:
        raise DeliveryRequestValidationError('Reload the current Delivery Request before reopening it.')
    from .schedule_lifecycle import lock_schedule_sources
    lock_schedule_sources(request_id)
    from .locking import lock_request_po_scope
    lock_request_po_scope(request_id)
    row = db.session.scalar(select(DeliveryRequest).where(DeliveryRequest.id == request_id)
        .options(*approval_load_options()).with_for_update(of=DeliveryRequest)
        .execution_options(populate_existing=True))
    if row is None:
        raise ApprovalNotFound('Delivery Request not found.')
    if row.requested_by_user_id != actor.id:
        raise ApprovalPermissionError('Only the original requester may reopen this Delivery Request.')
    if not has_full_request_scope(actor, row):
        raise ApprovalPermissionError('This Delivery Request is outside your current authorized scope.')
    if row.status not in REOPENABLE or row.workflow_cycle != expected_cycle:
        raise ApprovalConflict('Only the current rejected or expired Delivery Request can be reopened once. Reload its latest status.')
    _require_reopenable_fulfillment(row)
    before = request_snapshot(row)
    previous = row.status
    previous_reason = rejection_reason(row)
    approval = db.session.scalar(select(DeliveryRequestApproval).where(
        DeliveryRequestApproval.delivery_request_id == row.id).with_for_update().execution_options(populate_existing=True))
    prior_approval = {'id': str(approval.id), 'status': approval.status, 'version': approval.version,
        'remarks': approval.remarks, 'reviewed_by_user_id': str(approval.reviewed_by_user_id) if approval.reviewed_by_user_id else None,
        'reviewed_at': approval.reviewed_at.isoformat() if approval.reviewed_at else None} if approval else None
    snapshot = {'request': before, 'approval': prior_approval,
        'warehouse_rejection': {'reason': row.warehouse_rejection_reason,
            'actor_id': str(row.warehouse_rejected_by_user_id) if row.warehouse_rejected_by_user_id else None,
            'actor_name': row.warehouse_rejected_by.username if row.warehouse_rejected_by else None,
            'business_time': format_business_datetime(row.warehouse_rejected_at) if row.warehouse_rejected_at else None,
            'at': row.warehouse_rejected_at.isoformat() if row.warehouse_rejected_at else None}}
    offer = db.session.scalar(select(DeliveryRequestOffer).where(
        DeliveryRequestOffer.delivery_request_id == row.id,
        DeliveryRequestOffer.workflow_cycle == row.workflow_cycle).with_for_update().execution_options(populate_existing=True))
    previous_offer_version = offer.version if offer else None
    if offer is not None:
        if offer.status in {'ACCEPTED', 'CONVERTED_TO_BOOKING'}:
            raise ApprovalConflict('An accepted Warehouse response cannot be reopened through rejected-request recovery.')
        if offer.status not in {'REJECTED', 'CANCELLED', 'AWAITING_RESPONSE', 'CHANGES_REQUESTED', 'EXPIRED'}:
            raise ApprovalConflict('The earlier Warehouse outcome is inconsistent with a rejected request and requires review before reopening.')
        from .offer_services import _lock_offer_graph, _release_offer_holds
        offer = _lock_offer_graph(offer.id)
        from .revisions import record_revision
        snapshot['offer'] = {'id': str(offer.id), 'reference': offer.offer_ref, 'version': offer.version,
            'cycle': offer.workflow_cycle, 'status': offer.status, 'rejection_reason': offer.rejection_reason,
            'responded_by_user_id': str(offer.responded_by_user_id) if offer.responded_by_user_id else None,
            'responded_at': offer.responded_at.isoformat() if offer.responded_at else None}
        record_revision(offer, 'REOPENED', actor.id, remarks=previous_reason)
        if offer.status == 'AWAITING_RESPONSE' or (offer.status == 'CHANGES_REQUESTED' and offer.inventory_removal_run_id is not None):
            _release_offer_holds(offer, terminal_status='REJECTED', request_status=previous,
                actor_id=actor.id, reason='Outstanding response holds released for controlled reopening: ' + reason)
    from .delivery_timing import parse_delivery_window, requested_delivery_payload, apply_requested_delivery
    try:
        timing = parse_delivery_window(requested_delivery if requested_delivery is not None else requested_delivery_payload(row))
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc
    if previous in EXPIRED_DELIVERIES:
        from SIERRA_HEALTHCARE.app.core.timezone import business_today
        if requested_delivery is None or timing['from'] <= business_today():
            raise DeliveryRequestValidationError('Choose a future delivery date before reopening the expired request.')
        from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import request_delivery_progress
        snapshot['expired_delivery_progress'] = request_delivery_progress(row)
    now = utcnow()
    apply_requested_delivery(row, timing)
    native_asn = row.asn_task and row.asn_task.source == 'REQUEST'
    row.workflow_cycle += 1
    if native_asn:
        from .coordinator import start_task
        start_task(row, actor)
    validate_original_request(row, actor)
    row.warehouse_rejection_reason = None
    row.warehouse_rejected_by_user_id = None
    row.warehouse_rejected_at = None
    row.updated_at = now
    if native_asn:
        # Preserve the old decision and its snapshots on their original cycle.
        # This new cycle has its own task and no new first approval.
        from .coordinator import submit_requester_asn
        submit_requester_asn(row, actor, remarks=reason)
    else:
        row.status = DELIVERY_REQUEST_PENDING_APPROVAL
        row.approval_required = True
        for line in row.lines:
            line.status = row.status
            line.updated_at = now
        if approval is None:
            approval = DeliveryRequestApproval(delivery_request=row, status='PENDING', version=1,
                request_fingerprint=request_fingerprint(row), submitted_by_user_id=actor.id, submitted_at=now)
            db.session.add(approval)
        else:
            approval.version += 1
            approval.status = 'PENDING'
            approval.request_fingerprint = request_fingerprint(row)
            approval.submitted_by_user_id, approval.submitted_at = actor.id, now
            approval.reviewed_by_user_id, approval.reviewed_at, approval.remarks = None, None, None
        db.session.flush()
        _event(row, approval, action='REOPENED', actor=actor, remarks=reason,
            previous_status=prior_approval['status'] if prior_approval else None, before=before)
    ref = next_reference('DRR')
    audit = add_audit_event(module='delivery_requests', action='delivery_request_reopened',
        summary=(f'{row.request_ref} reopened and sent to ASN Booking Request ({ref}).' if native_asn
                 else f'{row.request_ref} reopened for fresh Delivery Request Approval ({ref}).'),
        entity_type='delivery_request', entity_id=row.id, reference=ref, actor_id=actor.id,
        metadata={'request_ref': row.request_ref, 'workflow_cycle': row.workflow_cycle,
            'from_status': previous, 'to_status': row.status, 'reason': reason,
            'before': snapshot, 'after': request_snapshot(row), 'stock_reserved': False})
    db.session.flush()
    event = DeliveryRequestReopening(reopen_ref=ref, delivery_request_id=row.id,
        workflow_cycle=row.workflow_cycle, previous_status=previous, new_status=row.status,
        previous_rejection_reason=previous_reason, previous_offer_id=offer.id if offer else None,
        previous_offer_version=previous_offer_version, reason=reason, actor_id=actor.id,
        audit_event_id=audit.id, previous_snapshot=snapshot, created_at=now)
    db.session.add(event)
    if not native_asn:
        _notify_approvers(row, approval)
    db.session.flush()
    # The previous response graph is retained under its original IDs. The new
    # cycle has no response until Warehouse prepares and saves one explicitly.
    db.session.expire(row, ['offer'])
    return row, event
