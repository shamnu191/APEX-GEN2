from __future__ import annotations

from datetime import date, datetime
import logging

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.references import next_reference, next_serial_reference
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import normalize_sfda_status
from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_event, emit_permission_event
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch, PurchaseOrderDispatchLine, PurchaseOrderLine, TRANSPORT_AIR, TRANSPORT_SEA
from SIERRA_HEALTHCARE.app.modules.procurement.services import po_line_progress, refresh_po_status
from SIERRA_HEALTHCARE.app.modules.shipments.identifiers import ShippingIdentifierError, normalize_bl_number, normalize_container_number
from SIERRA_HEALTHCARE.app.modules.shipments.models import (
    SHIPMENT_ARRIVED,
    SHIPMENT_CLEARED_PORT,
    SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_RECEIVED_WAREHOUSE,
    SHIPMENT_DISPATCHED,
    SHIPMENT_IN_TRANSIT,
    Shipment,
    ShipmentActivity,
    ShipmentLine,
    ShipmentLineBatch,
)


logger = logging.getLogger(__name__)


class ShipmentValidationError(ValueError):
    pass


def _parse_date(value, label: str) -> date:
    if label in ('Dispatch Date', 'Port Arrival Date', 'Cleared from Port Date'):
        from apex_runtime.business_dates import actual
        try:return actual(value,label)
        except ValueError as error:raise ShipmentValidationError(str(error)) from None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        raise ShipmentValidationError(f"{label} is required.")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ShipmentValidationError(f"{label} must be a valid date.") from None


def _reason(value, label="Reason for Edit") -> str:
    try:
        return normalize_reason(value, label=label)
    except ChangeReasonError as exc:
        raise ShipmentValidationError(str(exc)) from None


def _json_value(value):
    return value.isoformat() if isinstance(value, date) else value


def _add_activity(
    *,
    shipment: Shipment,
    actor_id: int | None,
    activity_type: str,
    reason: str | None,
    old_status: str | None,
    new_status: str | None,
    metadata: dict | None = None,
) -> ShipmentActivity:
    activity = ShipmentActivity(
        activity_ref=next_serial_reference("STA", pad=6),
        shipment_id=shipment.id,
        purchase_order_id=shipment.purchase_order_id,
        activity_type=activity_type,
        old_status=old_status,
        new_status=new_status,
        reason=reason,
        performed_by=actor_id,
        created_at=utcnow(),
        activity_metadata=metadata or {},
    )
    db.session.add(activity)
    return activity


def _shipment_qty(value, label: str = "Shipment Quantity") -> int:
    raw = str(value or "").strip()
    if not raw or not raw.isdigit() or int(raw) <= 0:
        raise ShipmentValidationError(f"{label} must be a whole positive number.")
    return int(raw)


def _normalized_batches(rows, *, shipment_qty: int, existing=()) -> list[dict]:
    normalized = []
    for index, raw in enumerate(list(rows or []), start=1):
        batch_number = str(raw.get("batch_number") or raw.get("batch") or "").strip()
        if not batch_number:
            raise ShipmentValidationError(f"Batch {index}: Batch Number is required.")
        if len(batch_number) > 128:
            raise ShipmentValidationError(f"Batch {index}: Batch Number is too long.")
        qty = _shipment_qty(raw.get("qty"), f"Batch {index} Quantity")
        mfg = _parse_date(raw.get("mfg_date"), f"Batch {index} Mfg Date")
        exp = _parse_date(raw.get("exp_date"), f"Batch {index} Exp Date")
        from apex_runtime.business_dates import batch_dates
        raw_id = raw.get("id")
        old = next((b for b in existing if str(b.id) == str(raw_id)), None) if raw_id is not None else None
        if raw_id is not None and old is None:
            raise ShipmentValidationError("A Batch ID does not belong to this current Shipment Line.")
        try:batch_dates(mfg,exp,old_mfg=getattr(old,'mfg_date',None),old_exp=getattr(old,'exp_date',None))
        except ValueError as error:raise ShipmentValidationError(f"Batch {index}: {error}") from None
        normalized.append({"batch_number": batch_number, "qty": qty, "mfg_date": mfg, "exp_date": exp,
                           "source_batch_id": old.id if old else None})
    if normalized:
        total = sum(row["qty"] for row in normalized)
        if total != int(shipment_qty):
            raise ShipmentValidationError(
                f"Batch quantities total {total:,} pcs. Update Batch quantities to match the Shipment Quantity of {int(shipment_qty):,} pcs."
            )
    return normalized


