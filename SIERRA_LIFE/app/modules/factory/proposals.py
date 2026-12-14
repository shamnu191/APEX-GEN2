"""Atomic requester decisions for Factory quantity deviations.

Factory submits a proposal. Only the original authorized requester can accept
it into the existing supplier ledger. Every transition uses the shared session,
locks the canonical PO first and preserves the submitted values in history.
"""
from __future__ import annotations

from SIERRA_LIFE.app.independent.tokens import business_signing_key

from hashlib import sha256
import json

from flask import current_app, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.models import User
from SIERRA_LIFE.app.core.security import module_permissions
from SIERRA_LIFE.app.core.workspaces import workspace_url_for
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import ConfirmationConflictError, ConfirmationValidationError, exact_qty, idempotency_key
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine
from SIERRA_LIFE.app.modules.procurement.local_routing import is_sierra_supplier
from .proposal_models import FactoryQuantityDecision, FactoryQuantityProposal, FactoryQuantityProposalLine

PROPOSAL_LABELS = {"PENDING": "Awaiting Requester Confirmation", "APPROVED": "Approved",
    "REJECTED": "Factory Response Rejected", "CHANGES_REQUESTED": "Factory Response Changes Requested",
    "SUPERSEDED": "Superseded by PO Correction"}


def _active_actor(actor):
    return bool(actor and actor.is_active and getattr(actor, "access_status", "ACTIVE") == "ACTIVE")


def can_decide_factory_proposal(actor, po):
    # Admin or Supervisor visibility does not substitute another person for the
    # original requester. Permissions and ownership are required together.
    return bool(_active_actor(actor) and int(po.requester_id or 0) == int(actor.id) and
        any(module_permissions(actor, key).edit for key in ("procurement_my_orders", "procurement_create_po", "procurement_purchase_orders")))


def authorized_proposal_po(actor, po_id, *, decide=False, lock=False):
    try: identifier = exact_qty(po_id, "Purchase Order", positive=True)
    except ValueError as exc: raise LookupError("Purchase Order was not found.") from exc
    if not _active_actor(actor): raise PermissionError("Factory proposal access is not authorized.")
    stmt = select(PurchaseOrder).where(PurchaseOrder.id == identifier)
    if decide:
        if not any(module_permissions(actor, key).edit for key in ("procurement_my_orders", "procurement_create_po", "procurement_purchase_orders")):
            raise PermissionError("Only the original authorized requester may decide this Factory proposal.")
        stmt = stmt.where(PurchaseOrder.requester_id == int(actor.id))
    else:
        from SIERRA_LIFE.app.modules.delivery_requests.access import order_request_owner_ids
        from .routing import CONFIRMED_PERMISSION, FACTORY_PERMISSION, factory_lines_statement
        procurement_view = any(module_permissions(actor, key).view for key in
            ("procurement_purchase_orders", "procurement_pending_orders", "procurement_open_orders", "procurement_shortfall_orders"))
        if not procurement_view:
            scopes = []
            if any(module_permissions(actor, key).edit for key in
                   ("procurement_my_orders", "procurement_create_po", "procurement_purchase_orders")):
                scopes.append(PurchaseOrder.requester_id == int(actor.id))
            if module_permissions(actor, "procurement_my_orders").view:
                scopes.append(PurchaseOrder.requester_id.in_(order_request_owner_ids(actor)))
            if any(module_permissions(actor, key).view for key in (FACTORY_PERMISSION, CONFIRMED_PERMISSION)):
                scopes.append(exists(factory_lines_statement(actor, po_ids=(identifier,)).with_only_columns(PurchaseOrderLine.id)))
            if not scopes: raise PermissionError("Factory proposal access is not authorized.")
            from sqlalchemy import or_
            stmt = stmt.where(or_(*scopes))
    if lock: stmt = stmt.with_for_update().execution_options(populate_existing=True)
    po = db.session.scalar(stmt)
    if po is None: raise PermissionError("This Purchase Order is outside your authorized requester or Factory scope.")
    if not is_sierra_supplier(po.supplier):
        raise PermissionError("This Purchase Order does not use the Sierra Factory workflow.")
    return po


