"""Append new items to the same canonical PO through one authorized save."""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key

import hashlib
import json
from dataclasses import dataclass
from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.procurement.models import (PurchaseOrder, PurchaseOrderLine,
    PurchaseOrderCancellationRequest, PO_STATUS_CANCELLED, CANCEL_REQUEST_PENDING)
from SIERRA_HEALTHCARE.app.modules.procurement.amendment_models import PurchaseOrderAmendment, PurchaseOrderAmendmentLine
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import exact_qty, idempotency_key
from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import route_for_item
from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_supplier_order_snapshot


class AmendmentValidationError(ValueError):
    pass


class AmendmentConflictError(AmendmentValidationError):
    pass


@dataclass(frozen=True)
class AmendmentResult:
    amendment: PurchaseOrderAmendment
    replayed: bool = False


def can_amend(actor):
    return bool(actor and actor.is_active and actor.access_status == "ACTIVE" and any(
        module_permissions(actor, key).edit for key in
        ("procurement_purchase_orders", "procurement_pending_orders", "procurement_open_orders")
    ))


def _authorize(actor):
    if not can_amend(actor):
        raise PermissionError("You do not have permission to amend Purchase Orders.")


def _eligible(po):
    if po is None:
        raise AmendmentValidationError("Purchase Order was not found.")
    if po.status == PO_STATUS_CANCELLED:
        from .amendment_eligibility import fully_cancelled_without_obligations
        if not fully_cancelled_without_obligations(po.id):
            raise AmendmentValidationError("This cancelled PO has unresolved line obligations. Review its cancellation and commitment history before adding items.")
    if not po.supplier or not po.supplier.is_active:
        raise AmendmentValidationError("The existing Supplier must be active before an amendment.")
    if db.session.execute(select(PurchaseOrderCancellationRequest.id).where(
        PurchaseOrderCancellationRequest.purchase_order_id == po.id,
        PurchaseOrderCancellationRequest.status == CANCEL_REQUEST_PENDING,
    ).limit(1)).scalar_one_or_none() is not None:
        raise AmendmentValidationError("Resolve the pending cancellation review before amending this Purchase Order.")
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_models import ERPEmailMessage
    if not (int(po.issued_version or 0)>0 or po.email_status=='SENT') and db.session.execute(select(ERPEmailMessage.id).where(
        ERPEmailMessage.purchase_order_id == po.id,
        ERPEmailMessage.status.in_(("QUEUED", "SENDING", "PENDING", "UNKNOWN")),
    ).limit(1)).scalar_one_or_none() is not None:
        raise AmendmentValidationError("An email send is pending or its outcome is unresolved. Resolve it before amending this PO.")


def _normalize(lines, reason):
    if not isinstance(lines, list) or not 1 <= len(lines) <= 200:
        raise AmendmentValidationError("Add between 1 and 200 new item lines.")
    normalized, seen = [], set()
    for row in lines:
        if not isinstance(row, dict):
            raise AmendmentValidationError("Invalid amendment item.")
        try:
            item_id = exact_qty(row.get("item_id"), "Item ID", positive=True)
            qty = exact_qty(row.get("ordered_qty"), "Ordered Quantity", positive=True)
        except ValueError as exc:
            raise AmendmentValidationError(str(exc)) from exc
        if item_id in seen:
            raise AmendmentValidationError("Each additional item may appear only once in this amendment.")
        seen.add(item_id)
        normalized.append({"item_id":item_id,"ordered_qty":qty})
    reason = str(reason or "").strip()
    if len(reason) > 2000:
        raise AmendmentValidationError("An optional amendment note may contain at most 2,000 characters.")
    return normalized, reason


def _items(po, lines):
    ids = [row["item_id"] for row in lines]
    items = {item.id:item for item in db.session.execute(select(Item).where(Item.id.in_(ids))).scalars()}
    if len(items) != len(ids):
        raise AmendmentValidationError("An added Item Master record was not found.")
    for item in items.values():
        if not item.is_active or item.supplier_id != po.supplier_id:
            raise AmendmentValidationError("Every added item must be active and belong to this PO's canonical Supplier.")
    from .amendment_eligibility import blocked_item_ids
    from .receiving_balance import require_resolved_receipt_lineage
    require_resolved_receipt_lineage((po.id,))
    existing_ids = set(db.session.scalars(blocked_item_ids(po.id))) & set(ids)
    if existing_ids:
        raise AmendmentValidationError("An added item still has an active PO line or unresolved Ready/Dispatch/Receipt commitments. Use quantity revision or reconcile its obligations before re-adding it.")
    return items


