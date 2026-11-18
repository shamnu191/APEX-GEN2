"""Versioned, financial-safe internal PO documents and authorized resending.

Documents preserve what was issued. Canonical PO lines and response records
remain the operational source of truth. No service creates an email or stock.
"""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key

from dataclasses import dataclass
from hashlib import sha256
import json
from types import SimpleNamespace

from flask import current_app, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workspaces import LIFE, current_workspace
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import idempotency_key, exact_qty
from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
from SIERRA_HEALTHCARE.app.modules.procurement.pdf import build_purchase_order_pdf, load_purchase_order_document
from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_po_line_quantities
from .document_models import FactoryInternalSend, FactoryPurchaseOrderDocument


def document_url(po_id, **values):
    endpoint = ('factory_documents.current_document' if current_workspace() == LIFE
                else 'factory_documents.healthcare_document')
    return url_for(endpoint, po_id=po_id, **values)


class FactoryDocumentError(ValueError):
    pass


class FactoryDocumentConflict(FactoryDocumentError):
    pass


@dataclass(frozen=True)
class InternalSendResult:
    document: FactoryPurchaseOrderDocument
    replayed: bool = False
    changed: bool = True


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _canonical_document_po(po_id, *, version=None):
    """Refresh eager relationships after appending lines in this transaction."""
    po = load_purchase_order_document(po_id)
    if po is None:
        raise LookupError("Purchase Order was not found.")
    selected_version = int(version or po.document_version)
    lines = tuple(line for line in po.lines if int(line.added_version) <= selected_version)
    if not lines:
        raise FactoryDocumentError("This issued Purchase Order has no lines to include in its document.")
    # A presentation object avoids replacing the mapped relationship while
    # projecting an older issued version with later unissued additions.
    return SimpleNamespace(id=po.id, po_ref=po.po_ref, created_at=po.created_at,
        document_version=selected_version, supplier=po.supplier,
        supplier_name_snapshot=po.supplier_name_snapshot, requester=po.requester,
        planned_etd=po.planned_etd, remarks=po.remarks, lines=lines)


def _document_source_digest(po, *, version=None, cancelled_before=None, legacy_format=False):
    rendered = _canonical_document_po(po.id, version=version)
    quantities = current_po_line_quantities(po.id, purchase_order_lines=rendered.lines)
    cancellations = {int(row.purchase_order_line_id): int(row.cancelled_qty) for row in quantities}
    if cancelled_before is not None:
        from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderCancellationAction, APPROVED_CANCELLATION_ACTIONS
        cancellations = {int(line_id): int(quantity or 0) for line_id, quantity in db.session.execute(
            select(PurchaseOrderCancellationAction.purchase_order_line_id,
                func.sum(PurchaseOrderCancellationAction.approved_cancel_qty))
            .where(PurchaseOrderCancellationAction.purchase_order_id == po.id,
                PurchaseOrderCancellationAction.purchase_order_line_id.in_([line.id for line in rendered.lines]),
                PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
                PurchaseOrderCancellationAction.created_at <= cancelled_before)
            .group_by(PurchaseOrderCancellationAction.purchase_order_line_id))}
    supplier = rendered.supplier
    # Quantity/ETA responses, stock and dispatch are deliberately absent: they
    # must never silently change the Ordered Qty document or its currentness.
    source = {"purchase_order_id": int(po.id), "po_ref": rendered.po_ref,
        "po_date": rendered.created_at.isoformat() if rendered.created_at else None,
        "supplier_id": int(supplier.id), "supplier_name": supplier.name,
        "supplier_address": supplier.address, "supplier_rep": supplier.rep_name,
        "supplier_contact": supplier.contact_number, "supplier_email": supplier.email,
        "prepared_by": getattr(rendered.requester, "username", None),
        "planned_etd": rendered.planned_etd.isoformat() if rendered.planned_etd else None,
        "lines": [{"id": int(line.id), "line_number": line.line_number,
            "item_id": int(line.item_id), "item_code": line.item.item_code,
            "nupco_code": line.item.nupco_code, "item_name": line.item.item_name,
            "ordered_qty": int(line.ordered_qty), "cancelled_qty": cancellations.get(int(line.id), 0)}
            for line in rendered.lines]}
    # Keep the existing issued-document fingerprint stable for historical POs
    # without notes. A newly entered note is part of the next issued version.
    if rendered.remarks is not None:
        source["remarks"] = rendered.remarks
    if any(cancellations.values()) and not legacy_format:
        # 0121 could render original plus cancelled quantities. A current
        # cancellation document now represents only active requested supply.
        source["active_quantity_document"] = 122
    return _digest(source)