def current_proposals_for_lines(line_ids, *, lock=False):
    ids = tuple(int(value) for value in line_ids)
    if not ids: return {}
    stmt = select(FactoryQuantityProposalLine, FactoryQuantityProposal).join(FactoryQuantityProposal,
        FactoryQuantityProposal.id == FactoryQuantityProposalLine.proposal_id).where(
        FactoryQuantityProposalLine.purchase_order_line_id.in_(ids), FactoryQuantityProposalLine.is_current.is_(True))
    if lock: stmt = stmt.order_by(FactoryQuantityProposalLine.purchase_order_line_id).with_for_update().execution_options(populate_existing=True)
    return {int(line.purchase_order_line_id): (line, proposal) for line, proposal in db.session.execute(stmt)}


def pending_proposal_exists(po_id):
    return exists(select(FactoryQuantityProposal.id).where(FactoryQuantityProposal.purchase_order_id == po_id,
        FactoryQuantityProposal.status == "PENDING"))


def ensure_selected_proposals_resolved(line_ids):
    current = current_proposals_for_lines(line_ids, lock=True)
    if any(proposal.status == "PENDING" for _, proposal in current.values()):
        raise ConfirmationConflictError("A selected line is awaiting requester confirmation. Wait for the requester decision before revising it.")
    return current


def retire_current_proposal_lines(line_ids):
    current = ensure_selected_proposals_resolved(line_ids)
    for row, _ in current.values(): row.is_current = False
    db.session.flush()


def stage_factory_proposal(*, po, actor_id, proposed, request_key, payload_sha256, remarks, state):
    from .lifecycle import ensure_factory_request
    from .departments import require_department_lines
    from .synchronization import require_customer_identity
    actor = db.session.get(User, int(actor_id))
    assignments = {row.purchase_order_line_id: row.department_code
        for row in require_department_lines(actor, po.id, proposed)}
    require_customer_identity(po, proposed)
    request = ensure_factory_request(po, actor_id)
    retire_current_proposal_lines(proposed)
    now = utcnow()
    proposal = FactoryQuantityProposal(purchase_order_id=po.id, factory_order_request_id=request.id,
        document_version=int(po.issued_version), submitted_by=actor_id, request_key=request_key,
        payload_sha256=payload_sha256, remarks=remarks or None, status="PENDING", created_at=now, updated_at=now)
    from .approval_policy import customer_proposal_change_type
    for line_id, value in proposed.items():
        old = state["by_line"].get(line_id)
        proposal.lines.append(FactoryQuantityProposalLine(purchase_order_id=po.id, purchase_order_line_id=line_id,
            active_ordered_qty=state["quantities"][line_id], proposed_qty=value["quantity"],
            proposal_change_type=customer_proposal_change_type(po, state, line_id, value), proposed_eta=value["eta"],
            proposed_remarks=value["remarks"], previous_confirmed_qty=int(old.approved_qty) if old else 0,
            previous_response_recorded=bool(old.response_recorded) if old else False,
            previous_response_updated_at=old.updated_at if old else None, is_current=True))
    db.session.add(proposal); db.session.flush()
    request.updated_by = actor_id; request.updated_at = now
    from .references import factory_order_references
    add_audit_event(module="factory", action="factory_quantity_proposed",
        summary=f"{po.po_ref}: {len(proposed)} quantity difference(s) awaiting requester confirmation.",
        entity_type="factory_quantity_proposal", entity_id=proposal.id, reference=po.po_ref, actor_id=actor_id,
        metadata={**factory_order_references(po), "purchase_order_id": po.id, "proposal_id": proposal.id,
            "previous_status": "FACTORY_RESPONSE", "current_status": "AWAITING_REQUESTER_CONFIRMATION",
            "document_version": int(po.issued_version), "remarks": remarks or None,
            "lines": [{"purchase_order_line_id": row.purchase_order_line_id,
                "department_code": assignments.get(row.purchase_order_line_id),
                "active_ordered_qty": int(row.active_ordered_qty), "proposed_qty": int(row.proposed_qty),
                "proposal_change_type": row.proposal_change_type,
                "previous_accepted_qty": int(row.previous_confirmed_qty) if row.previous_response_recorded else None,
                "eta": row.proposed_eta.isoformat() if row.proposed_eta else None} for row in proposal.lines]})
    from .synchronization import intercompany_customer_order
    if intercompany_customer_order(po.id) is not None:
        return proposal  # Healthcare inbox owns the customer approval notification.
    from SIERRA_LIFE.app.modules.notifications.services import emit_event
    emit_event(event_code="FACTORY_QUANTITY_APPROVAL_REQUIRED", user_ids=(po.requester_id,),
        message=f"{po.po_ref}: Awaiting Requester Confirmation — review {len(proposed)} Factory quantity difference(s).",
        source_type="FACTORY_QUANTITY_PROPOSAL", source_id=proposal.id, target_action="FACTORY_QUANTITY_PROPOSAL",
        event_key=f"factory-quantity-proposal:{proposal.id}", reference=po.po_ref, actor_user_id=actor_id)
    return proposal


