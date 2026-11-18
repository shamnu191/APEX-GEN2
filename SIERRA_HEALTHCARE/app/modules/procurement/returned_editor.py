"""Requester-owned corrections to an existing Factory-returned Purchase Order.

The normal PO entry controls submit canonical item/line IDs here. Accepted
Factory responses and operational commitments are never rewritten by this
service. Removed uncommitted lines remain in history as approved cancellations.
"""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key

from dataclasses import dataclass
from hashlib import sha256
import json

from flask import current_app, url_for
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
from SIERRA_HEALTHCARE.app.modules.invoices.models import InvoiceLine
from SIERRA_HEALTHCARE.app.modules.factory.lifecycle import request_record, review_payload
from SIERRA_HEALTHCARE.app.modules.factory.lifecycle_models import FactoryOrderAction
from .confirmation_rules import exact_qty, idempotency_key
from .correction_models import PurchaseOrderCorrection, PurchaseOrderCorrectionLine
from .local_routing import is_sierra_supplier, route_for_item
from .models import (PurchaseOrder, PurchaseOrderLine, PurchaseOrderCancellationAction,
    PurchaseOrderCancellationRequest, CANCEL_REQUEST_PENDING)
from .planned_etd import parse_planned_etd
from .supplier_order import current_po_line_quantities


class ReturnedOrderError(ValueError):
    pass


class ReturnedOrderConflict(ReturnedOrderError):
    pass


@dataclass(frozen=True)
class CorrectionResult:
    correction: PurchaseOrderCorrection
    replayed: bool = False


def requester_can_edit(actor, po):
    return bool(actor and actor.is_active and actor.access_status == "ACTIVE"
        and po.requester_id == actor.id and any(module_permissions(actor, key).edit for key in
        ("procurement_my_orders", "procurement_create_po", "procurement_purchase_orders")))


def authorize_returned_order(actor, po_id, *, lock=False, require_returned=True):
    if not actor or not actor.is_active or actor.access_status != "ACTIVE":
        raise PermissionError("Purchase Order editing is not authorized.")
    try:
        po_id = exact_qty(po_id, "Purchase Order", positive=True)
    except ValueError:
        raise LookupError("Purchase Order was not found.") from None
    # Original requester scope is applied in PostgreSQL, including Admin users.
    statement = select(PurchaseOrder).where(PurchaseOrder.id == po_id,
        PurchaseOrder.requester_id == actor.id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    po = db.session.execute(statement).scalar_one_or_none()
    if po is None or not requester_can_edit(actor, po):
        raise PermissionError("Only the original authorized requester may correct this returned order.")
    if not is_sierra_supplier(po.supplier):
        raise ReturnedOrderError("This PO does not use the Sierra returned-order workflow.")
    if require_returned:
        _eligible(po, lock=lock)
    return po


def _eligible(po, *, lock=False):
    row = request_record(po.id, lock=lock)
    if po.status == "CANCELLED" or int(po.issued_version or 0) < 1:
        raise ReturnedOrderConflict("A cancelled or unplaced order cannot be edited through Returned for Edit.")
    if not row or row.review_status != "EDIT_REQUESTED":
        raise ReturnedOrderConflict("This PO is no longer Returned for Edit. Reopen its current status before continuing.")
    if not po.supplier or not po.supplier.is_active:
        raise ReturnedOrderError("The existing Supplier must be active before this order can be corrected.")
    if db.session.scalar(select(PurchaseOrderCancellationRequest.id).where(
        PurchaseOrderCancellationRequest.purchase_order_id == po.id,
        PurchaseOrderCancellationRequest.status == CANCEL_REQUEST_PENDING).limit(1)) is not None:
        raise ReturnedOrderConflict("Resolve the pending cancellation before correcting this order.")
    return row


def _signer():
    return URLSafeTimedSerializer(business_signing_key(), salt="po-returned-editor-0122")


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _line_state(po, *, lock=False):
    statement = select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po.id).order_by(PurchaseOrderLine.id)
    if lock:
        statement = statement.with_for_update(of=PurchaseOrderLine).execution_options(populate_existing=True)
    lines = list(db.session.scalars(statement.options(joinedload(PurchaseOrderLine.item))))
    # PostgreSQL cannot lock nullable eager joins; lock the parent and actual
    # PO lines separately. The eager item relationship is read-only.
    from .services import po_line_progress
    progress = {int(value["line_id"]): value for value in po_line_progress(po.id)}
    invoice_lines = set(db.session.scalars(select(InvoiceLine.purchase_order_line_id).where(
        InvoiceLine.purchase_order_line_id.in_([line.id for line in lines])).distinct()))
    rows = []
    for line in lines:
        value = progress[int(line.id)]
        protected = bool(value["responded"] or int(value.get("committed", 0)) > 0
            or int(value.get("physical_received", 0)) > 0 or int(line.id) in invoice_lines)
        rows.append({"line": line, "active_qty": int(value["remaining_ordered"]),
            "cancelled_qty": int(value["cancelled"]), "protected": protected,
            "accepted_qty": int(value["recorded_approved"]) if value["responded"] else None,
            "committed_qty": int(value.get("committed", 0)),
            "received_qty": int(value.get("physical_received", 0)),
            "invoice": int(line.id) in invoice_lines})
    return rows


