"""Version the outstanding Shipment manifest without changing physical stock.

Shipment is the serialization lock shared with Warehouse Receiving. Every
client supplies the exact manifest fingerprint it reviewed; the fingerprint is
checked again after locking the Shipment, lines, batches and receipt history.
Superseded batches are retained, including their original Ready allocation.
"""
from __future__ import annotations

import hashlib
import hmac
import json

from flask import g, has_request_context
from sqlalchemy import select

from apex_runtime.business_dates import batch_dates
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import normalize_reason
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_references
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.workspaces import invalidate_access_state
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderDispatch
from SIERRA_HEALTHCARE.app.modules.shipments.models import (
    Shipment, ShipmentActivity, ShipmentLine, ShipmentLineBatch, WarehouseReceipt,
    SHIPMENT_DISPATCHED, SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED,
    SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE,
)

EDITABLE_STAGES = frozenset({SHIPMENT_DISPATCHED, SHIPMENT_IN_TRANSIT,
    SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE})
MAX_BATCHES = 100
MAX_BIGINT = 9223372036854775807


class BatchCorrectionError(ValueError):
    pass


class ManifestConflictError(BatchCorrectionError):
    """A stale browser must review the new manifest before another save."""


def batch_snapshot(batch):
    return {"id": str(batch.id), "batch_ref": batch.batch_ref,
        "shipment_line_id": str(batch.shipment_line_id),
        "source_batch_id": str(batch.source_batch_id) if batch.source_batch_id else None,
        "ready_dispatch_allocation_id": str(batch.ready_dispatch_allocation_id) if batch.ready_dispatch_allocation_id else None,
        "batch_number": batch.batch_number, "mfg_date": batch.mfg_date.isoformat(),
        "exp_date": batch.exp_date.isoformat(), "qty": int(batch.qty),
        "is_active": bool(batch.is_active)}


def receipt_snapshot(receipt):
    return {"id": str(receipt.id), "receipt_ref": receipt.receipt_ref,
        "shipment_line_id": str(receipt.shipment_line_id) if receipt.shipment_line_id else None,
        "shipment_line_batch_id": str(receipt.shipment_line_batch_id) if receipt.shipment_line_batch_id else None,
        "inventory_receipt_id": str(receipt.inventory_receipt_id) if receipt.inventory_receipt_id else None,
        "batch_number": receipt.batch or "", "qty": int(receipt.received_qty),
        "mfg_date": receipt.mfg_date.isoformat() if receipt.mfg_date else "",
        "exp_date": receipt.exp_date.isoformat() if receipt.exp_date else ""}


def manifest_version(shipment, *, lines=None, batches=None, receipts=None):
    """Hash only canonical business values; display text is not an identity."""
    lines = list(shipment.lines if lines is None else lines)
    batches = [b for line in lines for b in line.batches] if batches is None else list(batches)
    receipts = list(shipment.warehouse_receipts if receipts is None else receipts)
    value = {"shipment": [str(shipment.id), str(shipment.dispatch_id), shipment.status,
                          bool(shipment.is_active), int(shipment.shipped_qty)],
        "lines": [[str(row.id), str(row.dispatch_line_id), str(row.purchase_order_line_id),
                   str(row.item_id), int(row.shipped_qty)] for row in sorted(lines, key=lambda r: r.id)],
        "batches": [batch_snapshot(row) for row in sorted(batches, key=lambda r: r.id)],
        "receipts": [receipt_snapshot(row) for row in sorted(receipts, key=lambda r: r.id)]}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def require_manifest_version(expected, shipment, *, lines=None, batches=None, receipts=None):
    actual = manifest_version(shipment, lines=lines, batches=batches, receipts=receipts)
    if not isinstance(expected, str) or not expected.isascii() or not hmac.compare_digest(expected, actual):
        raise ManifestConflictError("Shipment Batch Details or receipt history changed while this view was open. "
            "No changes were saved. Reload the latest Batch Details and review the outstanding quantities before saving again.")
    return actual