def invalidate_factory_proposals(po, actor_id, reason):
    """Caller holds PO lock and commits the correction atomically with this history."""
    rows = list(db.session.scalars(select(FactoryQuantityProposal).where(
        FactoryQuantityProposal.purchase_order_id == po.id, FactoryQuantityProposal.status == "PENDING")
        .order_by(FactoryQuantityProposal.id).with_for_update().execution_options(populate_existing=True)))
    current = list(db.session.scalars(select(FactoryQuantityProposalLine).where(
        FactoryQuantityProposalLine.purchase_order_id == po.id, FactoryQuantityProposalLine.is_current.is_(True))
        .order_by(FactoryQuantityProposalLine.purchase_order_line_id).with_for_update()))
    now = utcnow()
    for row in current: row.is_current = False
    for proposal in rows:
        proposal.status = "SUPERSEDED"; proposal.updated_at = now
        add_audit_event(module="factory", action="factory_quantity_proposal_superseded",
            summary=f"{po.po_ref}: pending Factory proposal superseded by an authorized PO correction.",
            entity_type="factory_quantity_proposal", entity_id=proposal.id, reference=po.po_ref, actor_id=actor_id,
            metadata={"purchase_order_id": po.id, "proposal_id": proposal.id, "previous_status": "PENDING",
                "current_status": "SUPERSEDED", "reason": str(reason or "PO correction"), "accepted_response_changed": False})
    return len(rows)


def _decision_state(po, proposal, actor_id):
    from SIERRA_LIFE.app.modules.procurement.supplier_order import current_supplier_order_snapshot
    from .lifecycle import request_record
    factory_request = request_record(po.id)
    return {"po_id": str(po.id), "proposal_id": str(proposal.id), "actor_id": str(actor_id),
        "document_version": int(po.document_version), "issued_version": int(po.issued_version),
        "proposal_status": proposal.status, "proposal_updated_at": proposal.updated_at.isoformat(),
        "factory_review": factory_request.review_status if factory_request else None,
        "factory_updated_at": factory_request.updated_at.isoformat() if factory_request else None,
        "source_state": current_supplier_order_snapshot(po.id).state_token}


def proposal_decision_token(po, proposal, actor_id):
    return URLSafeTimedSerializer(business_signing_key(), salt="factory-requester-0122").dumps(_decision_state(po, proposal, actor_id))


def _validate_decision_token(po, proposal, actor_id, token):
    try: value = URLSafeTimedSerializer(business_signing_key(), salt="factory-requester-0122").loads(token, max_age=3600)
    except (BadSignature, SignatureExpired, TypeError):
        raise ConfirmationConflictError("Reopen this Factory proposal before deciding it.") from None
    if value != _decision_state(po, proposal, actor_id):
        raise ConfirmationConflictError("The PO, response or Factory proposal changed. Reopen it and review the current values; nothing was applied.")


