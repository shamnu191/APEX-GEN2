"""Factory review decisions on the canonical PO, inside shared transactions."""
from __future__ import annotations

from SIERRA_LIFE.app.independent.tokens import business_signing_key

from hashlib import sha256
import json

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import case, func, select

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.models import User
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.procurement.confirmation_queries import confirmation_lines_statement
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import ConfirmationConflictError, ConfirmationValidationError, idempotency_key
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrderLine
from .lifecycle_models import FactoryOrderAction, FactoryOrderRequest
from .routing import authorized_factory_po, factory_lines_statement

REVIEW_LABELS = {"NEW": "Awaiting Factory Review", "ACCEPTED": "Accepted", "REJECTED": "Rejected by Factory",
                 "EDIT_REQUESTED": "Returned for Edit", "RECONFIRMATION": "Awaiting Factory Review"}


def request_record(po_id, *, lock=False):
    statement = select(FactoryOrderRequest).where(FactoryOrderRequest.purchase_order_id == int(po_id))
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return db.session.execute(statement).scalar_one_or_none()


def ensure_factory_request(po, actor_id=None, document_version=None):
    """Create at most one request while the caller holds the canonical PO lock.

    Existing quantities/answers are never copied or relabelled as acceptance.
    Migration-created historical requests retain requires_dispatch=False.
    """
    row = request_record(po.id, lock=True)
    if row is None:
        row = FactoryOrderRequest(purchase_order_id=po.id,
            document_version=int(document_version or po.issued_version or po.document_version),
            review_status="NEW", requires_dispatch=True, updated_by=actor_id)
        db.session.add(row)
        db.session.flush()
    return row


