"""Healthcare PO intake and shared recovery for original requester submissions. The replay receipt and DRQ share one commit."""
from uuid import UUID
from flask import current_app, flash, jsonify, request, url_for
from flask_login import current_user
from sqlalchemy import func, select

from ...core.security import module_permissions
from ...core.workflow_actions import HealthcareWorkflowAction, begin_action
from ...extensions import db
from .approval_services import full_request_scope_predicate
from .delivery_timing import requested_delivery_input
from .models import DeliveryRequest
from .return_navigation import sales_return_url
from .services import create_delivery_request, DeliveryRequestValidationError

KIND = "po_delivery_submit"
CHECK = "X-APEX-PO-Submission"


def submission_key(value):
    try:
        return str(UUID(str(value)))
    except ValueError:
        raise DeliveryRequestValidationError("Reopen this form to obtain a valid submission reference.") from None


def saved_reference(result, po_id=None):
    if not result or result.get('sales_po_id') != str(po_id or ''):
        raise PermissionError
    reference = db.session.scalar(select(DeliveryRequest.request_ref).where(
        DeliveryRequest.id == int(result['id']), DeliveryRequest.requested_by_user_id == current_user.id,
        full_request_scope_predicate(current_user)))
    if not reference:
        raise PermissionError
    return reference


def _success(reference, po_id):
    if po_id:
        destination = sales_return_url(po_id)
    elif module_permissions(current_user, "operations_delivery_request").view:
        destination = url_for('delivery_requests.operations_requests')
    else:
        destination = url_for('operations.order_tracking')
    message = f"Delivery Request {reference} submitted for Delivery Request Approval."
    flash(message, "success")
    return jsonify(ok=True, status='confirmed', reference=reference, message=message, redirect_url=destination)


def receipt(po_id=None):
    """A lost acknowledgement triggers one actor-scoped, read-only lookup.

    A locked action is indeterminate. Never treat it as permission to start a
    second request. A later retry uses the same unique actor/key and digest.
    """
    try:
        key = submission_key(request.headers.get(CHECK))
        lock = func.hashtextextended(f'healthcare-action:{current_user.id}:{key}', 0)
        if not db.session.scalar(select(func.pg_try_advisory_xact_lock(lock))):
            return jsonify(ok=True, status='pending')
        action = db.session.scalar(select(HealthcareWorkflowAction).where(
            HealthcareWorkflowAction.actor_id == current_user.id, HealthcareWorkflowAction.request_key == key))
        if action is None:
            return jsonify(ok=True, status='unconfirmed')
        if action.kind != KIND:
            raise PermissionError
        return _success(saved_reference(action.result, po_id), po_id)
    except (ValueError, PermissionError):
        return jsonify(ok=False, error="This submission could not be verified for your account."), 403


def submit(order=None):
    """Use the same canonical server validation for PO-first and Sales PO entry."""
    po_id = order.id if order is not None else None
    values = request.form
    try:
        keys = values.getlist("line_ids")
        if len(keys) != len(set(keys)):
            raise DeliveryRequestValidationError("Select each PO line only once.")
        selected = {key: values.get("required_qty_" + key, "") for key in keys}
        data = dict(requested_lines=selected, request_mode=values.get("request_mode"),
                    operations_order_id=po_id, remarks=values.get("remarks"),
                    delivery_location=values.get("delivery_location"),
                    po_number=order.external_po_number if order is not None else values.get("po_number"),
                    requested_delivery=requested_delivery_input(values))
        key = submission_key(values.get('request_key'))
        try:
            action, replay = begin_action(current_user, KIND, dict(request_key=key, **data))
        except ValueError as exc:
            raise DeliveryRequestValidationError("This submission reference was already used. Check My Delivery Requests before starting another request.") from exc
        if replay:
            reference = saved_reference(action.result, po_id)
        else:
            created = create_delivery_request(requested_by_user=current_user, commit=False, **data)
            reference = created.request_ref
            action.result = dict(id=str(created.id), sales_po_id=str(po_id or ''))
        db.session.commit()
    except DeliveryRequestValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 400
    except PermissionError:
        db.session.rollback()
        return jsonify(ok=False, error="Your access to this request changed. Refresh your access before continuing."), 403
    except Exception:
        db.session.rollback()
        current_app.logger.exception("PO Delivery confirmation failed for user %s", current_user.id)
        return jsonify(ok=False, error="Could not confirm this submission. Check its status before trying again."), 500
    return _success(reference, po_id)