def document_source_sha256(po, *, version=None):
    return _document_source_digest(po, version=version)


def _legacy_cancellation_source_matches(po, document):
    """Prove that only the old rendering/cancellation snapshot differs.

    Reconstruct the old source hash from the same canonical header/items/qty
    and only cancellations approved by its generation time. Any unrelated
    header, item or Ordered Quantity change fails the hash and cannot be relabelled
    as a presentation-only revision.
    """
    return document.source_sha256 in {
        _document_source_digest(po, version=document.document_version, legacy_format=True),
        _document_source_digest(po, version=document.document_version,
            cancelled_before=document.generated_at, legacy_format=True),
    }


def _document(po_id, version):
    return db.session.execute(select(FactoryPurchaseOrderDocument).where(
        FactoryPurchaseOrderDocument.purchase_order_id == int(po_id),
        FactoryPurchaseOrderDocument.document_version == int(version))).scalar_one_or_none()


def ensure_factory_document(po, actor_id=None, *, reason="INTERNAL_ISSUE", version=None):
    """Ensure one immutable document; caller holds PO lock and owns commit.

    Reusing a version with different content is rejected. A correction must be
    assigned another canonical PO document version before it can be issued.
    """
    if not is_sierra_supplier(po.supplier):
        return None
    db.session.flush()
    po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == po.id)
        .with_for_update().execution_options(populate_existing=True)).scalar_one()
    version = int(version or po.issued_version or 0)
    if version < 1 or version > int(po.document_version):
        raise FactoryDocumentError("Place the Purchase Order before generating its internal Factory document.")
    previous = _document(po.id, version)
    fingerprint = document_source_sha256(po, version=version)
    if previous is not None:
        if previous.source_sha256 != fingerprint:
            raise FactoryDocumentConflict("The PO content changed after this version was issued. Resend the corrected current version to Factory.")
        return previous
    from .lifecycle import ensure_factory_request
    request_row = ensure_factory_request(po, actor_id=actor_id, document_version=version)
    rendered = _canonical_document_po(po.id, version=version)
    pdf = build_purchase_order_pdf(rendered, factory_document=True, include_current_report_details=False, document_version=version)
    row = FactoryPurchaseOrderDocument(purchase_order_id=po.id, request_id=request_row.id,
        document_version=version, source_sha256=fingerprint, pdf_sha256=sha256(pdf.content).hexdigest(),
        filename=pdf.filename, pdf_content=pdf.content, generated_by=actor_id,
        generation_reason=str(reason)[:40])
    db.session.add(row)
    db.session.flush()
    add_audit_event(module="factory", action="factory_po_document_generated",
        summary=f"Internal Purchase Order PDF generated for {po.po_ref}, version {version}.",
        entity_type="factory_purchase_order_document", entity_id=row.id,
        reference=po.po_ref, actor_id=actor_id,
        metadata={"purchase_order_id": int(po.id), "factory_order_request_id": int(request_row.id),
            "document_version": version, "source_sha256": fingerprint, "pdf_sha256": row.pdf_sha256,
            "generation_reason": row.generation_reason})
    return row


def issued_factory_document(po, actor_id=None, *, generate_missing=True):
    """Return the last issued version, never an unpublished correction."""
    po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == po.id)
        .with_for_update().execution_options(populate_existing=True)).scalar_one()
    version = int(po.issued_version or 0)
    if version < 1:
        raise LookupError("This Purchase Order has no issued internal Factory document.")
    row = _document(po.id, version)
    if row is not None:
        # Historical issued bytes are immutable. Repair only the current,
        # fully issued document after an already-approved cancellation; never
        # publish draft corrections or change Factory acceptance here.
        if (generate_missing and is_sierra_supplier(po.supplier)
                and int(po.document_version) == version
                and any(value.cancelled_qty for value in current_po_line_quantities(po.id))
                and row.source_sha256 != document_source_sha256(po, version=version)):
            if not _legacy_cancellation_source_matches(po, row):
                raise FactoryDocumentConflict("The current PO content changed beyond its approved cancellation. Procurement must review and issue the corrected document; no historical PDF was replaced.")
            from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderCancellationAction, APPROVED_CANCELLATION_ACTIONS
            cancellation_ref = db.session.scalar(select(PurchaseOrderCancellationAction.action_ref).where(
                PurchaseOrderCancellationAction.purchase_order_id == po.id,
                PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)))
                .order_by(PurchaseOrderCancellationAction.id.desc()).limit(1))
            return issue_factory_cancellation(po, actor_id,
                reason="Refresh the current internal PDF to reflect existing approved cancellation and active quantities.",
                cancellation_ref=cancellation_ref or "Existing approved cancellation", legacy_refresh=True)
        return row
    if not generate_missing:
        return row
    if not is_sierra_supplier(po.supplier):
        raise LookupError("This Purchase Order has no issued internal Factory document.")
    if int(po.document_version) > version:
        raise FactoryDocumentConflict("Procurement must resend the current correction before an internal PDF can be attached to this historical order.")
    return ensure_factory_document(po, actor_id, reason="EXISTING_PLACED_ORDER", version=version)