def _state(po, actor, request_row, lines):
    return {"po_id": str(po.id), "actor_id": str(actor.id), "supplier_id": str(po.supplier_id),
        "document_version": int(po.document_version), "issued_version": int(po.issued_version),
        "updated_at": po.updated_at.isoformat(), "review_status": request_row.review_status,
        "review_updated_at": request_row.updated_at.isoformat(),
        "planned_etd": po.planned_etd.isoformat() if po.planned_etd else None,
        "remarks": po.remarks,
        "lines": [{"id": str(row["line"].id), "item_id": str(row["line"].item_id),
            "ordered_qty": str(row["line"].ordered_qty), "active_qty": str(row["active_qty"]),
            "cancelled_qty": str(row["cancelled_qty"]), "accepted_qty": row["accepted_qty"],
            "committed_qty": row["committed_qty"], "received_qty": row["received_qty"],
            "invoice": row["invoice"]} for row in lines]}


def returned_editor_state(*, po_id, actor_id):
    actor = db.session.get(User, int(actor_id))
    po = authorize_returned_order(actor, po_id)
    request_row = _eligible(po)
    rows = _line_state(po)
    latest = review_payload(po)
    return {"po_id": str(po.id), "po_ref": po.po_ref, "status": "Returned for Edit",
        "supplier": {"id": str(po.supplier_id), "name": po.supplier.name, "email": po.supplier.email},
        "document_version": int(po.document_version), "issued_version": int(po.issued_version),
        "planned_etd": po.planned_etd.isoformat() if po.planned_etd else "",
        "remarks": po.remarks or "", "factory_remarks": latest.get("remarks") or "",
        "state_token": _signer().dumps(_state(po, actor, request_row, rows)),
        "lines": [{"line_id": str(row["line"].id), "line_number": row["line"].line_number,
            "item_id": str(row["line"].item_id), "item_code": row["line"].item.item_code,
            "item_name": row["line"].item.item_name, "nupco_code": row["line"].item.nupco_code,
            "ordered_qty": str(row["active_qty"]), "can_edit_quantity": not row["protected"],
            "can_remove": not row["protected"],
            "restriction": "Accepted Factory confirmation or downstream commitment must be preserved." if row["protected"] else None}
            for row in rows if row["active_qty"] > 0]}


def returned_editor_actions(po, actor):
    row = request_record(po.id)
    allowed = bool(row and row.review_status == "EDIT_REQUESTED" and po.status != "CANCELLED"
        and is_sierra_supplier(po.supplier) and requester_can_edit(actor, po))
    return {"can_edit_returned_order": allowed,
        "returned_order_edit_url": url_for("procurement_returned.editor", po_id=po.id) if allowed else None}


