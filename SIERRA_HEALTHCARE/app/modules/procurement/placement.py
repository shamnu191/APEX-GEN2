"""Formal PO/amendment issuance, inside the caller's central transaction."""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key

from sqlalchemy import select
from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderLine, PO_EMAIL_SENT, PO_STATUS_CANCELLED
from SIERRA_HEALTHCARE.app.modules.procurement.amendment_models import PurchaseOrderAmendment


def _authorize_actor(actor_id):
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    actor = db.session.get(User, int(actor_id)) if actor_id is not None else None
    if not actor or not actor.is_active or actor.access_status != "ACTIVE" or not any(
        module_permissions(actor, key).edit for key in
        ("procurement_purchase_orders", "procurement_pending_orders", "procurement_open_orders")
    ):
        raise ProcurementValidationError("You are not authorized to place or amend this Purchase Order.")
    return actor


def can_place(actor, po):
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
    return bool(actor and actor.is_active and actor.access_status == "ACTIVE"
        and any(module_permissions(actor,key).edit for key in
                ("procurement_purchase_orders","procurement_pending_orders","procurement_open_orders"))
        and is_sierra_supplier(po.supplier) and po.supplier.is_active
        and po.status != PO_STATUS_CANCELLED and int(po.issued_version or 0) == 0)


def _placement_state(po, actor_id):
    from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_supplier_order_snapshot
    return {"po_id":int(po.id), "actor_id":int(actor_id), "version":int(po.document_version),
        "supplier_id":int(po.supplier_id), "supplier_name":po.supplier.name,
        "source_state":current_supplier_order_snapshot(po.id).state_token}


def placement_form_token(po, actor_id):
    return URLSafeTimedSerializer(business_signing_key(),salt="po-placement-0120").dumps(_placement_state(po,actor_id))


def place_without_email(*, po_id, actor_id, state_token):
    """Explicit Sierra-only internal placement; other suppliers use email."""
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError, _pending_cancellation_count
    from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_supplier_order_snapshot
    try:
        _authorize_actor(actor_id)
        po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id==int(po_id))
            .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if po is None:
            raise ProcurementValidationError("Purchase Order was not found.")
        from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
        if not is_sierra_supplier(po.supplier):
            raise ProcurementValidationError("Direct Place Order is available only for Sierra suppliers. Use Prepare Email, then Send via ERP or confirm the actual external send.")
        try:
            submitted = URLSafeTimedSerializer(business_signing_key(),salt="po-placement-0120").loads(state_token,max_age=3600)
        except (BadSignature,SignatureExpired,TypeError):
            raise ProcurementValidationError("Reopen the Purchase Order before placing it.") from None
        if submitted != _placement_state(po, actor_id):
            raise ProcurementValidationError("The Purchase Order changed. Reopen it before placing it.")
        if po.status == PO_STATUS_CANCELLED or not po.supplier.is_active or _pending_cancellation_count(po.id):
            raise ProcurementValidationError("This Purchase Order cannot be placed in its current state.")
        if not current_supplier_order_snapshot(po.id).has_active_quantity:
            raise ProcurementValidationError("The Purchase Order has no active quantity to place.")
        changed=issue_purchase_order(po,actor_id,"DIRECT",int(po.document_version))
        db.session.commit()
        return po,not changed
    except Exception:
        db.session.rollback()
        raise