def prepare_factory_po_change(po, actor_id):
    """Preserve an old issued document BEFORE an authorized canonical edit."""
    if is_sierra_supplier(po.supplier) and int(po.issued_version or 0) > 0:
        if _document(po.id, po.issued_version) is None and int(po.document_version) == int(po.issued_version):
            ensure_factory_document(po, actor_id, reason="BEFORE_AUTHORIZED_CORRECTION")


def mark_factory_po_changed(po, actor_id, *, reason):
    """Advance only the draft document version; sending remains explicit."""
    if not is_sierra_supplier(po.supplier) or int(po.issued_version or 0) <= 0:
        return False
    previous = int(po.document_version)
    po.document_version = previous + 1
    po.updated_by = actor_id
    po.updated_at = utcnow()
    add_audit_event(module="factory", action="factory_po_correction_prepared",
        summary=f"{po.po_ref} version {po.document_version} awaits internal resend to Factory.",
        entity_type="purchase_order", entity_id=po.id, reference=po.po_ref, actor_id=actor_id,
        metadata={"previous_document_version": previous, "document_version": int(po.document_version),
            "issued_version": int(po.issued_version), "reason": str(reason)[:2000]})
    return True


def issue_factory_cancellation(po, actor_id, *, reason, cancellation_ref, legacy_refresh=False):
    """Issue the current active quantities after an approved cancellation.

    Caller holds the PO lock, preserved its old PDF before changing anything,
    flushed canonical cancellation actions, and owns the transaction. Factory
    acceptance/edit decisions are retained; this is never an implicit Accept
    or requester Resubmit. No email, Shipment, Dispatch or stock is created.
    """
    if not is_sierra_supplier(po.supplier) or int(po.issued_version or 0) <= 0:
        return None
    from .lifecycle import request_record, ensure_factory_request
    row = request_record(po.id, lock=True) or ensure_factory_request(po, actor_id)
    unissued = int(po.document_version) > int(po.issued_version)
    if unissued and row.review_status != "EDIT_REQUESTED":
        raise FactoryDocumentConflict("Resubmit the pending PO correction before approving a cancellation so unissued changes are not published unintentionally.")
    current = _document(po.id, po.issued_version)
    fingerprint = document_source_sha256(po)
    if not unissued and current is not None and current.source_sha256 == fingerprint:
        return current
    previous_version = int(po.issued_version)
    if not unissued:
        po.document_version = int(po.document_version) + 1
    po.issued_version = int(po.document_version)
    po.updated_by = actor_id
    po.updated_at = utcnow()
    db.session.flush()
    document = ensure_factory_document(po, actor_id,
        reason="LEGACY_ACTIVE_QTY_REFRESH" if legacy_refresh else "APPROVED_CANCELLATION")
    row.document_version = int(po.issued_version)
    row.updated_by = actor_id
    row.updated_at = utcnow()
    add_audit_event(module="factory", action="factory_legacy_active_pdf_refreshed" if legacy_refresh else "factory_cancellation_document_issued",
        summary=f"{po.po_ref}: current active quantities issued after approved cancellation.",
        entity_type="factory_purchase_order_document", entity_id=document.id,
        reference=po.po_ref, actor_id=actor_id,
        metadata={"purchase_order_id": int(po.id), "factory_order_request_id": int(row.id),
            "previous_document_version": previous_version, "document_version": int(po.issued_version),
            "review_status": row.review_status, "cancellation_ref": str(cancellation_ref),
            "reason": str(reason)[:2000], "legacy_document_refresh": bool(legacy_refresh)})
    return document