def line_receipts(line, lines, receipts):
    """Resolve legacy header receipts only when their single line is unambiguous."""
    rows = [r for r in receipts if r.shipment_line_id == line.id]
    legacy = [r for r in receipts if r.shipment_line_id is None]
    if legacy:
        if len(lines) != 1 or any(r.purchase_order_id != line.purchase_order_id for r in legacy):
            raise BatchCorrectionError("Historical receipts have no exact Shipment Line linkage. "
                "The affected quantities require the existing Warehouse correction process before batch correction.")
        rows.extend(legacy)
    return rows


def outstanding_manifest(line, *, lines, batches, receipts):
    """Return protected receipt snapshots and only the editable unreceived rows."""
    recorded = line_receipts(line, lines, receipts)
    accounted = sum(int(row.received_qty) for row in recorded)
    if accounted > int(line.shipped_qty):
        raise BatchCorrectionError("Recorded Warehouse quantities exceed this Shipment Line. Review its receipt history first.")
    received_by_batch = {}
    for receipt in recorded:
        if receipt.shipment_line_batch_id is not None:
            key = int(receipt.shipment_line_batch_id)
            received_by_batch[key] = received_by_batch.get(key, 0) + int(receipt.received_qty)
    pending = []
    for batch in batches:
        if batch.shipment_line_id != line.id or not batch.is_active:
            continue
        received = received_by_batch.get(int(batch.id), 0)
        if received > int(batch.qty):
            raise BatchCorrectionError("A recorded Batch receipt exceeds its original quantity. Review the receipt history first.")
        if int(batch.qty) > received:
            row = batch_snapshot(batch)
            row.update(qty=int(batch.qty) - received, original_qty=int(batch.qty), received_qty=received)
            pending.append(row)
    return {"shipment_qty": int(line.shipped_qty), "received_qty": accounted,
        "remaining_qty": int(line.shipped_qty) - accounted, "batches": pending,
        "protected_receipts": [receipt_snapshot(r) for r in recorded]}


def correction_payload(shipment, *, can_edit):
    lines = list(shipment.lines or [])
    batches = [b for line in lines for b in line.batches]
    receipts = list(shipment.warehouse_receipts or [])
    result = {}
    for line in lines:
        try:
            state = outstanding_manifest(line, lines=lines, batches=batches, receipts=receipts)
            state["can_correct"] = bool(can_edit and shipment.is_active and shipment.dispatch
                and shipment.dispatch.is_active and shipment.status in EDITABLE_STAGES and state["remaining_qty"] > 0)
            state["blocked_reason"] = "" if state["can_correct"] else (
                "Received quantities are protected." if not state["remaining_qty"] else "Batch correction is not available for this user or Shipment stage.")
        except BatchCorrectionError as error:
            state = {"shipment_qty": int(line.shipped_qty), "received_qty": 0, "remaining_qty": 0,
                "batches": [], "protected_receipts": [], "can_correct": False, "blocked_reason": str(error)}
        state["save_url"] = f"/shipments/{shipment.id}/lines/{line.id}/batch-corrections"
        result[int(line.id)] = state
    return manifest_version(shipment, lines=lines, batches=batches, receipts=receipts), result


def lock_manifest(shipment_id):
    shipment = db.session.scalar(select(Shipment).where(Shipment.id == int(shipment_id))
        .with_for_update().execution_options(populate_existing=True))
    if shipment is None:
        raise BatchCorrectionError("Shipment was not found.")
    lines = list(db.session.scalars(select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
        .order_by(ShipmentLine.id).with_for_update().execution_options(populate_existing=True)))
    batches = list(db.session.scalars(select(ShipmentLineBatch).where(
        ShipmentLineBatch.shipment_line_id.in_([line.id for line in lines]))
        .order_by(ShipmentLineBatch.shipment_line_id, ShipmentLineBatch.id)
        .with_for_update().execution_options(populate_existing=True))) if lines else []
    receipts = list(db.session.scalars(select(WarehouseReceipt).where(WarehouseReceipt.shipment_id == shipment.id)
        .order_by(WarehouseReceipt.id).with_for_update().execution_options(populate_existing=True)))
    return shipment, lines, batches, receipts