def proposal_document_version_is_current(po, proposal):
    """A display-only refresh cannot strand an otherwise unchanged proposal.

    Only a complete consecutive chain of explicitly identified legacy active-
    quantity PDF refreshes qualifies. Real amendments, cancellations, corrections,
    unissued drafts and missing document versions still require a new proposal.
    The caller separately checks fresh tokens, active Quantity and accepted responses.
    """
    current = int(po.issued_version)
    previous = int(proposal.document_version)
    if int(po.document_version) != current or previous > current:
        return False
    if previous == current:
        return True
    from .document_models import FactoryPurchaseOrderDocument
    from .documents import document_source_sha256
    records = select(FactoryPurchaseOrderDocument.id, FactoryPurchaseOrderDocument.generation_reason).where(
        FactoryPurchaseOrderDocument.purchase_order_id == po.id,
        FactoryPurchaseOrderDocument.document_version > previous,
        FactoryPurchaseOrderDocument.document_version <= current)
    docs = records.subquery("proposal_metadata_refresh_versions")
    count, different = db.session.execute(select(func.count(docs.c.id),
        func.count(docs.c.id).filter(docs.c.generation_reason != "LEGACY_ACTIVE_QTY_REFRESH"))).one()
    if int(count) != current - previous or int(different):
        return False
    latest = db.session.scalar(select(FactoryPurchaseOrderDocument.source_sha256).where(
        FactoryPurchaseOrderDocument.purchase_order_id == po.id,
        FactoryPurchaseOrderDocument.document_version == current))
    return latest == document_source_sha256(po, version=current)