def _procurement_editor(actor):
    return bool(actor and actor.is_active and actor.access_status == "ACTIVE" and any(
        module_permissions(actor, key).edit for key in
        ("procurement_purchase_orders", "procurement_pending_orders", "procurement_open_orders")))


def authorize_document_po(actor, po_id, *, lock=False, access_scope=None):
    """Canonical document authority, optionally restricted to its route's scope."""
    if access_scope not in (None, "factory", "procurement"):
        raise ValueError("Unknown Purchase Order document access scope.")
    if not actor or not actor.is_active or actor.access_status != "ACTIVE":
        raise PermissionError("Purchase Order document access is not authorized.")
    try:
        po_id = exact_qty(po_id, "Purchase Order", positive=True)
    except ValueError as exc:
        raise LookupError("Purchase Order was not found.") from exc
    from .routing import authorized_factory_po, FACTORY_PERMISSION, CONFIRMED_PERMISSION
    broad = any(module_permissions(actor, key).view for key in
        ("procurement_purchase_orders", "procurement_pending_orders", "procurement_open_orders", "procurement_shortfall_orders"))
    if access_scope != "factory" and (broad or module_permissions(actor, "procurement_my_orders").view):
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.access import can_access_order_request, order_request_owner_ids
        statement = select(PurchaseOrder).where(PurchaseOrder.id == int(po_id))
        if not broad and not actor.is_admin:
            statement = statement.where(PurchaseOrder.requester_id.in_(order_request_owner_ids(actor)))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        po = db.session.execute(statement).scalar_one_or_none()
        if po is None:
            if db.session.scalar(select(PurchaseOrder.id).where(PurchaseOrder.id == int(po_id))) is None:
                raise LookupError("Purchase Order was not found.")
        if po is not None and (broad or can_access_order_request(actor, po)):
            historical = db.session.scalar(select(FactoryPurchaseOrderDocument.id).where(
                FactoryPurchaseOrderDocument.purchase_order_id == po.id).limit(1))
            if not is_sierra_supplier(po.supplier) and historical is None:
                raise LookupError("This Purchase Order does not use an internal Factory document.")
            return po
    if access_scope != "procurement":
        for key in (FACTORY_PERMISSION, CONFIRMED_PERMISSION):
            if module_permissions(actor, key).view:
                return authorized_factory_po(actor, po_id, permission_key=key, lock=lock)
    raise PermissionError("Purchase Order document access is not authorized.")


def _send_state(po, actor_id):
    from .lifecycle import request_record
    row = request_record(po.id)
    return {"po_id": int(po.id), "actor_id": int(actor_id),
        "document_version": int(po.document_version), "issued_version": int(po.issued_version),
        "source_sha256": document_source_sha256(po),
        "review_status": row.review_status if row else None,
        "review_updated_at": row.updated_at.isoformat() if row else None}


def internal_send_token(po, actor_id):
    return URLSafeTimedSerializer(business_signing_key(), salt="factory-internal-send-0121").dumps(_send_state(po, actor_id))


def _notify_internal_resend(po, actor_id, document):
    from .routing import FACTORY_PERMISSION, factory_recipient_ids
    from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_event
    recipients = factory_recipient_ids(po.supplier_id)
    emit_event(event_code="FACTORY_ORDER_RESUBMITTED", user_ids=recipients,
        permission_key=FACTORY_PERMISSION, message=f"{po.po_ref}: corrected version {document.document_version} and its current PO PDF are ready for Factory review.",
        source_type="PURCHASE_ORDER", source_id=po.id, target_action="FACTORY_ORDER",
        event_key=f"factory-internal-resend:{po.id}:{document.document_version}", reference=po.po_ref, actor_user_id=actor_id)


