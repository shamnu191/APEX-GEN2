"""Sierra cancellation gates and retry protection on the canonical PO.

Callers lock the PurchaseOrder first. Factory acceptance, Dispatch and all
cancellation writers use that same lock, so a pre-acceptance decision cannot
race an acceptance or a physical commitment.
"""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key

from hashlib import sha256
import json

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import exists, or_, select

from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.factory.lifecycle_models import FactoryOrderAction, FactoryOrderRequest
from SIERRA_HEALTHCARE.app.modules.factory.proposal_models import FactoryQuantityProposal
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import idempotency_key
from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_placed, is_sierra_supplier
from SIERRA_HEALTHCARE.app.modules.procurement.models import (PurchaseOrderCancellationRequest,
    PurchaseOrderDispatchLine, SupplierResponse, SupplierResponseLine)
from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_supplier_order_snapshot
from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt


def is_before_factory_acceptance(po, *, lock=False):
    """Acceptance is historical; resubmission never erases a real commitment."""
    if not is_sierra_supplier(po.supplier):
        return False
    statement = select(FactoryOrderRequest).where(FactoryOrderRequest.purchase_order_id == po.id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    request_row = db.session.execute(statement).scalar_one_or_none()
    if request_row and request_row.review_status == "ACCEPTED":
        return False
    if request_row and db.session.execute(select(exists(select(FactoryOrderAction.id).where(
        FactoryOrderAction.factory_order_request_id == request_row.id,
        FactoryOrderAction.action == "ACCEPT")))).scalar_one():
        return False
    # Migrated/historical responses and actual movements are also evidence of
    # acceptance; never invent a missing old Accept event or discard history.
    response_exists = exists(select(SupplierResponseLine.id).join(SupplierResponse,
        SupplierResponse.id == SupplierResponseLine.supplier_response_id).where(
        SupplierResponse.purchase_order_id == po.id,
        SupplierResponseLine.response_recorded.is_(True)))
    dispatch_exists = exists(select(PurchaseOrderDispatchLine.id).where(
        PurchaseOrderDispatchLine.purchase_order_id == po.id))
    receipt_exists = exists(select(WarehouseReceipt.id).where(WarehouseReceipt.purchase_order_id == po.id))
    proposal_exists = exists(select(FactoryQuantityProposal.id).where(FactoryQuantityProposal.purchase_order_id == po.id))
    return not bool(db.session.execute(select(or_(response_exists, dispatch_exists, receipt_exists, proposal_exists))).scalar_one())


def automatic_cancellation_allowed(po):
    return is_before_factory_acceptance(po, lock=True) if is_sierra_supplier(po.supplier) else not is_placed(po)


def require_cancellation_actor(po, actor_id):
    """The new local path enforces ownership and module rights in the service."""
    if not is_sierra_supplier(po.supplier):
        return
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    actor = db.session.get(User, int(actor_id))
    if (not actor or not actor.is_active or actor.access_status != "ACTIVE"
            or int(po.requester_id or 0) != int(actor_id)
            or not module_permissions(actor, "procurement_my_orders").edit):
        raise ProcurementValidationError("Only the authorized original requester can request cancellation of this Factory order.")


def _state(po, actor_id):
    from SIERRA_HEALTHCARE.app.modules.procurement.services import po_line_progress
    request_row = db.session.execute(select(FactoryOrderRequest).where(
        FactoryOrderRequest.purchase_order_id == po.id)).scalar_one_or_none()
    quantities = po_line_progress(po.id)
    return {
        "po_id": str(po.id), "actor_id": str(actor_id), "status": po.status,
        "document_version": int(po.document_version), "issued_version": int(po.issued_version),
        "source_state": current_supplier_order_snapshot(po.id).state_token,
        "review_status": request_row.review_status if request_row else None,
        "review_updated_at": request_row.updated_at.isoformat() if request_row else None,
        "lines": [[str(row["line_id"]), str(row["current_qty"]), str(row["approved"]),
                   bool(row["responded"]), str(row["committed"]), str(row["physical_received"])]
                  for row in quantities],
    }


def cancellation_token(po, actor_id):
    return URLSafeTimedSerializer(business_signing_key(), salt="po-cancellation-0122").dumps(_state(po, actor_id))


def check_cancellation_retry(po, actor_id, *, request_key=None, token=None, payload=None):
    """Return a committed PCR on exact replay, otherwise bind this fresh action."""
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    require_cancellation_actor(po, actor_id)
    if request_key is None and token is None:
        # Trusted in-process callers retain their established signature. HTTP
        # requires the signed snapshot for Sierra; it cannot enter this branch.
        return None, None, None
    try:
        key = idempotency_key(request_key)
    except ValueError as exc:
        raise ProcurementValidationError(str(exc)) from None
    digest = sha256(json.dumps({"po_id": str(po.id), "actor_id": str(actor_id),
        "token": token, "payload": payload}, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False).encode()).hexdigest()
    previous = db.session.execute(select(PurchaseOrderCancellationRequest).where(
        PurchaseOrderCancellationRequest.purchase_order_id == po.id,
        PurchaseOrderCancellationRequest.request_key == key)).scalar_one_or_none()
    if previous:
        if previous.requested_by != int(actor_id) or previous.payload_sha256 != digest:
            raise ProcurementValidationError("This cancellation action was already used for different values. Reopen the order.")
        return previous, key, digest
    try:
        expected = URLSafeTimedSerializer(business_signing_key(), salt="po-cancellation-0122").loads(token, max_age=3600)
    except (BadSignature, SignatureExpired, TypeError):
        raise ProcurementValidationError("Reopen the cancellation form before submitting this action.") from None
    if expected != _state(po, actor_id):
        raise ProcurementValidationError("The Purchase Order, Factory acceptance or committed quantity changed. Reopen the cancellation form; nothing was saved.")
    return None, key, digest


def prepare_cancellation_document(po, actor_id):
    if is_sierra_supplier(po.supplier) and is_placed(po):
        from SIERRA_HEALTHCARE.app.modules.factory.documents import FactoryDocumentError, prepare_factory_po_change
        from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
        try:
            prepare_factory_po_change(po, actor_id)
        except FactoryDocumentError as exc:
            raise ProcurementValidationError(str(exc)) from None


def finish_cancellation_document(po, actor_id, *, reason, cancellation_ref):
    if not is_sierra_supplier(po.supplier) or not is_placed(po):
        return
    from SIERRA_HEALTHCARE.app.modules.factory.documents import FactoryDocumentError, issue_factory_cancellation
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_event
    try:
        issue_factory_cancellation(po, actor_id, reason=reason, cancellation_ref=cancellation_ref)
    except FactoryDocumentError as exc:
        raise ProcurementValidationError(str(exc)) from None
    from SIERRA_HEALTHCARE.app.modules.factory.proposals import invalidate_factory_proposals
    invalidate_factory_proposals(po, actor_id, f"Approved cancellation {cancellation_ref}: {reason}")
    from SIERRA_HEALTHCARE.app.modules.factory.routing import FACTORY_PERMISSION, CONFIRMED_PERMISSION, factory_recipient_ids
    recipients = factory_recipient_ids(po.supplier_id, permission_keys=(FACTORY_PERMISSION,CONFIRMED_PERMISSION))
    active_qty = current_supplier_order_snapshot(po.id).active_qty
    emit_event(event_code="FACTORY_ORDER_CANCELLED", user_ids=recipients,
        message=(
            f"{po.po_ref}: Cancelled. No active supply remains." if active_qty == 0 else
            f"{po.po_ref}: cancellation approved; current active Ordered Quantity is {active_qty:,}."),
        source_type="PURCHASE_ORDER", source_id=po.id, target_action="FACTORY_ORDER",
        event_key=f"factory-cancellation:{cancellation_ref}", reference=po.po_ref,
        actor_user_id=actor_id)