def decide_factory_proposal(*, proposal_id, actor_id, decision, remarks, request_key, state_token):
    from SIERRA_LIFE.app.independent.database import target
    if target() == "life":
        raise PermissionError("Customer approval must be recorded by the authorized requester in Sierra Healthcare and received through the signed integration.")
    proposal_id = exact_qty(proposal_id, "Factory Proposal", positive=True)
    decision = str(decision or "").upper()
    if decision not in {"APPROVE", "REJECT", "REQUEST_CHANGES"}:
        raise ConfirmationValidationError("Choose Approve, Reject or Request Changes.")
    reason = str(remarks or "").strip()
    if len(reason) > 2000 or (decision != "APPROVE" and not reason):
        raise ConfirmationValidationError("Remarks are required for Reject and Request Changes and must be at most 2,000 characters.")
    key = idempotency_key(request_key)
    digest = sha256(json.dumps({"proposal_id": str(proposal_id), "actor_id": str(actor_id), "decision": decision,
        "remarks": reason, "state_token": state_token}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    try:
        actor = db.session.get(User, int(actor_id))
        po_id = db.session.scalar(select(FactoryQuantityProposal.purchase_order_id).where(FactoryQuantityProposal.id == proposal_id))
        if po_id is None: raise LookupError("Factory proposal was not found.")
        po = authorized_proposal_po(actor, po_id, decide=True, lock=True)
        proposal = db.session.scalar(select(FactoryQuantityProposal).where(FactoryQuantityProposal.id == proposal_id,
            FactoryQuantityProposal.purchase_order_id == po.id).with_for_update().execution_options(populate_existing=True))
        previous = db.session.scalar(select(FactoryQuantityDecision).where(FactoryQuantityDecision.proposal_id == proposal.id))
        if previous is not None:
            if previous.actor_id != int(actor_id) or previous.request_key != key or previous.payload_sha256 != digest:
                raise ConfirmationConflictError("This Factory proposal already has a requester decision. Review its history.")
            db.session.commit(); return previous, True
        if proposal.status != "PENDING":
            raise ConfirmationConflictError("This Factory proposal is no longer awaiting a requester decision.")
        _validate_decision_token(po, proposal, actor_id, state_token)
        if not proposal_document_version_is_current(po, proposal):
            raise ConfirmationConflictError("The proposal belongs to an older PO version. Factory must review and resubmit the current order.")
        from .lifecycle import require_current_factory_review, request_record
        require_current_factory_review(po, accepted=True)
        line_rows = list(db.session.scalars(select(FactoryQuantityProposalLine).where(
            FactoryQuantityProposalLine.proposal_id == proposal.id).order_by(FactoryQuantityProposalLine.purchase_order_line_id)
            .with_for_update().execution_options(populate_existing=True)))
        if not line_rows or any(not row.is_current or int(row.purchase_order_id) != int(po.id) for row in line_rows):
            raise ConfirmationConflictError("This proposal was superseded by a newer response or correction.")
        event = None
        if decision == "APPROVE":
            from .accepted_response import locked_response_state, persist_accepted_factory_response, validate_factory_candidates
            state = locked_response_state(po)
            values = {int(row.purchase_order_line_id): {"quantity": int(row.proposed_qty), "eta": row.proposed_eta,
                "remarks": row.proposed_remarks, "expected_ordered": int(row.active_ordered_qty),
                "expected_confirmed": int(row.previous_confirmed_qty), "expected_responded": bool(row.previous_response_recorded),
                "expected_stamp": row.previous_response_updated_at} for row in line_rows}
            validate_factory_candidates(po, state, values)
            event = persist_accepted_factory_response(po=po, actor_id=actor_id, proposed=values,
                request_key=f"requester-approval-{proposal.id}", payload_sha256=digest, remarks=reason or proposal.remarks,
                state=state, proposal_id=proposal.id)
        proposal.status = {"APPROVE": "APPROVED", "REJECT": "REJECTED", "REQUEST_CHANGES": "CHANGES_REQUESTED"}[decision]
        proposal.updated_at = utcnow()
        saved = FactoryQuantityDecision(proposal_id=proposal.id, actor_id=actor_id, decision=decision,
            remarks=reason or None, request_key=key, payload_sha256=digest,
            confirmation_event_id=event.id if event else None, created_at=proposal.updated_at)
        db.session.add(saved); db.session.flush()
        factory_request = request_record(po.id, lock=True)
        if factory_request:
            factory_request.updated_by = actor_id; factory_request.updated_at = proposal.updated_at
        add_audit_event(module="factory", action="factory_requester_" + decision.lower(),
            summary=f"{po.po_ref}: requester {decision.replace('_', ' ').lower()} for Factory quantity proposal.",
            entity_type="factory_quantity_decision", entity_id=saved.id, reference=po.po_ref, actor_id=actor_id,
            metadata={"purchase_order_id": po.id, "proposal_id": proposal.id, "previous_status": "PENDING",
                "current_status": proposal.status, "remarks": reason or None,
                "confirmation_event_id": event.id if event else None, "ordered_quantity_changed": False})
        _notify_factory_decision(po, proposal, saved)
        if event is not None:
            from SIERRA_LIFE.app.modules.procurement.confirmation_service import _queue_notifications
            _queue_notifications(po, event, actor_id)
        db.session.commit(); return saved, False
    except IntegrityError:
        db.session.rollback()
        raise ConfirmationConflictError("This proposal could not be applied because of a concurrent action or integrity constraint. Reopen it; no partial changes were saved.") from None
    except Exception:
        db.session.rollback(); raise


def _notify_factory_decision(po, proposal, decision):
    from SIERRA_LIFE.app.independent.database import target
    if target() == 'healthcare':
        return  # Life receives its decision notification with the acknowledged event.

    from .routing import FACTORY_PERMISSION, CONFIRMED_PERMISSION, factory_recipient_ids
    from SIERRA_LIFE.app.modules.notifications.services import emit_event
    recipients = factory_recipient_ids(po.supplier_id, po_id=po.id, permission_keys=(FACTORY_PERMISSION,CONFIRMED_PERMISSION))
    emit_event(event_code="FACTORY_QUANTITY_REQUESTER_DECISION", user_ids=recipients,
        message=f"{po.po_ref}: {PROPOSAL_LABELS[proposal.status]}." +
        (f" {decision.remarks}" if decision.remarks else ""), source_type="PURCHASE_ORDER", source_id=po.id,
        target_action="FACTORY_ORDER", event_key=f"factory-quantity-decision:{decision.id}", reference=po.po_ref,
        actor_user_id=decision.actor_id)


def proposal_review_summary(po, actor):
    count, latest = db.session.execute(select(func.count(FactoryQuantityProposal.id), func.max(FactoryQuantityProposal.id)).where(
        FactoryQuantityProposal.purchase_order_id == po.id, FactoryQuantityProposal.status == "PENDING")).one()
    return {"pending_count": int(count), "can_decide": can_decide_factory_proposal(actor, po),
        "url": workspace_url_for("factory_proposals.order_proposals", po_id=po.id),
        "current_proposal_id": str(latest) if latest is not None else None}