def issue_purchase_order(po, actor_id, method, expected_version, source_ref=None):
    """Caller holds the canonical PO lock and owns commit/rollback.

    ERP dispatch calls only after actual provider acceptance. External handoff
    calls only after a separate authorized user confirmation. A prepared email
    never reaches this function. Retried issuance has no duplicate side effects.
    """
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError, refresh_po_status
    _authorize_actor(actor_id)
    email_methods={"ERP", "ERP_SERVICE", "EXTERNAL", "EXTERNAL_CONFIRMED"}
    if method not in email_methods | {"DIRECT", "AMENDMENT_SAVE"}:
        raise ProcurementValidationError("An authorized order placement method is required.")
    from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
    if method == "DIRECT" and not is_sierra_supplier(po.supplier):
        raise ProcurementValidationError("Non-Sierra orders must be placed through the authorized supplier email or confirmed external-send workflow.")
    version = int(po.document_version or 1)
    if int(expected_version) != version:
        raise ProcurementValidationError("This Purchase Order changed. Review the current document before issuing it.")
    if po.status == PO_STATUS_CANCELLED:
        raise ProcurementValidationError("A cancelled Purchase Order cannot be placed.")
    old_issued = int(po.issued_version or 0)
    if method == "AMENDMENT_SAVE" and (old_issued == 0 or not is_sierra_supplier(po.supplier)):
        # Saving an international amendment prepares its next document version.
        # Its new lines become issued only after actual ERP sending or an
        # authorized confirmation that the external email was sent.
        return False
    if old_issued >= version:
        from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
        if is_sierra_supplier(po.supplier):
            # An already placed historical order can acquire its missing
            # internal document without another issue or notification.
            from SIERRA_HEALTHCARE.app.modules.factory.documents import issued_factory_document
            issued_factory_document(po, actor_id)
        if method in email_methods:
            # An already placed version can still receive its first real email.
            # Placement and Factory notification remain idempotent.
            po.email_status=PO_EMAIL_SENT
            po.updated_by=actor_id
            po.updated_at=utcnow()
            refresh_po_status(po)
        return False
    lines = list(db.session.execute(select(PurchaseOrderLine).where(
        PurchaseOrderLine.purchase_order_id == po.id,
        PurchaseOrderLine.added_version > old_issued,
        PurchaseOrderLine.added_version <= version,
    ).order_by(PurchaseOrderLine.id).with_for_update()).scalars())
    if not lines:
        raise ProcurementValidationError("The Purchase Order has no new lines to issue.")
    # Resolve routing using the canonical Supplier name. Historical shipments
    # remain linked to their original lines and are never recreated here.
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import route_for_item
    items = {row.id:row for row in db.session.execute(select(Item).where(Item.id.in_([line.item_id for line in lines]))).scalars()}
    for line in lines:
        line.procurement_route = route_for_item(items.get(line.item_id),po.supplier)
    now = utcnow()
    po.issued_version = version
    po.placed_at = po.placed_at or now
    if method in email_methods:
        po.email_status = PO_EMAIL_SENT
    po.updated_by = actor_id
    po.updated_at = now
    amendments = list(db.session.execute(select(PurchaseOrderAmendment).where(
        PurchaseOrderAmendment.purchase_order_id == po.id,
        PurchaseOrderAmendment.document_version <= version,
        PurchaseOrderAmendment.status == "PREPARED",
    ).order_by(PurchaseOrderAmendment.document_version).with_for_update()).scalars())
    for amendment in amendments:
        amendment.status = "ISSUED"
        amendment.issued_at = now
        amendment.issued_by = actor_id
    db.session.flush()
    refresh_po_status(po)
    from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
    if is_sierra_supplier(po.supplier):
        from SIERRA_HEALTHCARE.app.modules.factory.documents import ensure_factory_document
        from SIERRA_HEALTHCARE.app.modules.factory.lifecycle import mark_internal_issue
        document = ensure_factory_document(po, actor_id,
            reason="AMENDMENT_ISSUED" if old_issued else "PURCHASE_ORDER_PLACED")
        mark_internal_issue(po, actor_id, version, document.id)
    add_audit_event(module="procurement", action="po_amendment_issued" if old_issued else "purchase_order_placed",
        summary=f"{po.po_ref} version {version} formally issued via {method}.",
        entity_type="purchase_order", entity_id=po.id, reference=po.po_ref, actor_id=actor_id,
        metadata={"document_version":version,"previous_issued_version":old_issued,"method":method,
                  "source_ref":source_ref,"added_purchase_order_line_ids":[line.id for line in lines],
                  "amendment_ids":[row.id for row in amendments]})
    from SIERRA_HEALTHCARE.app.modules.factory.services import notify_factory_issue
    notify_factory_issue(po, actor_id, version, [line.id for line in lines])
    return True


def publish_saved_amendment(po, actor_id, expected_version, source_ref=None):
    """Append to an already placed PO within the caller's existing transaction.

    Sierra additions enter the internal Factory workflow immediately. For
    other suppliers the saved version awaits its normal email/confirmation
    issuance; already issued lines and their responses remain available.
    """
    return issue_purchase_order(po,actor_id,"AMENDMENT_SAVE",expected_version,source_ref)