def authorized_actor(actor_id, permission_key="procurement_upcoming_shipments"):
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != "healthcare":
        raise PermissionError("Healthcare Procurement Shipment access is required.")
    actor = db.session.scalar(select(User).where(User.id == actor_id).execution_options(populate_existing=True))
    if actor is None or not actor.is_active or actor.access_status != "ACTIVE":
        raise PermissionError("Active Procurement Shipment edit permission is required.")
    invalidate_access_state(actor.id)
    if has_request_context():
        g.pop("user_permission_map_" + str(actor.id), None)
    if permission_key not in {"procurement_upcoming_shipments", "warehouse_receipt"} or not module_permissions(actor, permission_key).edit:
        raise PermissionError("Procurement Shipment edit permission is required.")
    return actor


def _positive_id(value, label):
    if isinstance(value, bool) or not str(value or "").isdigit():
        raise BatchCorrectionError(f"{label} must be a valid permanent ID.")
    result = int(value)
    if result < 1 or result > MAX_BIGINT:
        raise BatchCorrectionError(f"{label} must be a valid permanent ID.")
    return result


def correct_shipment_batches(*, shipment_id, shipment_line_id, actor_id, batches, reason, expected_version,
                            permission_key="procurement_upcoming_shipments", warehouse_batch_id=None):
    """Commit one independent, reasoned correction; never touch inventory/Ready."""
    try:
        authorized_actor(actor_id, permission_key)
        shipment, lines, previous, receipts = lock_manifest(shipment_id)
        actor = authorized_actor(actor_id, permission_key)
        dispatch = db.session.scalar(select(PurchaseOrderDispatch).where(PurchaseOrderDispatch.id == shipment.dispatch_id)
            .execution_options(populate_existing=True))
        if not shipment.is_active or dispatch is None or not dispatch.is_active:
            raise BatchCorrectionError("Cancelled Shipments cannot be corrected.")
        if permission_key == "warehouse_receipt" and shipment.status != SHIPMENT_ARRIVED_WAREHOUSE:
            raise BatchCorrectionError("Warehouse Batch correction is available only after Warehouse arrival and before receipt confirmation.")
        selected = None
        if permission_key == "warehouse_receipt":
            require_manifest_version(expected_version, shipment, lines=lines, batches=previous, receipts=receipts)
            key = _positive_id(warehouse_batch_id, "Shipment Batch")
            selected = next((b for b in previous if b.id == key and b.is_active), None)
            if selected is None:
                raise BatchCorrectionError("Shipment Batch was not found in the current manifest.")
            shipment_line_id = selected.shipment_line_id
        line_id = _positive_id(shipment_line_id, "Shipment Line")
        line = next((row for row in lines if row.id == line_id), None)
        if line is None:
            raise BatchCorrectionError("Shipment Line does not belong to this Shipment.")
        if selected is None:
            require_manifest_version(expected_version, shipment, lines=lines, batches=previous, receipts=receipts)
        state = outstanding_manifest(line, lines=lines, batches=previous, receipts=receipts)
        if shipment.status not in EDITABLE_STAGES or state["remaining_qty"] <= 0:
            raise BatchCorrectionError("Batch Details are read-only after Warehouse Receipt. Only outstanding unreceived quantities can be corrected.")
        if not isinstance(reason, str) or "\x00" in reason:
            raise BatchCorrectionError("Correction Reason is required and must be text.")
        reason_text = normalize_reason(reason, label="Correction Reason")
        if not isinstance(batches, list) or not 1 <= len(batches) <= MAX_BATCHES:
            raise BatchCorrectionError(f"Enter between 1 and {MAX_BATCHES} outstanding Batch rows.")
        eligible = {int(row["id"]): row for row in state["batches"]}
        originals = {row.id: row for row in previous if row.shipment_line_id == line.id}
        if selected is not None:
            # Warehouse corrects one exact batch. Never reconstruct siblings from client data.
            from apex_runtime.receipt_splits import validate
            if (selected.id not in eligible or any(r["shipment_line_batch_id"] in (None, str(selected.id))
                                                  for r in state["protected_receipts"])):
                raise BatchCorrectionError("Batch Details are protected after physical receipt.")
            if sum(v['qty'] for v in eligible.values()) != state['remaining_qty']:
                raise BatchCorrectionError("Review the existing shipment and receipt totals before correcting this batch.")
            split = validate(batches, selected, limit=MAX_BATCHES)
            normalized = [dict(r, id=selected.id) for r in split]
            seen = set(eligible)
            untouched = seen - {selected.id}
        else:
            seen = set()
            normalized = []
            for index, raw in enumerate(batches, 1):
                if not isinstance(raw, dict) or set(raw) - {"id", "batch_number", "mfg_date", "exp_date", "qty", "client_id"}:
                    raise BatchCorrectionError(f"Batch {index}: only Batch Number, MFG, EXP and Quantity may be corrected.")
                batch_id = _positive_id(raw["id"], "Batch") if raw.get("id") not in (None, "") else None
                if batch_id is not None and (batch_id not in eligible or batch_id in seen):
                    raise BatchCorrectionError("A Batch is received, superseded, duplicated or does not belong to this Shipment Line.")
                if batch_id is not None:
                    seen.add(batch_id)
                number = str(raw.get("batch_number") or "").strip()
                if not number or len(number) > 128 or any(ord(char) < 32 for char in number):
                    raise BatchCorrectionError(f"Batch {index}: enter a Batch Number of at most 128 characters on one line.")
                quantity = _positive_id(raw.get("qty"), f"Batch {index} Quantity")
                original = originals.get(batch_id)
                try:
                    mfg, exp = batch_dates(raw.get("mfg_date"), raw.get("exp_date"),
                        old_mfg=original.mfg_date if original else None, old_exp=original.exp_date if original else None)
                except ValueError as error:
                    raise BatchCorrectionError(f"Batch {index}: {error}") from None
                normalized.append({"id": batch_id, "batch_number": number, "mfg_date": mfg, "exp_date": exp, "qty": quantity})
            total = sum(row["qty"] for row in normalized)
            if total != state["remaining_qty"]:
                raise BatchCorrectionError(f"Total Batch Qty is {total:,}; outstanding unreceived Quantity is {state['remaining_qty']:,}. "
                    "Assign the complete outstanding quantity exactly. Total Shipment Quantity is protected.")
            untouched = set()
            for row in normalized:
                old = originals.get(row["id"])
                if old and not eligible[old.id]["received_qty"] and all(getattr(old, key) == row[key]
                        for key in ("batch_number", "mfg_date", "exp_date", "qty")):
                    untouched.add(old.id)
            if set(eligible) == untouched and len(normalized) == len(untouched):
                raise BatchCorrectionError("No Batch Details changed.")
        before = [batch_snapshot(row) for row in previous if row.shipment_line_id == line.id and row.is_active]
        superseded = [originals[key] for key in eligible if key not in untouched]
        for old in superseded:
            old.is_active = False
        replacements = [row for row in normalized if row["id"] not in untouched]
        references = reserve_references("SBT", len(replacements))
        from SIERRA_HEALTHCARE.app.modules.procurement.ready_models import ReadyDispatchAllocation, ReadyToShip, ReadyToShipLine
        ready_sources = [{"ready_allocation_id": str(allocation.id), "ready_id": str(ready.id),
            "ready_ref": ready.ready_ref, "ready_line_id": str(ready_line.id),
            "dispatch_line_id": str(allocation.dispatch_line_id), "reviewed_qty": int(allocation.quantity)}
            for allocation, ready_line, ready in db.session.execute(select(ReadyDispatchAllocation, ReadyToShipLine, ReadyToShip)
                .join(ReadyToShipLine, ReadyToShipLine.id == ReadyDispatchAllocation.ready_line_id)
                .join(ReadyToShip, ReadyToShip.id == ReadyToShipLine.ready_id)
                .where(ReadyDispatchAllocation.dispatch_line_id == line.dispatch_line_id)
                .order_by(ReadyDispatchAllocation.id))]
        source_allocations = {int(row["ready_allocation_id"]) for row in ready_sources}
        common_source = next(iter(source_allocations)) if len(source_allocations) == 1 else None
        created = []
        for values, reference in zip(replacements, references):
            original = originals.get(values["id"])
            batch = ShipmentLineBatch(shipment_line_id=line.id, batch_ref=reference,
                source_batch_id=original.id if original else None,
                ready_dispatch_allocation_id=original.ready_dispatch_allocation_id if original else common_source,
                is_active=True, **{key: values[key] for key in ("batch_number", "mfg_date", "exp_date", "qty")})
            db.session.add(batch)
            created.append(batch)
        db.session.flush()
        current = [row for row in previous if row.shipment_line_id == line.id and row.is_active] + created
        metadata = {"shipment_id": str(shipment.id), "shipment_ref": shipment.shipment_ref,
            "shipment_line_id": str(line.id), "dispatch_id": str(shipment.dispatch_id), "dispatch_ref": dispatch.dispatch_ref,
            "dispatch_line_id": str(line.dispatch_line_id), "purchase_order_id": str(line.purchase_order_id),
            "purchase_order_line_id": str(line.purchase_order_line_id), "item_id": str(line.item_id),
            "shipment_qty": int(line.shipped_qty), "received_qty": state["received_qty"],
            "outstanding_qty": state["remaining_qty"], "before": before, "after": [batch_snapshot(row) for row in current],
            "superseded_batch_ids": [str(row.id) for row in superseded],
            "removed_batch_ids": [str(key) for key in eligible if key not in seen],
            "added_batch_ids": [str(row.id) for row in created if row.source_batch_id is None],
            "ready_allocation_ids": [str(key) for key in sorted(source_allocations)],
            "ready_sources": ready_sources,
            "protected_receipts": state["protected_receipts"], "reason": reason_text,
            "actor_id": str(actor.id), "actor_name": actor.username,
            "before_version": expected_version, "corrected_at": utcnow().isoformat()}
        if selected is not None:
            metadata.update(selected_batch_id=str(selected.id), added_batch_ids=[str(row.id) for row in created],
                            split_before=next(row for row in before if row["id"] == str(selected.id)),
                            split_after=[batch_snapshot(row) for row in created])
        activity = ShipmentActivity(activity_ref=next_serial_reference("STA", pad=6), shipment_id=shipment.id,
            purchase_order_id=line.purchase_order_id, activity_type="BATCH_DETAILS_CORRECTED", reason=reason_text,
            performed_by=actor.id, activity_metadata=metadata, created_at=utcnow())
        db.session.add(activity)
        db.session.flush()
        metadata = dict(metadata, correction_id=str(activity.id), correction_ref=activity.activity_ref)
        activity.activity_metadata = metadata
        add_audit_event(module="shipments", action="shipment_batch_details_corrected",
            summary=f"{activity.activity_ref}: Batch Details corrected for Shipment {shipment.shipment_ref}.",
            entity_type="shipment_activity", entity_id=activity.id, reference=activity.activity_ref,
            metadata=metadata, actor_id=actor.id)
        db.session.commit()
        return shipment, activity
    except Exception:
        db.session.rollback()
        raise
