from __future__ import annotations

from datetime import date, datetime
import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.audit import add_audit_event
from app.core.change_control import ChangeReasonError, normalize_reason
from app.core.references import next_serial_reference
from app.core.timezone import utcnow
from app.extensions import db
from app.modules.inventory.sfda import normalize_sfda_status
from app.modules.notifications.services import emit_event, emit_permission_event
from app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch, TRANSPORT_AIR, TRANSPORT_SEA
from app.modules.procurement.services import refresh_po_status
from app.modules.shipments.identifiers import ShippingIdentifierError, normalize_bl_number, normalize_container_number
from app.modules.shipments.models import (
    SHIPMENT_ARRIVED,
    SHIPMENT_CLEARED_PORT,
    SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_DISPATCHED,
    SHIPMENT_IN_TRANSIT,
    Shipment,
    ShipmentActivity,
    ShipmentLine,
)


logger = logging.getLogger(__name__)


class ShipmentValidationError(ValueError):
    pass


def _parse_date(value, label: str) -> date:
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
        if not changes:
            raise ShipmentValidationError("No changes to save.")
        reason = _reason(edit_reason)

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
        dispatch.transport_mode = mode
        dispatch.dispatch_date = ddate
        dispatch.expected_arrival_date = eta
        dispatch.updated_by = actor_id
        dispatch.updated_at = utcnow()

        _add_activity(
            shipment=shipment,
            actor_id=actor_id,
            activity_type="SHIPMENT_UPDATED",
            reason=reason,
            old_status=shipment.status,
            new_status=shipment.status,
            metadata={"changes": changes, "dispatch_ref": dispatch.dispatch_ref},
        )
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