def _digest(po_id, actor_id, lines, reason):
    payload = {"po_id":int(po_id),"actor_id":int(actor_id),"lines":lines,"reason":reason}
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()


def _signer(*, legacy=False):
    salt = "po-amendment-review-0119" if legacy else "po-amendment-form-0120"
    return URLSafeTimedSerializer(business_signing_key(), salt=salt)


def amendment_form_state(*, po_id, actor_id):
    """Read-only stale-form protection; no separate user review is required."""
    actor = db.session.get(User, int(actor_id))
    _authorize(actor)
    po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == int(po_id)))\
        .scalar_one_or_none()
    _eligible(po)
    return _signer().dumps({"po_id":po.id,"actor_id":int(actor_id),
        "version":int(po.document_version),"issued_version":int(po.issued_version or 0),
        "supplier_id":int(po.supplier_id),
        "source_state_token":current_supplier_order_snapshot(po.id).state_token})


def review_amendment(*, po_id, actor_id, lines, reason=None):
    """Compatibility for an already-open 0119 form; the current UI saves once."""
    actor = db.session.get(User, int(actor_id))
    _authorize(actor)
    po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == int(po_id))
        .options(joinedload(PurchaseOrder.supplier))).scalar_one_or_none()
    _eligible(po)
    lines, reason = _normalize(lines, reason)
    items = _items(po, lines)
    snapshot = current_supplier_order_snapshot(po.id)
    digest = _digest(po.id, actor_id, lines, reason)
    signed = _signer(legacy=True).dumps({"po_id":po.id,"actor_id":int(actor_id),"version":int(po.document_version),
        "source_state_token":snapshot.state_token,"payload_sha256":digest})
    additions = [{**row,"item_code":items[row["item_id"]].item_code,
        "item_name":items[row["item_id"]].item_name,"nupco_code":items[row["item_id"]].nupco_code,
        "route":route_for_item(items[row["item_id"]],po.supplier)} for row in lines]
    return {"po_id":str(po.id),"po_ref":po.po_ref,"current_version":int(po.document_version),
        "proposed_version":int(po.document_version)+1,"lines":additions,"reason":reason,
        "review_token":signed,"message":"Save adds these items to the same PO and preserves its existing responses."}


def save_amendment(*, po_id, actor_id, lines, request_key, state_token, reason=None):
    return _save_amendment(po_id=po_id,actor_id=actor_id,lines=lines,reason=reason,
        request_key=request_key,state_token=state_token)


def confirm_amendment(*, po_id, actor_id, lines, reason=None, request_key, review_token):
    """Compatibility endpoint; shares direct-save semantics and safeguards."""
    return _save_amendment(po_id=po_id,actor_id=actor_id,lines=lines,reason=reason,
        request_key=request_key,state_token=review_token,legacy=True)