def _digest(values):
    return sha256(json.dumps(values, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def mark_internal_issue(po, actor_id, version, document_id=None, *, correction=False):
    """Record an issued version; placement/amendment/resend owns the commit."""
    row = ensure_factory_request(po, actor_id, version)
    key = f"internal-issue:{int(version)}"
    previous = db.session.execute(select(FactoryOrderAction).where(
        FactoryOrderAction.factory_order_request_id == row.id,
        FactoryOrderAction.request_key == key)).scalar_one_or_none()
    if previous is not None:
        return row
    before = row.review_status
    row.document_version = int(version)
    row.review_status = "RECONFIRMATION" if correction or before in {"REJECTED", "EDIT_REQUESTED"} else "NEW"
    row.updated_by = actor_id
    row.updated_at = utcnow()
    action = FactoryOrderAction(factory_order_request_id=row.id, document_version=int(version),
        action="INTERNAL_ISSUE", previous_status=before, current_status=row.review_status,
        actor_id=actor_id, request_key=key, payload_sha256=_digest({"po_id": int(po.id), "version": int(version)}))
    db.session.add(action)
    db.session.flush()
    add_audit_event(module="factory", action="factory_internal_order_issued",
        summary=f"{po.po_ref} version {int(version)} made available internally to Factory.",
        entity_type="factory_order_request", entity_id=row.id, reference=po.po_ref, actor_id=actor_id,
        metadata={"purchase_order_id": int(po.id), "factory_order_request_id": int(row.id),
                  "document_version": int(version), "document_id": document_id,
                  "previous_review_status": before, "review_status": row.review_status,
                  "correction": bool(correction)})
    return row


def canonical_response_counts(po_id):
    eligible = factory_lines_statement(po_ids=(int(po_id),)).with_only_columns(PurchaseOrderLine.id)
    quantities = confirmation_lines_statement((int(po_id),)).where(PurchaseOrderLine.id.in_(eligible)).subquery()
    value = db.session.execute(select(
        func.coalesce(func.sum(case(((quantities.c.ordered > 0) & quantities.c.responded, 1), else_=0)), 0),
        func.coalesce(func.sum(case(((quantities.c.ordered > 0) & ~quantities.c.responded, 1), else_=0)), 0),
    )).one()
    return {"answered": int(value[0]), "waiting": int(value[1]), "fully_responded": int(value[0]) > 0 and int(value[1]) == 0}


def needs_internal_resend(po):
    return int(po.document_version or 1) > int(po.issued_version or 0)


def require_current_factory_review(po, actor=None, *, accepted=True):
    """Authoritative action gate; the caller must already authorize PO scope."""
    if po.status == "CANCELLED":
        raise ConfirmationValidationError("This Purchase Order is cancelled.")
    if needs_internal_resend(po):
        raise ConfirmationConflictError("Procurement has changed this Purchase Order. Wait for the current version to be resent internally.")
    row = request_record(po.id, lock=True)
    if row and int(row.document_version) != int(po.issued_version):
        raise ConfirmationConflictError("The Factory request version changed. Reopen the current order.")
    if row and row.review_status in {"REJECTED", "EDIT_REQUESTED"}:
        raise ConfirmationConflictError("This order is awaiting Procurement correction and internal resend.")
    if accepted and (not row or row.review_status != "ACCEPTED"):
        # Historic/current canonical responses are already submitted business
        # records. Their read-only summary and explicit revision/dispatch remain
        # available without inventing a past Accept actor or event.
        if not canonical_response_counts(po.id)["fully_responded"]:
            raise ConfirmationValidationError("Accept the current Purchase Order before entering its Factory response.")
        if row and row.review_status == "RECONFIRMATION":
            raise ConfirmationValidationError("Accept the corrected Purchase Order before proceeding.")
    return row


def _workflow_state(po, actor_id, row=None):
    from SIERRA_LIFE.app.modules.procurement.supplier_order import current_supplier_order_snapshot
    row = request_record(po.id) if row is None else row
    return {"po_id": int(po.id), "actor_id": int(actor_id), "document_version": int(po.document_version),
            "issued_version": int(po.issued_version),
            "request_id": int(row.id) if row else None,
            "review_status": row.review_status if row else "NEW",
            "review_updated_at": row.updated_at.isoformat() if row else None,
            "source_state": current_supplier_order_snapshot(po.id).state_token}


def factory_workflow_token(po, actor_id):
    return URLSafeTimedSerializer(business_signing_key(), salt="factory-review-0121").dumps(_workflow_state(po, actor_id))


def validate_workflow_token(po, actor_id, token):
    try:
        value = URLSafeTimedSerializer(business_signing_key(), salt="factory-review-0121").loads(token, max_age=3600)
    except (BadSignature, SignatureExpired, TypeError):
        raise ConfirmationConflictError("Reopen the Factory order before submitting this action.") from None
    if value != _workflow_state(po, actor_id):
        raise ConfirmationConflictError("The Purchase Order or Factory decision changed. Reopen it and review the current version; nothing was saved.")


def _notify_procurement(po, action, actor_id):
    # A received Healthcare order is owned here, but its requester notifications
    # belong in Healthcare. The signed transactional outbox/inbox already creates
    # them there. A synchronous identity/admins lookup here used to roll back
    # otherwise valid Accept and Reject decisions when Healthcare was unavailable.
    from .synchronization import intercompany_customer_order
    if intercompany_customer_order(po.id) is not None:
        return
    from SIERRA_LIFE.app.modules.notifications.services import emit_event, emit_permission_event
    code = {"ACCEPT": "FACTORY_ORDER_ACCEPTED", "REJECT": "FACTORY_ORDER_REJECTED",
            "SEND_FOR_EDIT": "FACTORY_ORDER_EDIT_REQUESTED"}[action.action]
    label = {"ACCEPT": "accepted", "REJECT": "rejected", "SEND_FOR_EDIT": "returned for edit"}[action.action]
    values = dict(event_code=code, message=f"{po.po_ref}: Factory {label} version {action.document_version}." +
        (f" {action.remarks}" if action.remarks else ""), source_type="PURCHASE_ORDER", source_id=po.id,
        event_key=f"factory-order-action:{action.id}", reference=po.po_ref, actor_user_id=actor_id)
    if action.action == "SEND_FOR_EDIT":
        from SIERRA_LIFE.app.modules.procurement.returned_editor import requester_can_edit
        requester = db.session.get(User, po.requester_id) if po.requester_id else None
        target = "PROCUREMENT_RETURNED_ORDER" if requester and requester_can_edit(requester, po) else "PROCUREMENT_MY_ORDER"
        emit_event(**values, user_ids=(po.requester_id,), permission_key="procurement_my_orders", target_action=target)
        if po.created_by and po.created_by != po.requester_id:
            emit_event(**values, user_ids=(po.created_by,), permission_key="procurement_my_orders", target_action="PROCUREMENT_MY_ORDER")
    else:
        emit_event(**values, user_ids=(po.requester_id, po.created_by), permission_key="procurement_my_orders",
                   target_action="PROCUREMENT_MY_ORDER")
    emit_permission_event(**values, permission_key="procurement_purchase_orders", capability="edit",
        exclude_user_ids=(po.requester_id, po.created_by), target_action="PROCUREMENT_ORDER")


def apply_factory_decision(*, po_id, actor_id, action, remarks, request_key, workflow_token):
    action = str(action or "").upper()
    if action not in {"ACCEPT", "REJECT", "SEND_FOR_EDIT"}:
        raise ConfirmationValidationError("Choose Accept, Reject or Send for Edit.")
    reason = str(remarks or "").strip()
    if len(reason) > 2000:
        raise ConfirmationValidationError("Remarks must be at most 2,000 characters.")
    if action in {"REJECT", "SEND_FOR_EDIT"} and not reason:
        raise ConfirmationValidationError("A rejection reason is required." if action == "REJECT" else "Explain the required changes before sending this order for edit.")
    key = idempotency_key(request_key)
    digest = _digest({"po_id": str(po_id), "actor_id": str(actor_id), "action": action,
                      "remarks": reason, "workflow_token": workflow_token})
    try:
        actor = db.session.get(User, int(actor_id))
        po = authorized_factory_po(actor, po_id, edit=True, lock=True)
        from .departments import require_parent_decision_scope
        from .synchronization import require_customer_identity
        require_parent_decision_scope(actor, po, action)
        require_customer_identity(po)
        row = request_record(po.id, lock=True)
        previous = db.session.execute(select(FactoryOrderAction).where(
            FactoryOrderAction.factory_order_request_id == row.id,
            FactoryOrderAction.request_key == key)).scalar_one_or_none() if row else None
        if previous is not None:
            if previous.actor_id != int(actor_id) or previous.payload_sha256 != digest:
                raise ConfirmationConflictError("This action token was already used for a different decision. Reopen the order.")
            db.session.commit()
            return previous, True
        validate_workflow_token(po, actor_id, workflow_token)
        require_current_factory_review(po, actor, accepted=False)
        if row and row.review_status == "ACCEPTED" and action == "ACCEPT":
            raise ConfirmationConflictError("This version is already accepted. Continue with its current response form.")
        response_counts = canonical_response_counts(po.id)
        if action == "REJECT" and response_counts["answered"]:
            raise ConfirmationConflictError("This order already has departmental commitments. Review or revise the affected PO lines; a parent rejection cannot reject other departments' saved responses.")
        if response_counts["fully_responded"] and not (row and row.review_status == "RECONFIRMATION"):
            raise ConfirmationConflictError("This order already has submitted responses. Open Confirmed Orders and use Edit Confirmation for an authorized revision.")
        if action in {"REJECT", "SEND_FOR_EDIT"}:
            from .proposals import invalidate_factory_proposals
            invalidate_factory_proposals(po, actor_id, reason)
        row = ensure_factory_request(po, actor_id)
        before = row.review_status
        row.review_status = {"ACCEPT": "ACCEPTED", "REJECT": "REJECTED", "SEND_FOR_EDIT": "EDIT_REQUESTED"}[action]
        row.updated_by = actor_id
        row.updated_at = utcnow()
        saved = FactoryOrderAction(factory_order_request_id=row.id, document_version=int(po.issued_version),
            action=action, previous_status=before, current_status=row.review_status, remarks=reason or None,
            actor_id=actor_id, request_key=key, payload_sha256=digest)
        db.session.add(saved)
        db.session.flush()
        from .references import factory_order_references
        add_audit_event(module="factory", action="factory_" + action.lower(),
            summary=f"{po.po_ref}: {REVIEW_LABELS[row.review_status]} (version {po.issued_version}).",
            entity_type="factory_order_request", entity_id=row.id, reference=po.po_ref, actor_id=actor_id,
            metadata={**factory_order_references(po), "purchase_order_id": int(po.id), "document_version": int(po.issued_version),
                      "action_id": int(saved.id), "previous_review_status": before,
                      "review_status": row.review_status, "remarks": reason or None})
        _notify_procurement(po, saved, actor_id)
        db.session.commit()
        return saved, False
    except Exception:
        db.session.rollback()
        raise


def review_payload(po):
    row = request_record(po.id)
    status = row.review_status if row else "NEW"
    latest = db.session.execute(select(FactoryOrderAction).where(
        FactoryOrderAction.factory_order_request_id == row.id,
        FactoryOrderAction.action.in_(("REJECT", "SEND_FOR_EDIT")))
        .order_by(FactoryOrderAction.created_at.desc(), FactoryOrderAction.id.desc()).limit(1)).scalar_one_or_none() if row else None
    return {"id": str(row.id) if row else None, "review_status": status, "review_label": REVIEW_LABELS[status],
            "document_version": int(row.document_version) if row else int(po.issued_version),
            "needs_internal_resend": needs_internal_resend(po),
            "requires_dispatch": bool(row.requires_dispatch) if row else False,
            "remarks": latest.remarks if latest else None,
            "remarks_version": int(latest.document_version) if latest else None}