def update_shipment_eta(*, shipment_id: int, actor_id: int, new_eta, remarks, expected_old_eta=None) -> Shipment:
    """Update planned ETA only; preserve status/quantities and record one ETA event.

    The Shipment row lock serializes conflicting updates and makes repeats of the
    same requested ETA no-ops (no duplicate audit or notification).
    """
    requested = _parse_date(new_eta, "New ETA")
    reason = _reason(remarks, label="ETA Update Remarks")
    try:
        shipment = db.session.execute(
            select(Shipment).where(Shipment.id == shipment_id, Shipment.is_active.is_(True)).with_for_update()
        ).scalar_one_or_none()
        if shipment is None:
            raise ShipmentValidationError("Shipment was not found.")
        if shipment.status != SHIPMENT_IN_TRANSIT:
            raise ShipmentValidationError("ETA can only be updated while the Shipment is In Transit.")
        if requested < shipment.dispatch_date:
            raise ShipmentValidationError("ETA cannot be earlier than Dispatch Date.")
        previous = shipment.expected_arrival_date
        # A double-click/retry for an already-applied ETA is idempotent.
        if requested == previous:
            db.session.rollback()
            return shipment
        if expected_old_eta is not None and _parse_date(expected_old_eta, "Current ETA") != previous:
            raise ShipmentValidationError("ETA changed since you opened the Shipment. Refresh and try again.")
        shipment.expected_arrival_date = requested
        shipment.updated_at = utcnow()
        # Keep the canonical Dispatch ETA synchronized; Shipment/Dispatch
        # status and all product quantities remain unchanged.
        dispatch = db.session.execute(
            select(PurchaseOrderDispatch).where(PurchaseOrderDispatch.id == shipment.dispatch_id).with_for_update()
        ).scalar_one_or_none()
        if dispatch is None:
            raise ShipmentValidationError("Shipment Dispatch linkage is invalid.")
        dispatch.expected_arrival_date = requested
        dispatch.updated_by = actor_id
        dispatch.updated_at = utcnow()
        activity = _add_activity(
            shipment=shipment, actor_id=actor_id, activity_type="ETA_UPDATED",
            reason=reason, old_status=shipment.status, new_status=shipment.status,
            metadata={"old_eta": previous.isoformat(), "new_eta": requested.isoformat(),
                      "remarks": reason, "dispatch_id": shipment.dispatch_id},
        )
        db.session.flush()
        po_ids = sorted(set(db.session.execute(
            select(ShipmentLine.purchase_order_id).where(ShipmentLine.shipment_id == shipment.id)
        ).scalars()))
        orders = list(db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids))
        ).scalars()) if po_ids else []
        po_refs = ", ".join(po.po_ref for po in orders) or "—"
        add_audit_event(
            module="shipments", action="shipment_eta_updated",
            summary=f"Shipment {shipment.shipment_ref} ETA updated from {previous.isoformat()} to {requested.isoformat()}.",
            entity_type="shipment", entity_id=shipment.id, reference=shipment.shipment_ref,
            actor_id=actor_id,
            metadata={"shipment_id": shipment.id, "purchase_order_ids": po_ids,
                      "dispatch_id": shipment.dispatch_id, "activity_id": activity.id,
                      "old_eta": previous.isoformat(), "new_eta": requested.isoformat(), "remarks": reason},
        )
        db.session.flush()
        message = (f"Shipment {shipment.shipment_ref} for {po_refs}: ETA updated "
                   f"from {previous.isoformat()} to {requested.isoformat()}. Remarks: {reason}")
        event_key = f"shipment-eta:{activity.id}"
        # Use existing recipient/permission and independent system/email
        # preferences. Notification channel errors must not undo the ETA.
        try:
            with db.session.begin_nested():
                requester_ids = tuple(sorted({int(po.requester_id) for po in orders if po.requester_id}))
                for po in orders:
                    if po.requester_id:
                        emit_event(
                            event_code="SHIPMENT_ETA_UPDATED", user_ids=(po.requester_id,),
                            permission_key="procurement_my_orders", capability="view",
                            message=message, source_type="SHIPMENT", source_id=shipment.id,
                            target_action="SHIPMENT_STATUS", event_key=event_key,
                            reference=shipment.shipment_ref, actor_user_id=actor_id,
                        )
                emit_permission_event(
                    event_code="SHIPMENT_ETA_UPDATED", permission_key="procurement_upcoming_shipments",
                    capability="view", exclude_user_ids=requester_ids,
                    message=message, source_type="SHIPMENT", source_id=shipment.id,
                    target_action="SHIPMENT_STATUS", event_key=event_key,
                    reference=shipment.shipment_ref, actor_user_id=actor_id,
                )
        except Exception:
            logger.exception("Shipment ETA updated but notification intent could not be queued shipment_id=%s", shipment_id)
        db.session.commit()
        return shipment
    except ShipmentValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        logger.exception("Shipment ETA update failed shipment_id=%s", shipment_id)
        raise