def resend_internal_order(*, po_id, actor_id, state_token, request_key):
    """Explicit Procurement correction/resend, serialized on canonical PO."""
    try:
        actor = db.session.get(User, int(actor_id))
        if not _procurement_editor(actor):
            raise PermissionError("You are not authorized to resend Purchase Orders to Factory.")
        try:
            po_id = exact_qty(po_id, "Purchase Order", positive=True)
        except ValueError as exc:
            raise LookupError("Purchase Order was not found.") from exc
        key = idempotency_key(request_key)
        digest = _digest({"po_id": int(po_id), "actor_id": int(actor_id), "state_token": state_token})
        po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == int(po_id))
            .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if po is None:
            raise LookupError("Purchase Order was not found.")
        if not is_sierra_supplier(po.supplier):
            raise FactoryDocumentError("This supplier uses the existing supplier email and shipment workflow.")
        previous = db.session.execute(select(FactoryInternalSend).where(
            FactoryInternalSend.purchase_order_id == po.id, FactoryInternalSend.request_key == key)).scalar_one_or_none()
        if previous is not None:
            if previous.actor_id != actor.id or previous.payload_sha256 != digest:
                raise FactoryDocumentConflict("This resend token was used for another action. Reopen the current PO.")
            document = previous.document
            db.session.commit()
            return InternalSendResult(document, replayed=True, changed=False)
        try:
            submitted = URLSafeTimedSerializer(business_signing_key(), salt="factory-internal-send-0121").loads(state_token, max_age=3600)
        except (BadSignature, SignatureExpired, TypeError):
            raise FactoryDocumentConflict("Reopen the Purchase Order before resending it to Factory.") from None
        if submitted != _send_state(po, actor_id):
            raise FactoryDocumentConflict("The PO or Factory decision changed. Reopen it and review the current version before resending.")
        from SIERRA_HEALTHCARE.app.modules.procurement.services import _pending_cancellation_count, refresh_po_status
        if (po.status == "CANCELLED" or not po.supplier.is_active or _pending_cancellation_count(po.id)
                or int(po.issued_version or 0) <= 0):
            raise FactoryDocumentError("This PO cannot be resent in its current state. Complete its authorized placement or review first.")
        from .lifecycle import request_record, mark_internal_issue
        row = request_record(po.id, lock=True)
        if row and row.review_status == "EDIT_REQUESTED":
            raise FactoryDocumentError("The original requester must open Edit Order and use Resubmit to Factory for this Returned for Edit PO.")
        old_document = _document(po.id, po.issued_version)
        source = document_source_sha256(po)
        changed = (int(po.document_version) > int(po.issued_version) or old_document is None
                   or old_document.source_sha256 != source)
        if not changed and row and row.review_status in {"EDIT_REQUESTED", "REJECTED"}:
            raise FactoryDocumentError("Make the authorized requested PO correction before resending. Existing edit restrictions still apply.")
        if changed:
            if int(po.document_version) <= int(po.issued_version):
                po.document_version = int(po.document_version) + 1
            po.issued_version = int(po.document_version)
            po.updated_by = actor_id
            po.updated_at = utcnow()
            db.session.flush()
            document = ensure_factory_document(po, actor_id, reason="CORRECTION_RESENT")
            mark_internal_issue(po, actor_id, int(po.issued_version), document.id, correction=True)
            refresh_po_status(po)
            _notify_internal_resend(po, actor_id, document)
        else:
            document = old_document
        saved = FactoryInternalSend(purchase_order_id=po.id, document_id=document.id,
            actor_id=actor.id, request_key=key, payload_sha256=digest)
        db.session.add(saved)
        db.session.flush()
        add_audit_event(module="factory", action="factory_po_resent_internally" if changed else "factory_current_po_reviewed",
            summary=f"{po.po_ref} version {document.document_version}: " + ("corrected PO resent internally." if changed else "current issued PDF already available."),
            entity_type="factory_internal_send", entity_id=saved.id, reference=po.po_ref, actor_id=actor_id,
            metadata={"purchase_order_id": int(po.id), "document_id": int(document.id),
                "document_version": int(document.document_version), "changed": changed, "email_created": False})
        db.session.commit()
        return InternalSendResult(document, changed=changed)
    except Exception:
        db.session.rollback()
        raise


def internal_factory_actions(po, actor):
    """Bounded detail-only action metadata for the existing PO modal."""
    if not is_sierra_supplier(po.supplier):
        return {"internal_factory": False}
    from .lifecycle import review_payload
    review = review_payload(po)
    issued = int(po.issued_version or 0) > 0
    editable = (_procurement_editor(actor) and po.status != "CANCELLED" and po.supplier.is_active
        and review["review_status"] != "EDIT_REQUESTED")
    return {"internal_factory": True, "factory_review": review,
        "internal_pdf_url": document_url(po.id) if issued else None,
        "can_resend_internal": bool(issued and editable),
        "internal_resend_url": url_for("factory_documents.resend", po_id=po.id),
        "internal_resend_token": internal_send_token(po, actor.id) if issued and editable else None}