def _save_amendment(*, po_id, actor_id, lines, reason, request_key, state_token, legacy=False):
    try:
        lines, reason = _normalize(lines, reason)
        key = idempotency_key(request_key)
        digest = _digest(po_id, actor_id, lines, reason)
        actor = db.session.get(User, int(actor_id))
        _authorize(actor)
        po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == int(po_id))
            .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if po is None:
            raise AmendmentValidationError("Purchase Order was not found.")
        previous = db.session.execute(select(PurchaseOrderAmendment).where(
            PurchaseOrderAmendment.purchase_order_id == po.id,
            PurchaseOrderAmendment.request_key == key)).scalar_one_or_none()
        if previous is not None:
            if previous.created_by != int(actor_id) or previous.payload_sha256 != digest:
                raise AmendmentConflictError("This amendment key was used for a different submission.")
            db.session.commit()
            return AmendmentResult(previous, True)
        try:
            loaded = _signer(legacy=legacy).loads(str(state_token or ""), max_age=3600)
        except (BadSignature, SignatureExpired):
            raise AmendmentConflictError("This amendment form expired or is invalid. Reload the PO before saving.") from None
        _eligible(po)
        if loaded.get("po_id") != po.id or loaded.get("actor_id") != int(actor_id):
            raise AmendmentConflictError("This amendment form belongs to another PO or user. Reload the PO.")
        if legacy and loaded.get("payload_sha256") != digest:
            raise AmendmentConflictError("The additions changed after review. Reload the amendment form.")
        if not legacy and (loaded.get("supplier_id") != int(po.supplier_id) or
                           loaded.get("issued_version") != int(po.issued_version or 0)):
            raise AmendmentConflictError("This PO changed while the form was open. Reload before saving.")
        if loaded.get("version") != int(po.document_version) or loaded.get("source_state_token") != current_supplier_order_snapshot(po.id).state_token:
            raise AmendmentConflictError("This PO changed while the form was open. Reload before saving.")
        items = _items(po, lines)
        from SIERRA_HEALTHCARE.app.modules.factory.documents import prepare_factory_po_change
        prepare_factory_po_change(po, actor_id)
        version = int(po.document_version) + 1
        amendment = PurchaseOrderAmendment(amendment_ref=next_serial_reference("PAM",pad=6),
            purchase_order_id=po.id, document_version=version, request_key=key,
            payload_sha256=digest,reason=reason,created_by=actor_id,status="PREPARED")
        db.session.add(amendment)
        db.session.flush()
        added = []
        for row in lines:
            line = PurchaseOrderLine(purchase_order_id=po.id,item_id=row["item_id"],ordered_qty=row["ordered_qty"],
                added_version=version,procurement_route=route_for_item(items[row["item_id"]],po.supplier))
            db.session.add(line)
            added.append(line)
        db.session.flush()
        for line in added:
            db.session.add(PurchaseOrderAmendmentLine(amendment_id=amendment.id,purchase_order_line_id=line.id,
                item_id=line.item_id,ordered_qty=line.ordered_qty))
        po.document_version=version
        po.updated_by=actor_id
        po.updated_at=utcnow()
        db.session.flush()
        from SIERRA_HEALTHCARE.app.modules.procurement.services import refresh_po_status
        # A new canonical line starts a new obligation, never reactivating the
        # cancelled source line. Recalculate before the issuance status gate.
        refresh_po_status(po)
        from .local_routing import is_sierra_supplier
        if int(po.issued_version or 0) > 0 and is_sierra_supplier(po.supplier):
            from SIERRA_HEALTHCARE.app.modules.procurement.placement import publish_saved_amendment
            publish_saved_amendment(po, actor_id=actor_id, expected_version=version,
                source_ref=amendment.amendment_ref)
        from .confirmation_eligibility import record_internal_additions
        record_internal_additions(po,actor_id,[line.id for line in added],source='Amend PO')
        refresh_po_status(po)
        add_audit_event(module="procurement",action="purchase_order_amended",
            summary=f"{po.po_ref} amended: {len(added)} new item line(s), document version {version}.",
            entity_type="purchase_order_amendment",entity_id=amendment.id,reference=po.po_ref,actor_id=actor_id,
            metadata={"purchase_order_id":po.id,"amendment_ref":amendment.amendment_ref,
                "document_version":version,"reason":reason,"status":amendment.status,
                "added_lines":[{"purchase_order_line_id":line.id,"line_number":line.line_number,
                    "item_id":line.item_id,"ordered_qty":line.ordered_qty,"route":line.procurement_route,
                    "previous_cancelled_line_ids":list(db.session.scalars(select(PurchaseOrderLine.id).where(
                        PurchaseOrderLine.purchase_order_id==po.id, PurchaseOrderLine.item_id==line.item_id,
                        PurchaseOrderLine.id!=line.id)))} for line in added]})
        db.session.commit()
        return AmendmentResult(amendment)
    except IntegrityError:
        db.session.rollback()
        raise AmendmentConflictError("The amendment could not be committed. Reload the PO before retrying; no partial additions were saved.") from None
    except Exception:
        db.session.rollback()
        raise