def update_shipment(
    *,
    shipment_id: int,
    actor_id: int,
    transport_mode,
    dispatch_date,
    expected_arrival_date,
    bl_number=None,
    container_number=None,
    edit_reason=None,
    line_updates=None,
    expected_old_etd=None,
    expected_old_eta=None,
    expected_manifest_version=None,
) -> Shipment:
    """Edit stored Shipment/Dispatch data.

    This is an EDIT workflow, so a reason remains mandatory. Normal status
    progression is intentionally handled by ``progress_shipment_status`` and
    requires confirmation, not a reason.
    """
    mode = str(transport_mode or "").strip().upper()
    if mode not in {TRANSPORT_AIR, TRANSPORT_SEA}:
        raise ShipmentValidationError("Transport Mode must be Air or Sea.")
    ddate = _parse_date(dispatch_date, "Dispatch Date")
    eta = _parse_date(expected_arrival_date, "ETA")
    if eta < ddate:
        raise ShipmentValidationError("ETA cannot be earlier than Dispatch Date.")

    try:
        shipment = db.session.execute(
            select(Shipment).where(
                Shipment.id == shipment_id,
                Shipment.is_active.is_(True),
            ).with_for_update()
        ).scalar_one_or_none()
        if shipment is None:
            raise ShipmentValidationError("Shipment was not found.")
        if shipment.status in {SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}:
            raise ShipmentValidationError("Shipment Quantity and Batch Details are read-only after Cleared from Port.")
        if expected_manifest_version is not None:
            from .batch_corrections import require_manifest_version, ManifestConflictError
            try:
                require_manifest_version(expected_manifest_version, shipment)
            except ManifestConflictError as error:
                raise ShipmentValidationError(str(error)) from None
        if expected_old_etd is not None and _parse_date(expected_old_etd, "Previous ETD") != shipment.dispatch_date:
            raise ShipmentValidationError("ETD has changed since opening Shipment View. Reload and try again.")
        if expected_old_eta is not None and _parse_date(expected_old_eta, "Previous ETA") != shipment.expected_arrival_date:
            raise ShipmentValidationError("ETA has changed since opening Shipment View. Reload and try again.")

        # Editing the planned dispatch date must remain chronologically valid
        # against any actual milestones that have already been confirmed. Actual
        # milestone dates may be in the future for workflow testing.
        if shipment.actual_port_arrival_date and ddate > shipment.actual_port_arrival_date:
            raise ShipmentValidationError("Dispatch Date cannot be after Actual Port Arrival.")
        if shipment.cleared_from_port_date and ddate > shipment.cleared_from_port_date:
            raise ShipmentValidationError("Dispatch Date cannot be after Cleared from Port Date.")
        if shipment.actual_warehouse_arrival_date and ddate > shipment.actual_warehouse_arrival_date:
            raise ShipmentValidationError("Dispatch Date cannot be after legacy Actual Warehouse Arrival.")

        try:
            normalized_bl = shipment.bl_number if bl_number is None else normalize_bl_number(
                bl_number, required=bool(shipment.bl_number)
            )
            normalized_container = shipment.container_number if container_number is None else normalize_container_number(container_number)
        except ShippingIdentifierError as exc:
            raise ShipmentValidationError(str(exc)) from None

        values = {
            "transport_mode": mode,
            "dispatch_date": ddate,
            "expected_arrival_date": eta,
            "bl_number": normalized_bl,
            "container_number": normalized_container,
        }
        changes: dict[str, dict] = {}
        for key, new_value in values.items():
            old_value = getattr(shipment, key)
            if old_value != new_value:
                changes[key] = {"old": _json_value(old_value), "new": _json_value(new_value)}

        raw_line_updates = list(line_updates or [])
        shipment_lines = list(db.session.execute(
            select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id).order_by(ShipmentLine.id).with_for_update()
        ).scalars())
        shipment_line_map = {int(row.id): row for row in shipment_lines}
        dispatch_line_ids = [int(row.dispatch_line_id) for row in shipment_lines]
        dispatch_lines = list(db.session.execute(
            select(PurchaseOrderDispatchLine).where(PurchaseOrderDispatchLine.id.in_(dispatch_line_ids)).order_by(PurchaseOrderDispatchLine.id).with_for_update()
        ).scalars()) if dispatch_line_ids else []
        dispatch_line_map = {int(row.id): row for row in dispatch_lines}
        from SIERRA_HEALTHCARE.app.modules.procurement.ready_models import ReadyDispatchAllocation
        ready_dispatch_lines = set(db.session.scalars(select(ReadyDispatchAllocation.dispatch_line_id)
            .where(ReadyDispatchAllocation.dispatch_line_id.in_(dispatch_line_ids)).distinct())) if dispatch_line_ids else set()
        po_line_ids = sorted({int(row.purchase_order_line_id) for row in shipment_lines})
        if po_line_ids:
            list(db.session.execute(select(PurchaseOrderLine).where(PurchaseOrderLine.id.in_(po_line_ids)).order_by(PurchaseOrderLine.id).with_for_update()).scalars())
        progress_by_line = {}
        for po_id in sorted({int(row.purchase_order_id) for row in shipment_lines}):
            for progress_row in po_line_progress(po_id):
                progress_by_line[int(progress_row["line_id"])] = progress_row

        line_changes = []
        for raw in raw_line_updates:
            try:
                shipment_line_id = int(raw.get("shipment_line_id"))
            except (TypeError, ValueError):
                raise ShipmentValidationError("Selected Shipment Product line is invalid.") from None
            line = shipment_line_map.get(shipment_line_id)
            if line is None:
                raise ShipmentValidationError("Selected Shipment Product line does not belong to this Shipment.")
            dline = dispatch_line_map.get(int(line.dispatch_line_id))
            if dline is None:
                raise ShipmentValidationError("Shipment Dispatch Line linkage is invalid.")
            new_qty = _shipment_qty(raw.get("shipped_qty"), "Shipment Quantity")
            if int(dline.id) in ready_dispatch_lines and new_qty != int(dline.dispatched_qty):
                raise ShipmentValidationError('A Ready-linked Dispatch quantity cannot be rewritten. Delete the eligible Dispatch and review its restored Ready quantities.')
            progress = progress_by_line.get(int(line.purchase_order_line_id))
            if progress is None:
                raise ShipmentValidationError("Shipment PO Line progress could not be resolved.")
            other_qty = int(progress["dispatched"]) - int(dline.dispatched_qty)
            maximum = max(0, int(progress["effective"]) - other_qty)
            if new_qty > maximum:
                raise ShipmentValidationError(
                    f"Maximum quantity for PO {line.purchase_order.po_ref if line.purchase_order else line.purchase_order_id} / Product is {maximum:,}."
                )
            old_batches = list(db.session.execute(
                select(ShipmentLineBatch).where(ShipmentLineBatch.shipment_line_id == line.id, ShipmentLineBatch.is_active.is_(True)).order_by(ShipmentLineBatch.id).with_for_update()
            ).scalars())
            batches = _normalized_batches(raw.get("batches"), shipment_qty=new_qty,existing=old_batches)
            old_batch_payload = [{"batch_number": b.batch_number, "qty": int(b.qty), "mfg_date": b.mfg_date.isoformat(), "exp_date": b.exp_date.isoformat()} for b in old_batches]
            new_batch_payload = [{"batch_number": b["batch_number"], "qty": b["qty"], "mfg_date": b["mfg_date"].isoformat(), "exp_date": b["exp_date"].isoformat()} for b in batches]
            if any(batch.ready_dispatch_allocation_id is not None for batch in old_batches) and old_batch_payload != new_batch_payload:
                raise ShipmentValidationError('Use View Batch Details → Edit Batch Details for a reasoned correction that preserves reviewed Ready sources.')
            if int(line.shipped_qty) == new_qty and old_batch_payload != new_batch_payload:
                raise ShipmentValidationError('Use View Batch Details → Edit Batch Details to correct the outstanding batch manifest.')
            if int(line.shipped_qty) != new_qty or old_batch_payload != new_batch_payload:
                line_changes.append({
                    "shipment_line_id": int(line.id), "purchase_order_line_id": int(line.purchase_order_line_id),
                    "old_qty": int(line.shipped_qty), "new_qty": new_qty,
                    "old_batches": old_batch_payload, "new_batches": new_batch_payload,
                    "maximum_qty": maximum,
                })
                line.shipped_qty = new_qty
                dline.dispatched_qty = new_qty
                # The existing quantity-amendment workflow keeps its original
                # authority. Preserve earlier batch identities and correction
                # lineage instead of matching rows by visible table position.
                from .models import WarehouseReceipt
                if db.session.scalar(select(WarehouseReceipt.id).where(
                        WarehouseReceipt.shipment_id == shipment.id).limit(1)):
                    raise ShipmentValidationError("Shipment quantities cannot be amended after physical receipt.")
                for old_batch in old_batches:
                    old_batch.is_active = False
                for batch_values in batches:
                    db.session.add(ShipmentLineBatch(shipment_line_id=line.id,
                        batch_ref=next_reference("SBT"), **batch_values))
        if line_changes:
            changes["shipment_lines"] = line_changes
        if not changes:
            raise ShipmentValidationError("No changes to save.")
        reason = _reason(edit_reason)
        date_changes = {}
        if ddate != shipment.dispatch_date:
            date_changes.update(old_etd=shipment.dispatch_date.isoformat(), new_etd=ddate.isoformat())
        if eta != shipment.expected_arrival_date:
            date_changes.update(old_eta=shipment.expected_arrival_date.isoformat(), new_eta=eta.isoformat())

        shipment.transport_mode = mode
        shipment.dispatch_date = ddate
        shipment.expected_arrival_date = eta
        shipment.bl_number = normalized_bl
        shipment.container_number = normalized_container
        shipment.updated_at = utcnow()

        dispatch = db.session.execute(
            select(PurchaseOrderDispatch)
            .where(
                PurchaseOrderDispatch.id == shipment.dispatch_id,
                PurchaseOrderDispatch.is_active.is_(True),
            )
            .with_for_update()
        ).scalar_one()
        if line_changes:
            dispatch.dispatched_qty = sum(int(row.dispatched_qty or 0) for row in dispatch_lines)
            shipment.shipped_qty = sum(int(row.shipped_qty or 0) for row in shipment_lines)
        dispatch.transport_mode = mode
        dispatch.dispatch_date = ddate
        dispatch.expected_arrival_date = eta
        dispatch.updated_by = actor_id
        dispatch.updated_at = utcnow()

        activity = _add_activity(
            shipment=shipment,
            actor_id=actor_id,
            activity_type="DATES_UPDATED" if date_changes else "SHIPMENT_UPDATED",
            reason=reason,
            old_status=shipment.status,
            new_status=shipment.status,
            metadata={"changes": changes, "dispatch_ref": dispatch.dispatch_ref,
                      **date_changes, "remarks": reason},
        )
        if date_changes:
            db.session.flush()
        po_ids = sorted(set(db.session.execute(
            select(ShipmentLine.purchase_order_id).where(ShipmentLine.shipment_id == shipment.id)
        ).scalars()))
        pos = list(db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids)).order_by(PurchaseOrder.id).with_for_update()
        ).scalars()) if po_ids else []
        for po in pos:
            refresh_po_status(po)
        add_audit_event(
            module="shipments",
            action="shipment_edited",
            summary=f"Shipment {shipment.shipment_ref} was edited.",
            entity_type="shipment",
            entity_id=shipment.id,
            reference=shipment.shipment_ref,
            metadata={
                "purchase_order_id": shipment.purchase_order_id,
                "purchase_order_ids": po_ids,
                "shipment_ref": shipment.shipment_ref,
                "dispatch_id": shipment.dispatch_id,
                "changes": changes,
                "edit_reason": reason,
            },
            actor_id=actor_id,
        )
        if date_changes:
            previous_parts = []
            for field, name in (("etd", "ETD"), ("eta", "ETA")):
                if f"old_{field}" in date_changes:
                    previous_parts.append(f"{name} {date_changes[f'old_{field}']} → {date_changes[f'new_{field}']}")
            message = (f"Shipment {shipment.shipment_ref} dates updated for "
                       f"{', '.join(po.po_ref for po in pos) or 'PO'}: "
                       f"{' ; '.join(previous_parts)}. Remarks: {reason}")
            event_key = f"shipment-dates:{activity.id}"
            try:
                with db.session.begin_nested():
                    requesters = tuple(sorted({int(po.requester_id) for po in pos if po.requester_id}))
                    for po in pos:
                        if po.requester_id:
                            emit_event(event_code="SHIPMENT_DATES_UPDATED", user_ids=(po.requester_id,),
                                       permission_key="procurement_my_orders", capability="view",
                                       message=message, source_type="SHIPMENT", source_id=shipment.id,
                                       target_action="SHIPMENT_STATUS", event_key=event_key,
                                       reference=shipment.shipment_ref, actor_user_id=actor_id)
                    emit_permission_event(event_code="SHIPMENT_DATES_UPDATED",
                                          permission_key="procurement_upcoming_shipments", capability="view",
                                          exclude_user_ids=requesters, message=message,
                                          source_type="SHIPMENT", source_id=shipment.id,
                                          target_action="SHIPMENT_STATUS", event_key=event_key,
                                          reference=shipment.shipment_ref, actor_user_id=actor_id)
            except Exception as exc:
                logger.warning("Shipment date notification could not be prepared shipment_id=%s exception_type=%s", shipment_id, type(exc).__name__)
        db.session.commit()
        return shipment
    except IntegrityError:
        db.session.rollback()
        raise ShipmentValidationError("Shipment update failed database validation. No changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise


def progress_shipment_status(
    *,
    shipment_id: int,
    actor_id: int,
    requested_status,
    actual_port_arrival_date=None,
    cleared_from_port_date=None,
    actual_warehouse_arrival_date=None,
    sfda_status=None,
    expected_po_id: int | None = None,
    expected_dispatch_id: int | None = None,
) -> Shipment:
    """Confirm exactly one normal Shipment milestone and verify persistence.

    Normal Phase 4 status progression is confirmation-only (no user reason).
    The transition is persisted atomically with its STA activity and audit event.
    After COMMIT a fresh SELECT verifies that PostgreSQL holds the target status.
    """
    status = str(requested_status or "").strip().upper()
    allowed_statuses = {SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT}
    if status not in allowed_statuses:
        raise ShipmentValidationError("Selected Shipment status update is invalid.")

    stage = "request_received"
    logger.info(
        "shipment status request received shipment_id=%s target=%s expected_po_id=%s expected_dispatch_id=%s",
        shipment_id, status, expected_po_id, expected_dispatch_id,
    )
    try:
        stage = "shipment_load"
        shipment = db.session.execute(
            select(Shipment).where(
                Shipment.id == shipment_id,
                Shipment.is_active.is_(True),
            ).with_for_update()
        ).scalar_one_or_none()
        if shipment is None:
            raise ShipmentValidationError("Shipment was not found.")
        logger.info(
            "shipment loaded shipment_id=%s ref=%s current=%s po_id=%s dispatch_id=%s",
            shipment.id, shipment.shipment_ref, shipment.status, shipment.purchase_order_id, shipment.dispatch_id,
        )

        if expected_po_id is not None and shipment.purchase_order_id != int(expected_po_id):
            raise ShipmentValidationError("Shipment does not belong to the selected Purchase Order.")
        if expected_dispatch_id is not None and shipment.dispatch_id != int(expected_dispatch_id):
            raise ShipmentValidationError("Shipment does not belong to the selected Dispatch.")

        expected_next = {
            SHIPMENT_DISPATCHED: SHIPMENT_IN_TRANSIT,
            SHIPMENT_IN_TRANSIT: SHIPMENT_ARRIVED,
            SHIPMENT_ARRIVED: SHIPMENT_CLEARED_PORT,
        }.get(shipment.status)
        if expected_next is None:
            raise ShipmentValidationError("Shipment has already reached the final movement status before physical receiving.")
        if status != expected_next:
            target = status.replace("_", " ").title()
            raise ShipmentValidationError(
                f"Shipment cannot move directly from {shipment.status_label} to {target}."
            )

        old_status = shipment.status
        port_arrival = shipment.actual_port_arrival_date
        cleared_date = shipment.cleared_from_port_date
        warehouse_arrival = shipment.actual_warehouse_arrival_date

        if status == SHIPMENT_ARRIVED:
            port_arrival = _parse_date(actual_port_arrival_date, "Port Arrival Date")
            if port_arrival < shipment.dispatch_date:
                raise ShipmentValidationError("Port Arrival Date cannot be earlier than Dispatch Date.")

        selected_sfda_status = shipment.sfda_status
        if status == SHIPMENT_CLEARED_PORT:
            shipment_lines_for_clear = list(db.session.execute(
                select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id).order_by(ShipmentLine.id).with_for_update()
            ).scalars())
            if not shipment_lines_for_clear:
                raise ShipmentValidationError("Shipment Product lines were not found.")
            clear_batches = list(db.session.execute(
                select(ShipmentLineBatch).where(ShipmentLineBatch.shipment_line_id.in_([row.id for row in shipment_lines_for_clear]), ShipmentLineBatch.is_active.is_(True)).order_by(ShipmentLineBatch.shipment_line_id, ShipmentLineBatch.id).with_for_update()
            ).scalars())
            batch_map = {}
            for batch in clear_batches:
                batch_map.setdefault(int(batch.shipment_line_id), []).append(batch)
            for shipment_line in shipment_lines_for_clear:
                batches = batch_map.get(int(shipment_line.id), [])
                # Batch capture may legitimately be deferred to Warehouse Receiving.
                # When Shipment Batch rows already exist, however, they must remain
                # a complete exact breakdown of the Shipment Line quantity.
                if not batches:
                    continue
                batch_total = sum(int(batch.qty or 0) for batch in batches)
                if batch_total != int(shipment_line.shipped_qty or 0):
                    raise ShipmentValidationError(
                        f"Batch quantities total {batch_total:,} pcs but Shipment Quantity is {int(shipment_line.shipped_qty or 0):,} pcs. Correct Batch Details before clearance."
                    )
            if port_arrival is None:
                raise ShipmentValidationError("Port Arrival Date must be confirmed before Clearance from Port.")
            cleared_date = _parse_date(cleared_from_port_date, "Cleared from Port Date")
            if cleared_date < port_arrival:
                raise ShipmentValidationError("Cleared from Port Date cannot be earlier than Port Arrival Date.")
            if cleared_date < shipment.dispatch_date:
                raise ShipmentValidationError("Cleared from Port Date cannot be earlier than Dispatch Date.")
            try:
                selected_sfda_status = normalize_sfda_status(sfda_status, allow_none=True)
            except ValueError as exc:
                raise ShipmentValidationError(str(exc)) from None

        stage = "shipment_update_flush"
        shipment.status = status
        shipment.actual_port_arrival_date = port_arrival
        shipment.cleared_from_port_date = cleared_date
        shipment.actual_warehouse_arrival_date = warehouse_arrival
        if status == SHIPMENT_CLEARED_PORT:
            shipment.sfda_status = selected_sfda_status
        shipment.updated_at = utcnow()
        db.session.flush()
        logger.info("shipment status row flushed shipment_id=%s %s->%s", shipment.id, old_status, status)

        stage = "relationship_validation"
        dispatch = db.session.execute(
            select(PurchaseOrderDispatch).where(
                PurchaseOrderDispatch.id == shipment.dispatch_id,
                PurchaseOrderDispatch.is_active.is_(True),
            )
        ).scalar_one_or_none()
        if dispatch is None:
            raise ShipmentValidationError("Shipment Dispatch linkage is invalid.")
        po_ids = sorted(set(db.session.execute(
            select(ShipmentLine.purchase_order_id).where(ShipmentLine.shipment_id == shipment.id)
        ).scalars()))
        if not po_ids:
            raise ShipmentValidationError("Shipment Purchase Order lines were not found.")
        pos = list(db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids)).order_by(PurchaseOrder.id).with_for_update()
        ).scalars())
        if len(pos) != len(po_ids):
            raise ShipmentValidationError("Shipment Purchase Order linkage is invalid.")
        if expected_po_id is not None and int(expected_po_id) not in po_ids:
            raise ShipmentValidationError("Shipment does not belong to the selected Purchase Order.")

        metadata = {"dispatch_ref": dispatch.dispatch_ref, "confirmed": True}
        if status == SHIPMENT_ARRIVED:
            metadata["actual_port_arrival_date"] = port_arrival.isoformat()
        elif status == SHIPMENT_CLEARED_PORT:
            metadata["cleared_from_port_date"] = cleared_date.isoformat()
            metadata["sfda_status"] = selected_sfda_status

        stage = "activity_insert"
        activity = _add_activity(
            shipment=shipment,
            actor_id=actor_id,
            activity_type="STATUS_CHANGED",
            reason=None,
            old_status=old_status,
            new_status=status,
            metadata=metadata,
        )
        db.session.flush()
        logger.info("shipment activity created shipment_id=%s activity_ref=%s", shipment.id, activity.activity_ref)

        stage = "po_status_refresh"
        for po in pos:
            refresh_po_status(po)

        stage = "audit_insert"
        add_audit_event(
            module="shipments",
            action="shipment_status_updated",
            summary=f"Shipment {shipment.shipment_ref} moved from {old_status.replace('_', ' ').title()} to {shipment.status_label}.",
            entity_type="shipment",
            entity_id=shipment.id,
            reference=shipment.shipment_ref,
            metadata={
                "purchase_order_id": shipment.purchase_order_id,
                "purchase_order_ids": po_ids,
                "dispatch_id": shipment.dispatch_id,
                "dispatch_ref": dispatch.dispatch_ref,
                "shipment_ref": shipment.shipment_ref,
                "old_status": old_status,
                "new_status": status,
                "actual_port_arrival_date": port_arrival.isoformat() if port_arrival else None,
                "cleared_from_port_date": cleared_date.isoformat() if cleared_date else None,
                "actual_warehouse_arrival_date": warehouse_arrival.isoformat() if warehouse_arrival else None,
                "sfda_status": shipment.sfda_status,
                "confirmation_only": True,
                "activity_ref": activity.activity_ref,
            },
            actor_id=actor_id,
        )
        db.session.flush()
        logger.info("shipment audit created shipment_id=%s target=%s", shipment.id, status)

        requester_targets = {}
        for po in pos:
            if po.requester_id is not None:
                requester_targets.setdefault(int(po.requester_id), (int(po.id), po.po_ref))
        requester_ids = tuple(sorted(requester_targets))
        po_refs = ", ".join(po.po_ref for po in pos)
        lifecycle = {
            SHIPMENT_IN_TRANSIT: (
                "SHIPMENT_IN_TRANSIT",
                f"Shipment {dispatch.dispatch_ref} for {po_refs} is now in transit.",
            ),
            SHIPMENT_ARRIVED: (
                "SHIPMENT_ARRIVED_PORT",
                f"Shipment {dispatch.dispatch_ref} for {po_refs} has arrived at port.",
            ),
            SHIPMENT_CLEARED_PORT: (
                "SHIPMENT_CLEARED_PORT",
                f"Shipment {dispatch.dispatch_ref} for {po_refs} has cleared the port.",
            ),
        }
        event_code, event_message = lifecycle[status]
        event_key = f"shipment-status:{activity.id}:{status.lower()}"
        for requester_id, (requester_po_id, requester_po_ref) in requester_targets.items():
            emit_event(
                event_code=event_code, user_ids=(requester_id,), permission_key="procurement_my_orders",
                message=event_message, source_type="PURCHASE_ORDER", source_id=requester_po_id,
                target_action="PROCUREMENT_MY_ORDER", event_key=event_key, reference=requester_po_ref,
            )
        emit_permission_event(
            event_code=event_code, permission_key="procurement_upcoming_shipments", capability="view",
            exclude_user_ids=requester_ids, message=event_message, source_type="SHIPMENT", source_id=shipment.id,
            target_action="SHIPMENT_STATUS", event_key=event_key, reference=dispatch.dispatch_ref,
        )
        if status == SHIPMENT_CLEARED_PORT:
            # Cleared from port means the stock is on the way to the warehouse;
            # physical Warehouse Receiving becomes actionable only after the
            # separate ARRIVED_AT_WAREHOUSE event.
            warehouse_message = (
                f"Shipment {dispatch.dispatch_ref} for {po_refs} has cleared the port and is now expected at the warehouse. "
                f"ETA: {shipment.expected_arrival_date.isoformat() if shipment.expected_arrival_date else 'Not set'}."
            )
            emit_permission_event(
                event_code="SHIPMENT_ON_WAY_WAREHOUSE", permission_key="warehouse_receipt", capability="edit",
                exclude_user_ids=(actor_id,), message=warehouse_message, source_type="SHIPMENT", source_id=shipment.id,
                target_action="WAREHOUSE_RECEIPT", event_key=f"shipment-on-way-warehouse:{activity.id}",
                reference=dispatch.dispatch_ref,
            )

        stage = "commit"
        db.session.commit()
        logger.info("shipment status commit succeeded shipment_id=%s target=%s activity_ref=%s", shipment.id, status, activity.activity_ref)

        # Do not trust the in-memory object as proof. Re-query after COMMIT.
        stage = "post_commit_verify"
        db.session.expire_all()
        persisted = db.session.execute(select(Shipment).where(Shipment.id == shipment_id)).scalar_one_or_none()
        if persisted is None or persisted.status != status:
            logger.error(
                "shipment persistence verification failed shipment_id=%s expected=%s actual=%s",
                shipment_id, status, persisted.status if persisted else None,
            )
            raise ShipmentValidationError("Shipment status could not be verified after save. Check the server log before retrying.")
        persisted._transition_activity_ref = activity.activity_ref
        logger.info("shipment persistence verified shipment_id=%s status=%s", shipment_id, persisted.status)
        return persisted
    except IntegrityError as exc:
        db.session.rollback()
        raw = str(getattr(exc, "orig", exc))
        logger.exception("shipment status database validation failed stage=%s shipment_id=%s target=%s", stage, shipment_id, status)
        lowered = raw.lower()
        if "shipment_activities" in lowered and "reason" in lowered:
            raise ShipmentValidationError(
                "Shipment status activity could not be saved because the database still requires an activity reason. "
                "Apply Alembic migrations through 20260908_0012 and retry."
            ) from None
        raise ShipmentValidationError("Shipment status update failed database validation. No changes were saved.") from None
    except ShipmentValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        logger.exception("shipment status transition failed stage=%s shipment_id=%s target=%s", stage, shipment_id, status)
        raise