def _normalize(payload, *, require_reason=True, allow_empty=False):
    if not isinstance(payload, dict):
        raise ReturnedOrderError("Submit the current PO editing form.")
    allowed = {"action", "request_key", "state_token", "lines", "planned_etd", "remarks", "reason"}
    if set(payload) - allowed:
        raise ReturnedOrderError("Only requester-owned PO fields can be edited. Factory Supplier Response is read-only.")
    action = str(payload.get("action", "")).upper()
    if action not in {"DRAFT", "RESUBMIT"}:
        raise ReturnedOrderError("Choose Save Draft or Resubmit to Factory.")
    reason = str(payload.get("reason") or "").strip()
    if (require_reason and not reason) or len(reason) > 2000:
        raise ReturnedOrderError("Explain the correction using between 1 and 2,000 characters.")
    remarks = str(payload.get("remarks") or "")
    if len(remarks) > 4000:
        raise ReturnedOrderError("PO remarks must be at most 4,000 characters.")
    try:
        planned_etd = parse_planned_etd(payload.get("planned_etd"))
    except ValueError as exc:
        raise ReturnedOrderError(str(exc)) from exc
    values = payload.get("lines")
    if not isinstance(values, list) or not (0 if allow_empty else 1) <= len(values) <= 5000:
        raise ReturnedOrderError("The corrected PO must contain between 1 and 5,000 active item lines.")
    lines, seen_lines, seen_items = [], set(), set()
    for value in values:
        if not isinstance(value, dict) or set(value) - {"line_id", "item_id", "ordered_qty"}:
            raise ReturnedOrderError("Only item selection and active Ordered Quantity may be submitted for a PO line.")
        try:
            line_id = exact_qty(value["line_id"], "PO Line", positive=True) if value.get("line_id") not in (None, "") else None
            item_id = exact_qty(value.get("item_id"), "Item", positive=True)
            qty = exact_qty(value.get("ordered_qty"), "Ordered Quantity", positive=True)
        except ValueError as exc:
            raise ReturnedOrderError(str(exc)) from exc
        if item_id in seen_items or (line_id is not None and line_id in seen_lines):
            raise ReturnedOrderError("Each item and existing PO line may appear only once.")
        seen_items.add(item_id)
        if line_id is not None:
            seen_lines.add(line_id)
        lines.append({"line_id": line_id, "item_id": item_id, "ordered_qty": qty})
    return action, lines, planned_etd, remarks, reason


