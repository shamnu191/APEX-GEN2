"""Read-only, permission-scoped Delivery Request action reminders.

Preferences use the existing versioned, user-owned presentation store. Pending
actions are selected and counted by PostgreSQL; no notification receipt or
request state is written when a reminder is read or dismissed.
"""
from __future__ import annotations

from flask import has_request_context, request, session, url_for
from sqlalchemy import and_, exists, false, func, or_, select

from SIERRA_HEALTHCARE.app.core import presentation_preferences
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from .models import DeliveryRequest, DeliveryRequestOffer
from .approval_models import DeliveryRequestApproval
from .approval_services import approval_permissions, full_request_scope_predicate, warehouse_approved_predicate

DEFAULT_MINUTES = 5


def alert_settings(user):
    stored = presentation_preferences.read(user, 'delivery_request_alert', 'interval')
    value = stored.get('minutes', DEFAULT_MINUTES)
    # An account that loses its administrator privilege immediately loses Never.
    if value is None and user.is_admin:
        minutes = None
    else:
        minutes = value if type(value) is int and 1 <= value <= 10 else DEFAULT_MINUTES
    version = stored.get('version', 0)
    return {'minutes': minutes, 'version': version if type(version) is int and version >= 0 else 0,
            'can_disable': bool(user.is_admin)}


def save_alert_settings(user, *, minutes, expected_version):
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.independent.database import target
    owner = db.session.get(User, user.id, populate_existing=True)
    if target() != 'healthcare' or owner is None or not owner.is_active or owner.access_status != 'ACTIVE' or owner.must_change_password:
        raise PermissionError('An active Sierra Healthcare account is required.')
    if minutes is None:
        if not owner.is_admin:
            raise PermissionError('Only an administrator may select Never for their own account.')
    elif type(minutes) is not int or not 1 <= minutes <= 10:
        raise ValueError('Delivery Request Alert Interval must be a whole number from 1 to 10 minutes.')
    return presentation_preferences.save(owner, 'delivery_request_alert', 'interval',
        {'minutes': minutes}, expected_version)


def actionable_predicate(user, group):
    """The same predicate powers the reminder and its complete queue link."""
    if not user.is_active or user.access_status != 'ACTIVE' or user.must_change_password:
        return false()
    permitted = full_request_scope_predicate(user)
    current_offer = exists(select(DeliveryRequestOffer.id).where(
        DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id,
        DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle)).correlate(DeliveryRequest)
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader
    no_booking = ~exists(select(OperationsBookingHeader.id).where(
        OperationsBookingHeader.source_delivery_request_id == DeliveryRequest.id)).correlate(DeliveryRequest)
    if group == 'asn':
        permissions = module_permissions(user, 'operations_asn_requests')
        if not permissions.view or not permissions.edit:
            return false()
        from .coordinator_models import pending_scope
        return pending_scope(user)
    if group == 'sales':
        permissions = module_permissions(user, 'operations_delivery_request')
        tracking = module_permissions(user, 'operations_order_tracking')
        if not permissions.view:
            return false()
        response = exists(select(DeliveryRequestOffer.id).where(
            DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id,
            DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle,
            DeliveryRequestOffer.status == 'AWAITING_RESPONSE',
            or_(DeliveryRequestOffer.expires_at.is_(None), DeliveryRequestOffer.expires_at > utcnow()))).correlate(DeliveryRequest)
        if not permissions.edit:
            response = false()
        returned = and_(DeliveryRequest.status == 'RETURNED_FOR_EDIT', ~current_offer, no_booking,
            exists(select(DeliveryRequestApproval.id).where(
                DeliveryRequestApproval.delivery_request_id == DeliveryRequest.id,
                DeliveryRequestApproval.status == 'RETURNED')).correlate(DeliveryRequest))
        if not tracking.view or not (permissions.edit or tracking.edit):
            returned = false()
        from ..operations.models import BookingQuantityReview as Review, OperationsBooking as Booking
        amendment = exists(select(Review.id).join(Booking,Booking.id==Review.booking_id).where(
            Review.request_id==DeliveryRequest.id, Review.status=='PENDING',
            DeliveryRequest.status=='ACCEPTED', Booking.status=='AWAITING_DELIVERY',
            Booking.source_workflow_cycle==DeliveryRequest.workflow_cycle)).correlate(DeliveryRequest)
        return and_(permitted, DeliveryRequest.requested_by_user_id == user.id,
            or_(and_(DeliveryRequest.status == 'AWAITING_REQUESTER_RESPONSE', response), returned,
                DeliveryRequest.status == 'ASN_EDIT_REQUIRED' if tracking.view and (permissions.edit or tracking.edit) else false(),
                amendment if permissions.edit else false()))
    if group == 'approval':
        permissions = approval_permissions(user)
        if not permissions['view'] or not any(permissions[key] for key in ('approve', 'reject', 'return_for_edit')):
            return false()
        return and_(permitted, ~current_offer, no_booking, DeliveryRequest.status == 'PENDING_DELIVERY_APPROVAL',
            exists(select(DeliveryRequestApproval.id).where(
                DeliveryRequestApproval.delivery_request_id == DeliveryRequest.id,
                DeliveryRequestApproval.status == 'PENDING')).correlate(DeliveryRequest))
    if group == 'warehouse':
        from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
        permissions = module_permissions(user, 'warehouse_delivery_requests')
        if not permissions.view or not permissions.edit or scope_for_user(user).restricted:
            return false()
        revision_offer = exists(select(DeliveryRequestOffer.id).where(
            DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id,
            DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle,
            DeliveryRequestOffer.status == 'CHANGES_REQUESTED')).correlate(DeliveryRequest)
        return and_(permitted, no_booking, warehouse_approved_predicate(), or_(
            and_(DeliveryRequest.status.in_(('PENDING', 'PENDING_WAREHOUSE_REVIEW')), ~current_offer),
            and_(DeliveryRequest.status == 'AWAITING_WAREHOUSE_REVISION', revision_offer)))
    return false()


_ATTENTION_QUEUES = {
    'sales': 'delivery_requests.operations_requests',
    'approval': 'delivery_requests.approval_list',
    'warehouse': 'delivery_requests.list_requests',
}


def attention_payload(user):
    """One authorized role count and its matching queue, never request details.

    Multi-role users see the context of their current module first, then their
    own requester decisions, approval work, or warehouse work. An open reminder
    pins its role on refresh so resolving that queue dismisses it, rather than
    silently replacing it with unrelated work. Context is a preference only;
    every aggregate and destination still uses the authoritative permissions.
    """
    settings = alert_settings(user)
    empty = {'ok': True, 'interval_minutes': settings['minutes'], 'total': 0,
             'context': None, 'message': '', 'url': None}
    if settings['minutes'] is None:
        return empty
    preferred = request.args.get('context') if has_request_context() else None
    preferred = preferred if preferred in _ATTENTION_QUEUES else None
    pinned = bool(preferred and has_request_context() and request.args.get('only_context') == '1')
    keys = (preferred,) if pinned else tuple(_ATTENTION_QUEUES)
    predicates = {key: actionable_predicate(user, key) for key in keys}
    # A single aggregate returns only counts. EXISTS predicates avoid fan-out
    # through items, batches, offers or notifications; DISTINCT explicitly keeps
    # each permanent Delivery Request identity counted once in its action queue.
    statement = select(*(func.count(func.distinct(DeliveryRequest.id)).filter(predicate).label(key)
        for key, predicate in predicates.items())).select_from(DeliveryRequest).where(or_(*predicates.values()))
    counts = db.session.execute(statement).mappings().one()
    order = ([preferred] if preferred else []) + [key for key in keys if key != preferred]
    selected = next((key for key in order if int(counts.get(key) or 0) > 0), None)
    if selected is None:
        return empty
    total = int(counts[selected])
    action = 'warehouse action' if selected == 'warehouse' else 'sales approval' if selected == 'approval' else 'sales action'
    message = f"Delivery {'request requires' if total == 1 else 'requests require'} your {action}."
    return {**empty, 'total': total, 'context': selected, 'message': message,
            'url': url_for(_ATTENTION_QUEUES[selected], attention=selected,
                           **({'status': 'PENDING'} if selected == 'approval' else {}))}


def _page_attention_context(rules):
    """Use existing route responsibilities, without inventing a new user role."""
    permission_keys = {key for key, _action in (rules or ())}
    if any(key.startswith('delivery_request_approval') for key in permission_keys):
        return 'approval'
    if 'warehouse_delivery_requests' in permission_keys:
        return 'warehouse'
    if permission_keys & {'operations_delivery_request', 'operations_order_tracking'}:
        return 'sales'
    if any(key.startswith('warehouse_') for key in permission_keys):
        return 'warehouse'
    return None


def client_config(user):
    from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
    from SIERRA_HEALTHCARE.app.core.permissions import endpoint_policy
    from SIERRA_HEALTHCARE.app.core.security import has_any_permission
    if (not getattr(user, 'is_authenticated', False) or not user.is_active or user.access_status != 'ACTIVE'
            or user.must_change_password or current_workspace() != 'healthcare' or session.get('workspace_choice_pending')
            or request.endpoint in {'auth.login', 'auth.logout', 'auth.choose_workspace', 'auth.enter_workspace', 'auth.no_access', 'auth.change_password'}):
        return None
    rules = endpoint_policy(request.endpoint, 'GET')
    if rules is not None and not has_any_permission(user, rules):
        return None
    permitted = (module_permissions(user, 'operations_delivery_request').edit
        or (module_permissions(user, 'operations_delivery_request').view
            and module_permissions(user, 'operations_order_tracking').edit)
        or module_permissions(user, 'warehouse_delivery_requests').edit
        or any(approval_permissions(user)[key] for key in ('approve', 'reject', 'return_for_edit')))
    if not permitted:
        return None
    context = _page_attention_context(rules)
    return {'user': str(user.id), 'workspace': 'healthcare',
        'url': url_for('delivery_requests.attention_required', **({'context': context} if context else {})),
        'minutes': alert_settings(user)['minutes']}