def save_returned_order(*, po_id, actor_id, payload):
    """Lock/validate/correct/audit/commit once; retries never duplicate lines."""
    try:
        action, submitted, planned_etd, remarks, reason = _normalize(payload)
        key = idempotency_key(payload.get("request_key"))
        digest = _digest({"po_id": str(po_id), "actor_id": str(actor_id), "action": action,
            "lines": submitted, "planned_etd": planned_etd.isoformat() if planned_etd else None,
            "remarks": remarks, "reason": reason, "state_token": payload.get("state_token")})
        actor = db.session.get(User, int(actor_id))
        po = authorize_returned_order(actor, po_id, lock=True, require_returned=False)
        previous = db.session.scalar(select(PurchaseOrderCorrection).where(
            PurchaseOrderCorrection.purchase_order_id == po.id,
            PurchaseOrderCorrection.request_key == key))
        if previous is not None:
            if previous.actor_id != int(actor_id) or previous.payload_sha256 != digest:
                raise ReturnedOrderConflict("This correction token was already used for another action. Reload the PO.")
            db.session.commit()
            return CorrectionResult(previous, True)
        request_row = _eligible(po, lock=True)
        rows = _line_state(po, lock=True)
        try:
            loaded = _signer().loads(str(payload.get("state_token") or ""), max_age=3600)
        except (BadSignature, SignatureExpired, TypeError):
            raise ReturnedOrderConflict("This editor expired. Reopen the current PO before saving.") from None
        if loaded != _state(po, actor, request_row, rows):
            raise ReturnedOrderConflict("This PO, Factory decision or its commitments changed. Reopen the editor; nothing was saved.")
        by_line = {int(row["line"].id): row for row in rows}
        active_ids = {line_id for line_id, row in by_line.items() if row["active_qty"] > 0}
        active_item_ids = {int(row["line"].item_id) for row in rows if row["active_qty"] > 0}
        kept_ids = {value["line_id"] for value in submitted if value["line_id"] is not None}
        if kept_ids - active_ids:
            raise ReturnedOrderError("A submitted PO line is inactive or does not belong to this order.")
        items = {int(item.id): item for item in db.session.scalars(select(Item).where(
            Item.id.in_([value["item_id"] for value in submitted])))}
        changes = []
        for value in submitted:
            item = items.get(value["item_id"])
            if item is None or not item.is_active or item.supplier_id != po.supplier_id:
                raise ReturnedOrderError("Every selected item must be active and belong to the existing canonical Supplier.")
            if value["line_id"] is None:
                if value["item_id"] in active_item_ids:
                    raise ReturnedOrderError("This item already has an active PO line. Keep its existing line identity when editing its quantity.")
                changes.append(("ADD", value, None))
                continue
            original = by_line[value["line_id"]]
            if value["item_id"] != original["line"].item_id:
                raise ReturnedOrderError("Remove an eligible uncommitted line and add its replacement item. Existing line identity cannot be reassigned.")
            if value["ordered_qty"] != original["active_qty"]:
                if original["protected"]:
                    raise ReturnedOrderError(f"PO line {original['line'].line_number} has an accepted Factory response or downstream commitment. Its Ordered Quantity cannot be changed in this editor.")
                exact_qty(value["ordered_qty"] + original["cancelled_qty"], "Total Ordered Quantity", positive=True)
                changes.append(("UPDATE", value, original))
        for line_id in sorted(active_ids - kept_ids):
            original = by_line[line_id]
            if original["protected"]:
                raise ReturnedOrderError(f"PO line {original['line'].line_number} cannot be removed because it has an accepted Factory response or downstream commitment.")
            changes.append(("REMOVE", None, original))
        changed = bool(changes or po.planned_etd != planned_etd or (po.remarks or "") != remarks)
        if not changed and action == "DRAFT":
            raise ReturnedOrderError("No PO changes to save.")
        latest_edit = db.session.scalar(select(FactoryOrderAction).where(
            FactoryOrderAction.factory_order_request_id == request_row.id,
            FactoryOrderAction.action == "SEND_FOR_EDIT").order_by(FactoryOrderAction.id.desc()).limit(1))
        corrected_since_return = bool(latest_edit and db.session.scalar(select(PurchaseOrderCorrection.id).where(
            PurchaseOrderCorrection.purchase_order_id == po.id,
            PurchaseOrderCorrection.created_at >= latest_edit.created_at).limit(1)))
        if action == "RESUBMIT" and not changed and not corrected_since_return:
            raise ReturnedOrderError("Make the requested PO correction before resubmitting to Factory.")
        from SIERRA_HEALTHCARE.app.modules.factory.documents import prepare_factory_po_change, ensure_factory_document, _notify_internal_resend
        prepare_factory_po_change(po, actor_id)
        from SIERRA_HEALTHCARE.app.modules.factory.proposals import invalidate_factory_proposals
        invalidate_factory_proposals(po, actor_id, reason)
        before_version = int(po.document_version)
        new_version = before_version + 1 if changed or before_version <= int(po.issued_version) else before_version
        correction = PurchaseOrderCorrection(purchase_order_id=po.id, factory_order_request_id=request_row.id,
            actor_id=actor_id, request_key=key, payload_sha256=digest, action=action,
            previous_document_version=before_version, document_version=new_version,
            previous_planned_etd=po.planned_etd, planned_etd=planned_etd,
            previous_remarks=po.remarks, remarks=remarks or None, correction_reason=reason)
        db.session.add(correction)
        db.session.flush()
        now = utcnow()
        pending_history = []
        for kind, value, original in changes:
            cancellation = None
            before_qty = original["active_qty"] if original else 0
            if kind == "ADD":
                line = PurchaseOrderLine(purchase_order_id=po.id, item_id=value["item_id"],
                    ordered_qty=value["ordered_qty"], added_version=new_version,
                    procurement_route=route_for_item(items[value["item_id"]], po.supplier))
                db.session.add(line)
                after_qty = value["ordered_qty"]
            else:
                line = original["line"]
                if kind == "UPDATE":
                    line.ordered_qty = value["ordered_qty"] + original["cancelled_qty"]
                    line.updated_at = now
                    after_qty = value["ordered_qty"]
                else:
                    # Preserve line identity and every historical relationship.
                    cancellation = PurchaseOrderCancellationAction(action_ref=next_serial_reference("PCA", pad=6),
                        purchase_order_id=po.id, purchase_order_line_id=line.id,
                        action_type="DIRECT_FULL", approved_cancel_qty=before_qty,
                        remarks="Returned PO correction: " + reason, performed_by=actor_id)
                    db.session.add(cancellation)
                    after_qty = 0
            pending_history.append((kind, line, before_qty, after_qty, cancellation))
        db.session.flush()
        for kind, line, before_qty, after_qty, cancellation in pending_history:
            db.session.add(PurchaseOrderCorrectionLine(correction_id=correction.id,
                purchase_order_id=po.id, purchase_order_line_id=line.id, item_id=line.item_id,
                action=kind, previous_active_qty=before_qty, active_qty=after_qty,
                cancellation_action_id=cancellation.id if cancellation else None))
        po.document_version = new_version
        po.planned_etd = planned_etd
        po.remarks = remarks or None
        po.updated_by = actor_id
        po.updated_at = now
        db.session.flush()
        if action == "RESUBMIT":
            po.issued_version = new_version
            db.session.flush()
            document = ensure_factory_document(po, actor_id, reason="RETURNED_ORDER_RESUBMITTED")
            from SIERRA_HEALTHCARE.app.modules.factory.lifecycle import mark_internal_issue
            mark_internal_issue(po, actor_id, new_version, document.id, correction=True)
            _notify_internal_resend(po, actor_id, document)
        from .services import refresh_po_status
        refresh_po_status(po)
        add_audit_event(module="procurement", action="returned_po_resubmitted" if action == "RESUBMIT" else "returned_po_draft_saved",
            summary=f"{po.po_ref}: " + ("corrected order resubmitted to Factory." if action == "RESUBMIT" else "requester corrections saved as draft."),
            entity_type="purchase_order_correction", entity_id=correction.id, reference=po.po_ref, actor_id=actor_id,
            metadata={"purchase_order_id": int(po.id), "factory_order_request_id": int(request_row.id),
                "correction_id": int(correction.id), "previous_document_version": before_version,
                "document_version": new_version, "previous_status": "Returned for Edit",
                "status": "Awaiting Factory Review" if action == "RESUBMIT" else "Returned for Edit",
                "changed_lines": len(changes), "reason": reason,
                "previous_planned_etd": correction.previous_planned_etd.isoformat() if correction.previous_planned_etd else None,
                "planned_etd": planned_etd.isoformat() if planned_etd else None,
                "previous_remarks": correction.previous_remarks, "remarks": correction.remarks})
        db.session.commit()
        return CorrectionResult(correction)
    except IntegrityError:
        db.session.rollback()
        raise ReturnedOrderConflict("The correction could not be committed. Reopen the PO; no partial changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise
