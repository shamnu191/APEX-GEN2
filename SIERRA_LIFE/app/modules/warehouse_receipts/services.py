from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.references import next_serial_reference
from SIERRA_LIFE.app.core.timezone import business_today, utcnow
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.damage_reports.models import WarehouseDamageReport
from SIERRA_LIFE.app.modules.shortage_reports.models import SHORTAGE_SOURCE_PURCHASE, WarehouseShortageReport
from SIERRA_LIFE.app.modules.inventory.sfda import SFDA_CLEARED, SFDA_PENDING, normalize_sfda_status
from SIERRA_LIFE.app.modules.notifications.services import emit_event, emit_permission_event
from SIERRA_LIFE.app.modules.inventory.models import (
    INBOUND_ALLOCATED,
    INBOUND_AWAITING_ALLOCATION,
    INBOUND_PARTIALLY_ALLOCATED,
    INBOUND_SOURCE_PURCHASE,
    InboundReceipt,
    InboundReceiptBatch,
    InboundReceiptLine,
    InventoryReceipt,
    InventoryReceiptLocation,
    StockActivity,
)
from SIERRA_LIFE.app.modules.inventory.services import (
    InventoryValidationError,
    create_receipt_in_transaction,
    normalize_receipt_values,
    record_stock_activity,
    _place_purchase_batches_from_unallocated,
    _refresh_inbound_allocation_status,
)
from SIERRA_LIFE.app.modules.locations.services import ensure_unallocated_location
from SIERRA_LIFE.app.modules.warehouses.models import Warehouse
from ..warehouses.destinations import destination_warehouse_clause
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder
from SIERRA_LIFE.app.modules.procurement.services import po_progress, refresh_po_status
from SIERRA_LIFE.app.modules.shipments.models import (
    SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_CLEARED_PORT,
    SHIPMENT_RECEIVED_WAREHOUSE,
    Shipment,
    ShipmentActivity,
    ShipmentLine,
    ShipmentLineBatch,
    WarehouseReceipt,
)

# Warehouse Receiving workflow state is intentionally separate from Shipment
# movement status. A partially physically received Shipment is still awaiting
# receipt. Once fully physically accounted it either awaits good-stock location
# allocation or is complete.
RECEIVING_AWAITING_ARRIVAL = "AWAITING_WAREHOUSE_ARRIVAL"
RECEIVING_AWAITING = "AWAITING_RECEIPT"
RECEIVING_AWAITING_ALLOCATION = "AWAITING_ALLOCATION"
RECEIVING_ALLOCATED = "ALLOCATED"

# Backward-compatible names retained for older imports/verifiers. They map to
# the new workflow states and are not exposed as separate UI statuses.
RECEIVING_PARTIAL = RECEIVING_AWAITING
RECEIVING_RECEIVED = RECEIVING_ALLOCATED
RECEIVING_RECEIVED_DAMAGE = RECEIVING_ALLOCATED

RECEIVING_STATUS_LABELS = {
    RECEIVING_AWAITING_ARRIVAL: "Awaiting Warehouse Arrival",
    RECEIVING_AWAITING: "Awaiting Receipt",
    RECEIVING_AWAITING_ALLOCATION: "Awaiting Allocation",
    RECEIVING_ALLOCATED: "Allocated",
}


class WarehouseReceiptValidationError(ValueError):
    pass


def _require_life_receiving(shipment, *, expected_route_version=None, arrival=False):
    from SIERRA_LIFE.app.modules.shipments.arrival_routing import require_life_destination
    try:
        return require_life_destination(shipment, expected_route_version=expected_route_version, arrival=arrival)
    except ValueError as exc:
        raise WarehouseReceiptValidationError(str(exc)) from None


def _parse_business_date(value, label: str) -> date:
    if label in ('Warehouse Arrival Date', 'Actual Warehouse Arrival Date'):
        from apex_runtime.business_dates import actual
        try:return actual(value,label)
        except ValueError as error:raise WarehouseReceiptValidationError(str(error)) from None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        raise WarehouseReceiptValidationError(f"{label} is required.")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise WarehouseReceiptValidationError(f"{label} must be a valid date.") from None


@dataclass(frozen=True)
class ReceivingProgress:
    shipment_qty: int
    accounted_qty: int
    accepted_qty: int
    damage_qty: int
    missing_qty: int
    remaining_qty: int
    allocated_qty: int
    awaiting_allocation_qty: int
    status: str

    @property
    def received_qty(self) -> int:
        """Backward-compatible alias: physical accounted quantity."""
        return self.accounted_qty

    @property
    def status_label(self) -> str:
        return RECEIVING_STATUS_LABELS[self.status]


def _whole(value, label: str, *, allow_zero: bool = False) -> int:
    if value is None or isinstance(value, bool):
        if allow_zero and value in (None, ""):
            return 0
        raise WarehouseReceiptValidationError(f"{label} is required.")
    if isinstance(value, int):
        qty = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise WarehouseReceiptValidationError(f"{label} must be a whole number.")
        qty = int(value)
    else:
        text = str(value).strip()
        if allow_zero and text == "":
            return 0
        if not text or not text.isdigit():
            raise WarehouseReceiptValidationError(f"{label} must be a whole number.")
        qty = int(text)
    if qty < 0 or (qty == 0 and not allow_zero):
        suffix = "zero or greater" if allow_zero else "greater than zero"
        raise WarehouseReceiptValidationError(f"{label} must be {suffix}.")
    if qty > 9_223_372_036_854_775_807:
        raise WarehouseReceiptValidationError(f"{label} is too large.")
    return qty


def _bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().casefold() in {"1", "true", "yes", "on"}


def _damage_values(*, damage_found, damage_qty, damage_remarks) -> tuple[int, str | None]:
    if not _bool(damage_found):
        return 0, None
    qty = _whole(damage_qty, "Damage Quantity")
    remarks = str(damage_remarks or "").strip()
    if not remarks:
        raise WarehouseReceiptValidationError("Damage Remarks are required.")
    return qty, remarks


def _progress_from_values(
    shipment_qty: int,
    accounted_qty: int,
    accepted_qty: int,
    *,
    missing_qty: int = 0,
    allocated_qty: int = 0,
    awaiting_allocation_qty: int = 0,
) -> ReceivingProgress:
    shipped = max(0, int(shipment_qty or 0))
    accounted = max(0, int(accounted_qty or 0))
    accepted = max(0, int(accepted_qty or 0))
    missing = max(0, int(missing_qty or 0))
    damage = max(0, accounted - accepted - missing)
    remaining = max(0, shipped - accounted)
    allocated = max(0, min(accepted, int(allocated_qty or 0)))
    awaiting = max(0, min(accepted, int(awaiting_allocation_qty or 0)))
    if remaining > 0:
        status = RECEIVING_AWAITING
    elif awaiting > 0:
        status = RECEIVING_AWAITING_ALLOCATION
    else:
        status = RECEIVING_ALLOCATED
    return ReceivingProgress(shipped, accounted, accepted, damage, missing, remaining, allocated, awaiting, status)


def current_unallocated_by_inventory(receipts) -> dict[int, int]:
    """One grouped balance lookup, avoiding post-receipt false 'placed' status."""
    from SIERRA_LIFE.app.modules.inventory.balances import inventory_location_balance_subquery
    from SIERRA_LIFE.app.modules.locations.models import Location, LOCATION_KIND_UNALLOCATED
    ids = tuple({int(r.inventory_receipt_id) for r in receipts if r.inventory_receipt_id is not None})
    if not ids:
        return {}
    b = inventory_location_balance_subquery("receiving_live_unallocated")
    stmt = (select(b.c.receipt_id, func.coalesce(func.sum(b.c.remaining_qty), 0).label("pending"))
            .select_from(b).join(Location, Location.id == b.c.location_id)
            .where(b.c.receipt_id.in_(ids), Location.location_kind == LOCATION_KIND_UNALLOCATED)
            .group_by(b.c.receipt_id))
    return {int(row.receipt_id): int(row.pending or 0) for row in db.session.execute(stmt)}


def _pending_placement(receipts, live: dict[int, int]):
    return sum(int(r.accepted_qty or 0) if r.inventory_receipt_id is None
               else live.get(int(r.inventory_receipt_id), 0) for r in receipts)


def receiving_progress(shipment_id: int) -> ReceivingProgress:
    shipment = db.session.get(Shipment, int(shipment_id))
    if shipment is None:
        raise WarehouseReceiptValidationError("Shipment was not found.")
    receipts = list(db.session.execute(select(WarehouseReceipt).where(WarehouseReceipt.shipment_id == int(shipment_id))).scalars())
    live = current_unallocated_by_inventory(receipts)
    accounted = sum(int(row.received_qty or 0) for row in receipts)
    accepted = sum(int(row.accepted_qty or 0) for row in receipts)
    missing = sum(int(row.missing_qty or 0) for row in receipts)
    awaiting = _pending_placement(receipts, live)
    return _progress_from_values(int(shipment.shipped_qty), accounted, accepted,
                                 missing_qty=missing, allocated_qty=accepted-awaiting,
                                 awaiting_allocation_qty=awaiting)
def receiving_progress_for_line(shipment_line: ShipmentLine, receipts=None, *, live_unallocated=None) -> ReceivingProgress:
    rows = list(receipts if receipts is not None else (shipment_line.warehouse_receipts or []))
    live = current_unallocated_by_inventory(rows) if live_unallocated is None else live_unallocated
    accounted = sum(int(row.received_qty or 0) for row in rows)
    accepted = sum(int(row.accepted_qty or 0) for row in rows)
    missing = sum(int(row.missing_qty or 0) for row in rows)
    awaiting = _pending_placement(rows, live)
    return _progress_from_values(int(shipment_line.shipped_qty), accounted, accepted,
                                 missing_qty=missing, allocated_qty=accepted-awaiting,
                                 awaiting_allocation_qty=awaiting)


def receiving_progress_for_shipment(shipment: Shipment, *, live_unallocated=None) -> ReceivingProgress:
    receipts = list(getattr(shipment, "warehouse_receipts", []) or [])
    live = current_unallocated_by_inventory(receipts) if live_unallocated is None else live_unallocated
    accounted = sum(int(row.received_qty or 0) for row in receipts)
    accepted = sum(int(row.accepted_qty or 0) for row in receipts)
    missing = sum(int(row.missing_qty or 0) for row in receipts)
    awaiting = _pending_placement(receipts, live)
    return _progress_from_values(int(shipment.shipped_qty), accounted, accepted,
                                 missing_qty=missing, allocated_qty=accepted-awaiting,
                                 awaiting_allocation_qty=awaiting)


def _validate_local_line_balances(locked_pos, requested_by_line):
    """An old Shipment must not receive goods already received directly locally."""
    from SIERRA_LIFE.app.modules.procurement.receiving_balance import ReceiptBalanceError, validate_combined_receipt_capacity
    try:
        validate_combined_receipt_capacity(locked_pos=locked_pos,requested_by_line=requested_by_line)
    except ReceiptBalanceError as exc:
        raise WarehouseReceiptValidationError(str(exc)) from exc


def _po_accounted_qty(po_id: int) -> int:
    value = db.session.execute(
        select(func.coalesce(func.sum(WarehouseReceipt.received_qty), 0)).where(
            WarehouseReceipt.purchase_order_id == po_id
        )
    ).scalar_one()
    return int(value or 0)


def _refresh_inbound_status(inbound: InboundReceipt) -> str:
    """Refresh allocation status from normalized Good lines and batches.

    A Good line with no Batch yet is *awaiting allocation*, not allocated. This
    is essential for the corrected receive-first / batch-later workflow.
    """
    good_lines = [line for line in (inbound.lines or []) if int(line.good_qty or 0) > 0]
    if not good_lines:
        inbound.status = INBOUND_ALLOCATED
        inbound.updated_at = utcnow()
        return inbound.status

    complete = 0
    started = 0
    for line in good_lines:
        batches = list(line.batches or [])
        batch_total = sum(int(batch.quantity or 0) for batch in batches)
        allocated_total = sum(int(batch.quantity or 0) for batch in batches if batch.inventory_receipt_id is not None)
        if batches or allocated_total:
            started += 1
        if batch_total == int(line.good_qty) and batches and allocated_total == int(line.good_qty):
            complete += 1

    if complete == len(good_lines):
        inbound.status = INBOUND_ALLOCATED
    elif started or complete:
        inbound.status = INBOUND_PARTIALLY_ALLOCATED
    else:
        inbound.status = INBOUND_AWAITING_ALLOCATION
    inbound.updated_at = utcnow()
    return inbound.status


def confirm_warehouse_arrival(*, shipment_id: int, actor_id: int, warehouse_arrival_date, expected_route_version=None) -> Shipment:
    """Warehouse takes custody after Port clearance and confirms physical arrival.

    Procurement's Shipments stops at CLEARED_FROM_PORT. This dedicated
    Warehouse action owns the next movement milestone and keeps the same persisted
    Shipment/status history rather than creating a duplicate queue record.
    """
    arrival = _parse_business_date(warehouse_arrival_date, "Warehouse Arrival Date")
    if expected_route_version is None:
        raise WarehouseReceiptValidationError("Reload the receiving queue to obtain the current routing authorization before Confirm Arrival.")
    try:
        shipment = db.session.execute(
            select(Shipment).where(Shipment.id == int(shipment_id)).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if shipment is None:
            raise WarehouseReceiptValidationError("Shipment was not found.")
        _require_life_receiving(shipment, expected_route_version=expected_route_version)
        if shipment.status != SHIPMENT_CLEARED_PORT:
            if shipment.status in {SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}:
                raise WarehouseReceiptValidationError("Warehouse arrival has already been confirmed for this Shipment.")
            raise WarehouseReceiptValidationError("Warehouse arrival can be confirmed only after the Shipment is Cleared from Port.")
        if shipment.cleared_from_port_date is None:
            raise WarehouseReceiptValidationError("Cleared from Port Date is missing for this Shipment.")
        if arrival < shipment.cleared_from_port_date:
            raise WarehouseReceiptValidationError("Warehouse Arrival Date cannot be earlier than Cleared from Port Date.")
        if shipment.dispatch_date and arrival < shipment.dispatch_date:
            raise WarehouseReceiptValidationError("Warehouse Arrival Date cannot be earlier than Dispatch Date.")

        po_ids = sorted(set(db.session.execute(
            select(ShipmentLine.purchase_order_id).where(ShipmentLine.shipment_id == shipment.id)
        ).scalars()))
        locked_pos = list(db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids)).order_by(PurchaseOrder.id).with_for_update()
        ).scalars()) if po_ids else []
        if po_ids and len(locked_pos) != len(po_ids):
            raise WarehouseReceiptValidationError("Shipment Purchase Order linkage is invalid.")

        old_status = shipment.status
        arrival_route = _require_life_receiving(shipment, expected_route_version=expected_route_version, arrival=True)
        arrival_route.authorization_date = arrival
        shipment.status = SHIPMENT_ARRIVED_WAREHOUSE
        shipment.actual_warehouse_arrival_date = arrival
        shipment.updated_at = utcnow()
        db.session.flush()

        activity = ShipmentActivity(
            activity_ref=next_serial_reference("STA", pad=6),
            shipment_id=shipment.id,
            purchase_order_id=shipment.purchase_order_id,
            activity_type="STATUS_CHANGED",
            old_status=old_status,
            new_status=SHIPMENT_ARRIVED_WAREHOUSE,
            reason=None,
            performed_by=actor_id,
            created_at=utcnow(),
            activity_metadata={
                "shipment_ref": shipment.shipment_ref,
                "dispatch_id": shipment.dispatch_id,
                "purchase_order_ids": po_ids,
                "actual_warehouse_arrival_date": arrival.isoformat(),
                "confirmed_from": "WAREHOUSE_RECEIPT",
            },
        )
        db.session.add(activity)
        db.session.flush()
        for po in locked_pos:
            refresh_po_status(po)

        add_audit_event(
            module="warehouse_receipt",
            action="shipment_warehouse_arrival_confirmed",
            summary=f"Warehouse confirmed Shipment {shipment.shipment_ref} arrived in Warehouse on {arrival.isoformat()}.",
            entity_type="shipment",
            entity_id=shipment.id,
            reference=shipment.shipment_ref,
            metadata={
                "shipment_id": shipment.id,
                "dispatch_id": shipment.dispatch_id,
                "purchase_order_ids": po_ids,
                "old_status": old_status,
                "new_status": SHIPMENT_ARRIVED_WAREHOUSE,
                "actual_warehouse_arrival_date": arrival.isoformat(),
                "activity_ref": activity.activity_ref,
            },
            actor_id=actor_id,
        )
        dispatch_ref = shipment.dispatch.dispatch_ref if shipment.dispatch else shipment.shipment_ref
        po_refs = ", ".join(po.po_ref for po in locked_pos)
        emit_permission_event(
            event_code="SHIPMENT_READY_RECEIVING", permission_key="warehouse_receipt", capability="edit",
            exclude_user_ids=(actor_id,),
            message=f"Shipment {dispatch_ref} for {po_refs or shipment.shipment_ref} is ready for warehouse receiving.",
            source_type="SHIPMENT", source_id=shipment.id, target_action="WAREHOUSE_RECEIPT",
            event_key=f"shipment-ready-receiving:{activity.id}", reference=dispatch_ref,
        )
        db.session.commit()
        db.session.expire_all()
        persisted = db.session.get(Shipment, shipment.id)
        if persisted is None or persisted.status != SHIPMENT_ARRIVED_WAREHOUSE:
            raise WarehouseReceiptValidationError("Warehouse arrival could not be verified after save.")
        return persisted
    except IntegrityError:
        db.session.rollback()
        raise WarehouseReceiptValidationError("Warehouse arrival failed database validation. No Shipment changes were saved.") from None
    except WarehouseReceiptValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        raise


def receive_shipment_lines(
    *,
    shipment_id: int,
    actor_id: int,
    lines: Iterable[dict],
    sfda_status=None,
) -> tuple[list[WarehouseReceipt], list[WarehouseDamageReport], ReceivingProgress, InboundReceipt]:
    """Atomically physically receive one Shipment across all submitted source lines.

    The physical stage records only Good/Damage/Missing quantities. It intentionally
    does not collect Batch, MFG, EXP or Location. Good quantity is represented
    by InboundReceiptLine and is completed later from Pending Allocation.
    """
    submitted = list(lines or [])
    if not submitted:
        raise WarehouseReceiptValidationError("At least one Shipment line is required for physical receipt.")

    normalized: list[dict] = []
    seen_line_ids: set[int] = set()
    for index, row in enumerate(submitted, start=1):
        if not isinstance(row, dict):
            raise WarehouseReceiptValidationError(f"Shipment line {index} is invalid.")
        try:
            line_id = int(row.get("shipment_line_id"))
        except (TypeError, ValueError):
            raise WarehouseReceiptValidationError(f"Shipment line {index} is invalid.") from None
        if line_id in seen_line_ids:
            raise WarehouseReceiptValidationError("The same Shipment line cannot be submitted twice.")
        seen_line_ids.add(line_id)
        good = _whole(row.get("good_qty"), f"Line {index} Good Quantity", allow_zero=True)
        damage = _whole(row.get("damage_qty"), f"Line {index} Damage Quantity", allow_zero=True)
        missing = _whole(row.get("missing_qty"), f"Line {index} Missing Quantity", allow_zero=True)
        reason = str(row.get("damage_remarks") or "").strip() or None
        if damage > 0 and not reason:
            raise WarehouseReceiptValidationError(f"Line {index} Damage Reason is required when Damage Quantity is greater than zero.")
        if damage == 0:
            reason = None
        normalized.append({"shipment_line_id": line_id, "good_qty": good, "damage_qty": damage, "missing_qty": missing, "damage_remarks": reason})

    try:
        shipment = db.session.execute(
            select(Shipment).where(Shipment.id == int(shipment_id)).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if shipment is None:
            raise WarehouseReceiptValidationError("Shipment was not found.")
        _require_life_receiving(shipment)
        if shipment.status != SHIPMENT_ARRIVED_WAREHOUSE:
            raise WarehouseReceiptValidationError(
                "Physical Warehouse Receipt becomes available only after Warehouse confirms the Shipment Arrived in Warehouse."
            )
        if shipment.sfda_status in {SFDA_CLEARED, SFDA_PENDING}:
            receipt_sfda_status = shipment.sfda_status
        else:
            try:
                receipt_sfda_status = normalize_sfda_status(sfda_status)
            except ValueError:
                raise WarehouseReceiptValidationError(
                    "SFDA Status is required before final Warehouse Receipt. Select SFDA Cleared or SFDA Pending."
                ) from None

        shipment_lines = list(db.session.execute(
            select(ShipmentLine)
            .where(ShipmentLine.shipment_id == shipment.id)
            .order_by(ShipmentLine.id)
            .with_for_update()
        ).scalars())
        line_map = {int(line.id): line for line in shipment_lines}
        if not shipment_lines:
            raise WarehouseReceiptValidationError("Shipment Product lines could not be resolved.")
        if any(row["shipment_line_id"] not in line_map for row in normalized):
            raise WarehouseReceiptValidationError("One or more submitted Products do not belong to this Shipment.")

        # Lock current receipt projections once and validate every selected line
        # before creating anything. This makes the final confirmation atomic.
        existing_receipts = list(db.session.execute(
            select(WarehouseReceipt)
            .where(WarehouseReceipt.shipment_id == shipment.id)
            .order_by(WarehouseReceipt.id)
            .with_for_update()
        ).scalars())
        receipts_by_line: dict[int, list[WarehouseReceipt]] = {}
        for receipt in existing_receipts:
            if receipt.shipment_line_id is not None:
                receipts_by_line.setdefault(int(receipt.shipment_line_id), []).append(receipt)

        pending_rows: list[tuple[ShipmentLine, ReceivingProgress]] = []
        for shipment_line in shipment_lines:
            before = receiving_progress_for_line(shipment_line, receipts_by_line.get(shipment_line.id, []))
            if before.remaining_qty > 0:
                pending_rows.append((shipment_line, before))

        if not pending_rows:
            raise WarehouseReceiptValidationError("This Shipment has already been fully physically accounted for.")

        # Full-shipment-only rule: one confirmation must include every still-pending
        # Shipment line. Historical completed lines remain read-only and are not
        # resubmitted, but no currently pending Product can be omitted or left partial.
        pending_ids = {int(line.id) for line, _ in pending_rows}
        submitted_ids = {int(row["shipment_line_id"]) for row in normalized}
        missing_ids = pending_ids - submitted_ids
        extra_ids = submitted_ids - pending_ids
        if missing_ids:
            raise WarehouseReceiptValidationError(
                "Warehouse Receipt must fully account for every remaining Shipment line in one confirmation. "
                "One or more Products are missing from the submitted receipt."
            )
        if extra_ids:
            raise WarehouseReceiptValidationError(
                "One or more submitted Shipment lines are already fully accounted for and cannot be received again."
            )

        normalized_by_id = {int(row["shipment_line_id"]): row for row in normalized}
        for shipment_line, before in pending_rows:
            row = normalized_by_id[int(shipment_line.id)]
            accounted_now = int(row["good_qty"]) + int(row["damage_qty"]) + int(row["missing_qty"])
            row["expected_qty"] = int(before.remaining_qty)
            if accounted_now != before.remaining_qty:
                remaining_after = int(before.remaining_qty) - accounted_now
                if remaining_after < 0:
                    raise WarehouseReceiptValidationError(
                        f"Shipment line {shipment_line.id} is over-accounted by {abs(remaining_after):,}. "
                        f"Good Quantity plus Damage Quantity plus Missing Quantity must equal exactly {before.remaining_qty:,}."
                    )
                raise WarehouseReceiptValidationError(
                    f"Shipment line {shipment_line.id} still has {remaining_after:,} unaccounted. "
                    f"Good Quantity plus Damage Quantity plus Missing Quantity must equal exactly {before.remaining_qty:,}."
                )

        active_rows = [normalized_by_id[int(line.id)] for line, _ in pending_rows]

        po_ids = sorted({int(line.purchase_order_id) for line in shipment_lines})
        locked_pos = list(db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids)).order_by(PurchaseOrder.id).with_for_update()
        ).scalars()) if po_ids else []
        if len(locked_pos) != len(po_ids):
            raise WarehouseReceiptValidationError("Shipment Purchase Order linkage is invalid.")

        active_po_ids = sorted({int(line_map[row["shipment_line_id"]].purchase_order_id) for row in active_rows})
        requested_by_line={}
        for row in active_rows:
            po_line_id=int(line_map[row["shipment_line_id"]].purchase_order_line_id)
            requested_by_line[po_line_id]=requested_by_line.get(po_line_id,0)+int(row["good_qty"])+int(row["damage_qty"])
        _validate_local_line_balances(locked_pos,requested_by_line)
        inbound = InboundReceipt(
            receipt_ref=next_serial_reference("INB", pad=6),
            source_type=INBOUND_SOURCE_PURCHASE,
            purchase_order_id=active_po_ids[0] if len(active_po_ids) == 1 else None,
            shipment_id=shipment.id,
            dispatch_id=shipment.dispatch_id,
            status=INBOUND_AWAITING_ALLOCATION if any(int(row["good_qty"]) > 0 for row in active_rows) else INBOUND_ALLOCATED,
            created_by=actor_id,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        db.session.add(inbound)
        db.session.flush()

        created_receipts: list[WarehouseReceipt] = []
        created_inbound_lines: list[InboundReceiptLine] = []
        damage_reports: list[WarehouseDamageReport] = []
        line_audit_rows: list[dict] = []
        for row in active_rows:
            shipment_line = line_map[row["shipment_line_id"]]
            good = int(row["good_qty"])
            damage = int(row["damage_qty"])
            missing = int(row["missing_qty"])
            accounted = good + damage + missing

            receipt = WarehouseReceipt(
                receipt_ref=next_serial_reference("RCV", pad=6),
                purchase_order_id=int(shipment_line.purchase_order_id),
                shipment_id=shipment.id,
                shipment_line_id=shipment_line.id,
                dispatch_id=shipment.dispatch_id,
                inventory_receipt_id=None,
                received_qty=accounted,
                accepted_qty=good,
                missing_qty=missing,
                batch=None,
                mfg_date=None,
                exp_date=None,
                sfda_status=receipt_sfda_status,
                created_by=actor_id,
                created_at=utcnow(),
            )
            db.session.add(receipt)
            db.session.flush()
            created_receipts.append(receipt)

            inbound_line = InboundReceiptLine(
                inbound_receipt_id=inbound.id,
                item_id=shipment_line.item_id,
                shipment_line_id=shipment_line.id,
                warehouse_receipt_id=receipt.id,
                received_qty=accounted,
                good_qty=good,
                damage_qty=damage,
                missing_qty=missing,
                damage_remarks=row["damage_remarks"],
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            db.session.add(inbound_line)
            db.session.flush()
            created_inbound_lines.append(inbound_line)

            damage_report = None
            if damage > 0:
                damage_report = WarehouseDamageReport(
                    damage_ref=next_serial_reference("DMG", pad=6),
                    purchase_order_id=int(shipment_line.purchase_order_id),
                    dispatch_id=shipment.dispatch_id,
                    shipment_id=shipment.id,
                    warehouse_receipt_id=receipt.id,
                    item_id=shipment_line.item_id,
                    damage_qty=damage,
                    remarks=row["damage_remarks"],
                    reported_by=actor_id,
                    reported_at=utcnow(),
                    created_at=utcnow(),
                )
                db.session.add(damage_report)
                db.session.flush()
                damage_reports.append(damage_report)
                add_audit_event(
                    module="damage_reports",
                    action="warehouse_damage_report_created",
                    summary=f"Damage Report {damage_report.damage_ref} recorded {damage:,} damaged units for Shipment {shipment.shipment_ref}.",
                    entity_type="warehouse_damage_report",
                    entity_id=damage_report.id,
                    reference=damage_report.damage_ref,
                    metadata={
                        "shipment_id": shipment.id,
                        "shipment_line_id": shipment_line.id,
                        "purchase_order_id": shipment_line.purchase_order_id,
                        "purchase_order_line_id": shipment_line.purchase_order_line_id,
                        "item_id": shipment_line.item_id,
                        "warehouse_receipt_id": receipt.id,
                        "damage_qty": damage,
                        "remarks": row["damage_remarks"],
                    },
                    actor_id=actor_id,
                )

            shortage_report = None
            if missing > 0:
                shortage_report = WarehouseShortageReport(
                    shortage_ref=next_serial_reference("SHR", pad=6),
                    source_type=SHORTAGE_SOURCE_PURCHASE,
                    purchase_order_id=int(shipment_line.purchase_order_id),
                    purchase_order_line_id=int(shipment_line.purchase_order_line_id) if shipment_line.purchase_order_line_id is not None else None,
                    dispatch_id=shipment.dispatch_id,
                    shipment_id=shipment.id,
                    shipment_line_id=shipment_line.id,
                    warehouse_receipt_id=receipt.id,
                    inbound_receipt_id=inbound.id,
                    inbound_receipt_line_id=inbound_line.id,
                    item_id=shipment_line.item_id,
                    expected_qty=int(row.get("expected_qty") or accounted),
                    good_qty=good,
                    damage_qty=damage,
                    missing_qty=missing,
                    recorded_by=actor_id,
                    recorded_at=utcnow(),
                    created_at=utcnow(),
                )
                db.session.add(shortage_report)
                db.session.flush()
                add_audit_event(
                    module="shortage_reports",
                    action="purchase_shortage_report_created",
                    summary=f"Shortage Report {shortage_report.shortage_ref} recorded {missing:,} missing units for Shipment {shipment.shipment_ref} line {shipment_line.id}.",
                    entity_type="warehouse_shortage_report",
                    entity_id=shortage_report.id,
                    reference=shortage_report.shortage_ref,
                    metadata={
                        "shipment_id": shipment.id,
                        "shipment_line_id": shipment_line.id,
                        "purchase_order_id": shipment_line.purchase_order_id,
                        "purchase_order_line_id": shipment_line.purchase_order_line_id,
                        "dispatch_id": shipment.dispatch_id,
                        "warehouse_receipt_id": receipt.id,
                        "inbound_receipt_id": inbound.id,
                        "inbound_receipt_line_id": inbound_line.id,
                        "item_id": shipment_line.item_id,
                        "expected_qty": int(row.get("expected_qty") or accounted),
                        "good_qty": good,
                        "damage_qty": damage,
                        "missing_qty": missing,
                    },
                    actor_id=actor_id,
                )

            line_audit_rows.append({
                "shipment_line_id": shipment_line.id,
                "purchase_order_id": shipment_line.purchase_order_id,
                "purchase_order_line_id": shipment_line.purchase_order_line_id,
                "item_id": shipment_line.item_id,
                "warehouse_receipt_id": receipt.id,
                "warehouse_receipt_ref": receipt.receipt_ref,
                "good_qty": good,
                "damage_qty": damage,
                "missing_qty": missing,
                "accounted_qty": accounted,
                "sfda_status": receipt_sfda_status,
                "damage_ref": damage_report.damage_ref if damage_report else None,
                "shortage_ref": shortage_report.shortage_ref if shortage_report else None,
            })

        add_audit_event(
            module="warehouse_receipt",
            action="warehouse_physical_receipt_confirmed",
            summary=(
                f"Shipment {shipment.shipment_ref} physical receipt confirmed in one transaction across "
                f"{len(created_receipts)} Shipment line(s). Batch and Location allocation remains separate."
            ),
            entity_type="inbound_receipt",
            entity_id=inbound.id,
            reference=inbound.receipt_ref,
            metadata={
                "shipment_id": shipment.id,
                "dispatch_id": shipment.dispatch_id,
                "purchase_order_ids": active_po_ids,
                "line_count": len(created_receipts),
                "sfda_status": receipt_sfda_status,
                "lines": line_audit_rows,
                "active_inventory_created": False,
                "batch_captured_at_physical_receipt": False,
            },
            actor_id=actor_id,
        )

        db.session.flush()
        after = receiving_progress(shipment.id)
        if after.remaining_qty != 0:
            raise WarehouseReceiptValidationError(
                "Full Shipment receipt validation failed after save preparation. Nothing was committed."
            )

        old_status = shipment.status
        shipment.status = SHIPMENT_RECEIVED_WAREHOUSE
        shipment.updated_at = utcnow()
        status_activity = ShipmentActivity(
            activity_ref=next_serial_reference("STA", pad=6),
            shipment_id=shipment.id,
            purchase_order_id=shipment.purchase_order_id,
            activity_type="STATUS_CHANGED",
            old_status=old_status,
            new_status=SHIPMENT_RECEIVED_WAREHOUSE,
            reason=None,
            performed_by=actor_id,
            created_at=utcnow(),
            activity_metadata={
                "dispatch_id": shipment.dispatch_id,
                "shipment_ref": shipment.shipment_ref,
                "inbound_receipt_id": inbound.id,
                "inbound_receipt_ref": inbound.receipt_ref,
                "warehouse_receipt_refs": [row.receipt_ref for row in created_receipts],
                "accounted_qty": after.accounted_qty,
                "good_received_qty": after.accepted_qty,
                "damage_qty": after.damage_qty,
                "missing_qty": after.missing_qty,
                "automatic_from_warehouse_receipt": True,
                "allocation_affects_shipment_timeline": False,
                "full_shipment_only": True,
            },
        )
        db.session.add(status_activity)
        db.session.flush()
        for po in locked_pos:
            refresh_po_status(po)
        add_audit_event(
            module="shipments",
            action="shipment_status_updated",
            summary=f"Shipment {shipment.shipment_ref} moved from Arrived in Warehouse to Received in Warehouse after all Shipment lines were physically accounted.",
            entity_type="shipment",
            entity_id=shipment.id,
            reference=shipment.shipment_ref,
            metadata={
                "purchase_order_id": shipment.purchase_order_id,
                "purchase_order_ids": po_ids,
                "dispatch_id": shipment.dispatch_id,
                "old_status": old_status,
                "new_status": SHIPMENT_RECEIVED_WAREHOUSE,
                "shipment_qty": int(shipment.shipped_qty),
                "accounted_qty": after.accounted_qty,
                "good_received_qty": after.accepted_qty,
                "damage_qty": after.damage_qty,
                "missing_qty": after.missing_qty,
                "activity_ref": status_activity.activity_ref,
                "physical_receipt_complete": True,
                "full_shipment_only": True,
            },
            actor_id=actor_id,
        )

        _refresh_inbound_status(inbound)
        dispatch_ref = shipment.dispatch.dispatch_ref if shipment.dispatch else shipment.shipment_ref
        po_refs = ", ".join(po.po_ref for po in locked_pos)
        requester_targets = {}
        for po in locked_pos:
            if po.requester_id is not None:
                requester_targets.setdefault(int(po.requester_id), (int(po.id), po.po_ref))
        requester_ids = tuple(sorted(requester_targets))
        received_message = (
            f"Warehouse receipt has been confirmed for {po_refs or shipment.shipment_ref} / {dispatch_ref}. "
            f"Received: {after.accounted_qty:,} pcs. Damaged: {after.damage_qty:,} pcs. Usable: {after.accepted_qty:,} pcs."
        )
        for requester_id, (requester_po_id, requester_po_ref) in requester_targets.items():
            emit_event(
                event_code="SHIPMENT_RECEIVED", user_ids=(requester_id,), permission_key="procurement_my_orders",
                message=received_message, source_type="PURCHASE_ORDER", source_id=requester_po_id,
                target_action="PROCUREMENT_MY_ORDER", event_key=f"shipment-received:{status_activity.id}",
                reference=requester_po_ref,
            )
        emit_permission_event(
            event_code="SHIPMENT_RECEIVED", permission_key="procurement_upcoming_shipments", capability="view",
            exclude_user_ids=requester_ids, message=received_message, source_type="SHIPMENT", source_id=shipment.id,
            target_action="SHIPMENT_STATUS", event_key=f"shipment-received:{status_activity.id}", reference=dispatch_ref,
        )
        emit_permission_event(
            event_code="SHIPMENT_RECEIVED", permission_key="warehouse_receipt", capability="view",
            message=received_message, source_type="SHIPMENT", source_id=shipment.id, target_action="WAREHOUSE_RECEIPT",
            event_key=f"shipment-received:{status_activity.id}", reference=dispatch_ref,
        )
        for pending_line in created_inbound_lines:
            if int(pending_line.good_qty or 0) <= 0:
                continue
            pending_message = (
                f"{int(pending_line.good_qty):,} pcs from {po_refs or shipment.shipment_ref} / {dispatch_ref} "
                "are pending warehouse allocation."
            )
            emit_permission_event(
                event_code="STOCK_PENDING_ALLOCATION", permission_key="pending_allocation", capability="edit",
                message=pending_message, source_type="INVENTORY", source_id=pending_line.id,
                target_action="PENDING_ALLOCATION", event_key=f"warehouse-pending-allocation:{pending_line.id}",
                reference=inbound.receipt_ref,
            )
        db.session.commit()
        return created_receipts, damage_reports, after, inbound
    except IntegrityError:
        db.session.rollback()
        raise WarehouseReceiptValidationError(
            "Warehouse Receipt failed database validation. No receipt, damage, shortage or Inventory changes were saved."
        ) from None
    except WarehouseReceiptValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        raise



def define_shipment_batches_for_warehouse(*, shipment_id: int, shipment_line_id: int, actor_id: int, batches: Iterable[dict]) -> list[ShipmentLineBatch]:
    """Create canonical Shipment Batch rows from Warehouse when none were captured earlier."""
    raw = list(batches or [])
    if not raw:
        raise WarehouseReceiptValidationError("Add at least one Batch.")
    try:
        shipment = db.session.execute(select(Shipment).where(Shipment.id == int(shipment_id)).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if shipment is None or shipment.status != SHIPMENT_ARRIVED_WAREHOUSE:
            raise WarehouseReceiptValidationError("Warehouse Batch entry is available only after Shipment arrival and before receipt confirmation.")
        _require_life_receiving(shipment)
        line = db.session.execute(select(ShipmentLine).where(ShipmentLine.id == int(shipment_line_id), ShipmentLine.shipment_id == shipment.id).with_for_update()).scalar_one_or_none()
        if line is None:
            raise WarehouseReceiptValidationError("Shipment Product line was not found.")
        existing = list(db.session.execute(select(ShipmentLineBatch).where(ShipmentLineBatch.shipment_line_id == line.id).order_by(ShipmentLineBatch.id).with_for_update()).scalars())
        if existing:
            raise WarehouseReceiptValidationError("Batch Details already exist. Use Edit Batch for controlled corrections.")
        prior_receipt = db.session.execute(select(WarehouseReceipt.id).where(WarehouseReceipt.shipment_line_id == line.id).limit(1)).scalar_one_or_none()
        if prior_receipt is not None:
            raise WarehouseReceiptValidationError("Batch Details cannot be added after physical receiving has started.")
        normalized=[]
        for index,row in enumerate(raw,start=1):
            if not isinstance(row,dict):
                raise WarehouseReceiptValidationError(f"Batch {index} is invalid.")
            batch=str(row.get("batch_number") or row.get("batch") or "").strip()
            if not batch:
                raise WarehouseReceiptValidationError(f"Batch {index}: Batch Number is required.")
            qty=_whole(row.get("qty"), f"Batch {index} Quantity")
            mfg=_parse_business_date(row.get("mfg_date"), f"Batch {index} MFG Date")
            exp=_parse_business_date(row.get("exp_date"), f"Batch {index} EXP Date")
            today=business_today()
            if mfg >= today:
                raise WarehouseReceiptValidationError(f"Batch {index}: MFG Date must be before today.")
            if exp <= today:
                raise WarehouseReceiptValidationError(f"Batch {index}: EXP Date must be in the future.")
            if exp <= mfg:
                raise WarehouseReceiptValidationError(f"Batch {index}: EXP Date must be after MFG Date.")
            normalized.append({"batch_number":batch,"qty":qty,"mfg_date":mfg,"exp_date":exp})
        total=sum(row["qty"] for row in normalized)
        if total != int(line.shipped_qty or 0):
            raise WarehouseReceiptValidationError(f"Batch quantities total {total:,} pcs. They must equal Shipment Quantity {int(line.shipped_qty or 0):,} pcs.")
        created=[]
        for row in normalized:
            obj=ShipmentLineBatch(shipment_line_id=line.id, created_at=utcnow(), updated_at=utcnow(), **row)
            db.session.add(obj); created.append(obj)
        db.session.flush()
        add_audit_event(module="warehouse_receipt", action="warehouse_shipment_batches_added", summary=f"Warehouse added {len(created)} Batch row(s) to Shipment {shipment.shipment_ref} before receipt.", entity_type="shipment_line", entity_id=line.id, reference=shipment.shipment_ref, metadata={"shipment_id":shipment.id,"shipment_line_id":line.id,"batches":[{"id":b.id,"batch_number":b.batch_number,"qty":int(b.qty),"mfg_date":b.mfg_date.isoformat(),"exp_date":b.exp_date.isoformat()} for b in created]}, actor_id=actor_id)
        db.session.commit()
        return created
    except IntegrityError:
        db.session.rollback(); raise WarehouseReceiptValidationError("Warehouse Batch save failed database validation. No changes were saved.") from None
    except WarehouseReceiptValidationError:
        db.session.rollback(); raise
    except Exception:
        db.session.rollback(); raise


def _batch_version(shipment, lines, batches, receipts):
    from apex_runtime import receipt_splits
    from ..shipments.models import ReceiptBatchRevision
    history = receipt_splits.history(db.session, ReceiptBatchRevision, batches)
    return history, receipt_splits.version(shipment, lines, batches, history, receipts=receipts)


def correct_shipment_batch_for_warehouse(*, shipment_id, batch_id, actor_id, rows, reason, expected_version):
    from apex_runtime import receipt_splits
    from ...core.models import User
    from ...core.security import module_permissions
    from ...core.workspaces import invalidate_access_state
    from ..shipments.models import ReceiptBatchRevision
    try:
        shipment = db.session.scalar(select(Shipment).where(Shipment.id == shipment_id)
            .with_for_update().execution_options(populate_existing=True))
        if not shipment or not shipment.is_active or shipment.status != SHIPMENT_ARRIVED_WAREHOUSE:
            raise WarehouseReceiptValidationError("Warehouse batch correction is available only before receipt confirmation.")
        _require_life_receiving(shipment)
        lines = list(db.session.scalars(select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
            .order_by(ShipmentLine.id).with_for_update().execution_options(populate_existing=True)))
        batches = list(db.session.scalars(select(ShipmentLineBatch)
            .where(ShipmentLineBatch.shipment_line_id.in_([line.id for line in lines]))
            .order_by(ShipmentLineBatch.shipment_line_id, ShipmentLineBatch.id)
            .with_for_update().execution_options(populate_existing=True)))
        receipts = list(db.session.scalars(select(WarehouseReceipt).where(WarehouseReceipt.shipment_id == shipment.id)
            .order_by(WarehouseReceipt.id).with_for_update().execution_options(populate_existing=True)))
        invalidate_access_state(actor_id)
        actor = db.session.get(User, actor_id, populate_existing=True)
        if not actor or not actor.is_active or actor.access_status != 'ACTIVE' or not module_permissions(actor, 'warehouse_receipt').edit:
            raise PermissionError("Warehouse Receipt edit permission is required.")
        revisions, actual = _batch_version(shipment, lines, batches, receipts)
        receipt_splits.check(expected_version, actual)
        batch = next((b for b in batches if b.id == batch_id), None)
        if not batch:
            raise WarehouseReceiptValidationError("Shipment Batch was not found.")
        line = next(line for line in lines if line.id == batch.shipment_line_id)
        if any(r.shipment_line_batch_id in (None, batch.id) for r in receipts):
            raise WarehouseReceiptValidationError("Batch Details are locked after receipt confirmation.")
        if sum(b.qty for b in batches if b.shipment_line_id == line.id) != line.shipped_qty:
            raise WarehouseReceiptValidationError("Review the existing shipment line and batch quantities before correcting this batch.")
        values = receipt_splits.validate(rows, batch)
        metadata = receipt_splits.save_rows(db.session, ReceiptBatchRevision, batch, values, revisions,
            actor_id=actor_id, at=utcnow(), reason=reason)
        metadata.update(shipment_id=str(shipment.id), shipment_line_id=str(line.id), before_version=actual,
                        ready_dispatch_allocation_id=batch.ready_dispatch_allocation_id)
        add_audit_event(module="warehouse_receipt", action="warehouse_shipment_batch_corrected",
            summary=f"Warehouse corrected Batch {metadata['before']['batch_number']} for Shipment {shipment.shipment_ref}.",
            entity_type="shipment_line_batch", entity_id=batch.id, reference=shipment.shipment_ref,
            metadata=metadata, actor_id=actor_id)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise WarehouseReceiptValidationError("Warehouse batch validation failed. No changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise


def receive_shipment_batch_lines(*, shipment_id: int, actor_id: int, lines: Iterable[dict], sfda_status=None, warehouse_id=None, batch_version=None):
    """Receive one Shipment atomically with one physical outcome row per canonical Shipment Batch."""
    submitted=list(lines or [])
    if not submitted:
        raise WarehouseReceiptValidationError("At least one Batch receipt line is required.")
    normalized=[]; seen=set()
    for index,row in enumerate(submitted,start=1):
        if not isinstance(row,dict): raise WarehouseReceiptValidationError(f"Batch receipt line {index} is invalid.")
        try: batch_id=int(row.get("shipment_line_batch_id"))
        except (TypeError,ValueError): raise WarehouseReceiptValidationError(f"Batch receipt line {index} is invalid.") from None
        if batch_id in seen: raise WarehouseReceiptValidationError("The same Shipment Batch cannot be submitted twice.")
        seen.add(batch_id)
        good=_whole(row.get("good_qty"),f"Batch line {index} Good Quantity",allow_zero=True)
        damage=_whole(row.get("damage_qty"),f"Batch line {index} Damage Quantity",allow_zero=True)
        missing=_whole(row.get("missing_qty"),f"Batch line {index} Missing Quantity",allow_zero=True)
        reason=str(row.get("damage_remarks") or "").strip() or None
        if damage>0 and not reason: raise WarehouseReceiptValidationError(f"Batch line {index} Damage Reason is required when Damage Quantity is greater than zero.")
        placements=row.get("allocations") or []
        if not isinstance(placements,list):
            raise WarehouseReceiptValidationError(f"Batch line {index} allocations must be a list.")
        selected=set(); total=0; clean=[]
        for destination in placements:
            if not isinstance(destination,dict):
                raise WarehouseReceiptValidationError(f"Batch line {index} has invalid allocation data.")
            try: location_id=int(destination.get("location_id"))
            except (ValueError,TypeError): raise WarehouseReceiptValidationError("A physical destination Location is required.") from None
            if location_id<=0 or location_id in selected:
                raise WarehouseReceiptValidationError("Each physical destination must be unique and valid within a Batch.")
            selected.add(location_id)
            qty=_whole(destination.get("quantity"),"Physical Allocation Quantity")
            total+=qty
            clean.append({"location_id":location_id,"quantity":qty})
        if total>good: raise WarehouseReceiptValidationError(f"Batch line {index}: Allocated Quantity exceeds Good Quantity. Please update the allocation.")
        normalized.append({"shipment_line_batch_id":batch_id,"good_qty":good,"damage_qty":damage,"missing_qty":missing,"damage_remarks":reason,"allocations":clean})
    try:
        shipment=db.session.execute(select(Shipment).where(Shipment.id==int(shipment_id)).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if shipment is None: raise WarehouseReceiptValidationError("Shipment was not found.")
        _require_life_receiving(shipment)
        if shipment.status != SHIPMENT_ARRIVED_WAREHOUSE: raise WarehouseReceiptValidationError("Physical Warehouse Receipt becomes available only after Warehouse confirms the Shipment Arrived in Warehouse.")
        try: receipt_sfda_status = shipment.sfda_status if shipment.sfda_status in {SFDA_CLEARED,SFDA_PENDING} else normalize_sfda_status(sfda_status)
        except ValueError: raise WarehouseReceiptValidationError("SFDA Status is required before final Warehouse Receipt. Select SFDA Cleared or SFDA Pending.") from None
        shipment_lines=list(db.session.execute(select(ShipmentLine).where(ShipmentLine.shipment_id==shipment.id).order_by(ShipmentLine.id).with_for_update()).scalars())
        if not shipment_lines: raise WarehouseReceiptValidationError("Shipment Product lines could not be resolved.")
        line_map={int(line.id):line for line in shipment_lines}
        batch_rows=list(db.session.execute(select(ShipmentLineBatch).where(ShipmentLineBatch.shipment_line_id.in_(list(line_map))).order_by(ShipmentLineBatch.shipment_line_id,ShipmentLineBatch.id).with_for_update()).scalars())
        batches_by_line={}
        for b in batch_rows: batches_by_line.setdefault(int(b.shipment_line_id),[]).append(b)
        for line in shipment_lines:
            rows=batches_by_line.get(int(line.id),[])
            if not rows: raise WarehouseReceiptValidationError(f"Add Batch Details for {line.item.item_name if line.item else 'Shipment Product'} before confirming Warehouse Receipt.")
            total=sum(int(b.qty or 0) for b in rows)
            if total != int(line.shipped_qty or 0): raise WarehouseReceiptValidationError(f"Batch quantities total {total:,} pcs but Shipment Quantity is {int(line.shipped_qty or 0):,} pcs for one Product. Correct Batch Details first.")
        batch_map={int(b.id):b for b in batch_rows}
        existing=list(db.session.execute(select(WarehouseReceipt).where(WarehouseReceipt.shipment_id==shipment.id).order_by(WarehouseReceipt.id).with_for_update()).scalars())
        revisions, actual = _batch_version(shipment, shipment_lines, batch_rows, existing)
        if revisions or batch_version is not None:
            from apex_runtime.receipt_splits import check, StaleBatch
            try:
                check(batch_version, actual)
            except StaleBatch as exc:
                raise WarehouseReceiptValidationError(str(exc)) from None
        legacy=[r for r in existing if r.shipment_line_batch_id is None]
        if legacy and receiving_progress(shipment.id).remaining_qty>0: raise WarehouseReceiptValidationError("A legacy partial Warehouse Receipt exists for this Shipment and cannot be mixed with Batch-line receiving.")
        received_ids={int(r.shipment_line_batch_id) for r in existing if r.shipment_line_batch_id is not None}
        pending=[b for b in batch_rows if int(b.id) not in received_ids]
        pending_ids={int(b.id) for b in pending}; submitted_ids={int(r["shipment_line_batch_id"]) for r in normalized}
        if pending_ids != submitted_ids:
            if pending_ids-submitted_ids: raise WarehouseReceiptValidationError("Warehouse Receipt must fully account for every remaining Shipment Batch in one confirmation.")
            raise WarehouseReceiptValidationError("One or more submitted Shipment Batches are already received or do not belong to this Shipment.")
        norm_by={int(r["shipment_line_batch_id"]):r for r in normalized}
        for b in pending:
            row=norm_by[int(b.id)]; accounted=int(row["good_qty"])+int(row["damage_qty"])+int(row["missing_qty"]); expected=int(b.qty or 0); row["expected_qty"]=expected
            if accounted != expected: raise WarehouseReceiptValidationError(f"Batch {b.batch_number}: Good + Damage + Missing must equal Expected Quantity {expected:,}.")
        po_ids=sorted({int(line.purchase_order_id) for line in shipment_lines}); locked_pos=list(db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids)).order_by(PurchaseOrder.id).with_for_update()).scalars())
        if len(locked_pos)!=len(po_ids): raise WarehouseReceiptValidationError("Shipment Purchase Order linkage is invalid.")
        requested_by_line={}
        for batch in pending:
            row=norm_by[int(batch.id)];po_line_id=int(line_map[int(batch.shipment_line_id)].purchase_order_line_id)
            requested_by_line[po_line_id]=requested_by_line.get(po_line_id,0)+int(row["good_qty"])+int(row["damage_qty"])
        _validate_local_line_balances(locked_pos,requested_by_line)
        try:
            warehouse_pk=int(warehouse_id)
        except (TypeError,ValueError):
            raise WarehouseReceiptValidationError("Receiving Warehouse is required.") from None
        warehouse=db.session.execute(select(Warehouse).where(Warehouse.id==warehouse_pk,destination_warehouse_clause()).with_for_update()).scalar_one_or_none()
        if warehouse is None: raise WarehouseReceiptValidationError("Select an active receiving Warehouse.")
        if shipment.arrival_warehouse_id is None:
            shipment.arrival_warehouse_id = warehouse.id
        unallocated_location=ensure_unallocated_location(warehouse_id=warehouse.id,actor_id=actor_id,lock=True)
        inbound=InboundReceipt(receipt_ref=next_serial_reference("INB",pad=6),source_type=INBOUND_SOURCE_PURCHASE,purchase_order_id=po_ids[0] if len(po_ids)==1 else None,shipment_id=shipment.id,dispatch_id=shipment.dispatch_id,status=INBOUND_AWAITING_ALLOCATION if any(int(r["good_qty"])>0 for r in normalized) else INBOUND_ALLOCATED,created_by=actor_id,created_at=utcnow(),updated_at=utcnow())
        db.session.add(inbound); db.session.flush()
        created_receipts=[]; created_inbound_lines=[]; damage_reports=[]; audit_rows=[]; placement_rows=[]
        for b in pending:
            row=norm_by[int(b.id)]; line=line_map[int(b.shipment_line_id)]; good=int(row["good_qty"]); damage=int(row["damage_qty"]); missing=int(row["missing_qty"]); expected=int(b.qty)
            receipt=WarehouseReceipt(receipt_ref=next_serial_reference("RCV",pad=6),purchase_order_id=int(line.purchase_order_id),shipment_id=shipment.id,shipment_line_id=line.id,shipment_line_batch_id=b.id,dispatch_id=shipment.dispatch_id,inventory_receipt_id=None,received_qty=expected,accepted_qty=good,missing_qty=missing,batch=b.batch_number,mfg_date=b.mfg_date,exp_date=b.exp_date,sfda_status=receipt_sfda_status,created_by=actor_id,created_at=utcnow())
            db.session.add(receipt); db.session.flush(); created_receipts.append(receipt)
            inbound_line=InboundReceiptLine(inbound_receipt_id=inbound.id,item_id=line.item_id,shipment_line_id=line.id,warehouse_receipt_id=receipt.id,received_qty=expected,good_qty=good,damage_qty=damage,missing_qty=missing,damage_remarks=row["damage_remarks"],created_at=utcnow(),updated_at=utcnow())
            db.session.add(inbound_line); db.session.flush(); created_inbound_lines.append(inbound_line)
            if good>0:
                inbound_batch=InboundReceiptBatch(inbound_receipt_line_id=inbound_line.id,batch=b.batch_number,quantity=good,mfg_date=b.mfg_date,exp_date=b.exp_date,warehouse_receipt_id=receipt.id,inventory_receipt_id=None,created_at=utcnow(),updated_at=utcnow())
                db.session.add(inbound_batch); db.session.flush()
                try:
                    inventory_receipt, normalized_allocations = create_receipt_in_transaction(
                        actor_id=actor_id,item_id=line.item_id,
                        allocations=[{"location_id":unallocated_location.id,"quantity":good}],
                        batch=b.batch_number,received_qty=good,mfg_date=b.mfg_date,exp_date=b.exp_date,
                        purchase_order_id=int(line.purchase_order_id),shipment_id=shipment.id,dispatch_id=shipment.dispatch_id,
                        inventory_ref=next_serial_reference("INV",pad=6),require_active_item=True,sfda_status=receipt_sfda_status,
                    )
                except InventoryValidationError as exc:
                    raise WarehouseReceiptValidationError(str(exc)) from None
                inventory_receipt.warehouse_receipt_id=receipt.id
                receipt.inventory_receipt_id=inventory_receipt.id
                inbound_batch.inventory_receipt_id=inventory_receipt.id
                db.session.flush()
                if row["allocations"]:
                    placement_rows.append((inbound_line, inbound_batch, row["allocations"]))
                record_stock_activity(
                    receipt=inventory_receipt,activity_type="WAREHOUSE_RECEIPT",
                    reason=f"Warehouse Receipt {receipt.receipt_ref} → {warehouse.warehouse_code} - Unallocated",actor_id=actor_id,
                    old_quantity=0,new_quantity=good,quantity_in=good,to_location_id=unallocated_location.id,
                    metadata={"warehouse_receipt_id":receipt.id,"warehouse_receipt_ref":receipt.receipt_ref,"inbound_receipt_id":inbound.id,"inbound_receipt_ref":inbound.receipt_ref,"inbound_batch_id":inbound_batch.id,"warehouse_id":warehouse.id,"location_kind":"UNALLOCATED","batch":b.batch_number,"quantity":good},
                )
            damage_report=None
            if damage>0:
                damage_report=WarehouseDamageReport(damage_ref=next_serial_reference("DMG",pad=6),purchase_order_id=int(line.purchase_order_id),dispatch_id=shipment.dispatch_id,shipment_id=shipment.id,warehouse_receipt_id=receipt.id,item_id=line.item_id,damage_qty=damage,remarks=row["damage_remarks"],reported_by=actor_id,reported_at=utcnow(),created_at=utcnow()); db.session.add(damage_report); db.session.flush(); damage_reports.append(damage_report)
                add_audit_event(module="damage_reports",action="warehouse_damage_report_created",summary=f"Damage Report {damage_report.damage_ref} recorded {damage:,} damaged units for Shipment {shipment.shipment_ref} Batch {b.batch_number}.",entity_type="warehouse_damage_report",entity_id=damage_report.id,reference=damage_report.damage_ref,metadata={"shipment_id":shipment.id,"shipment_line_id":line.id,"shipment_line_batch_id":b.id,"warehouse_receipt_id":receipt.id,"damage_qty":damage,"remarks":row["damage_remarks"]},actor_id=actor_id)
            shortage_report=None
            if missing>0:
                shortage_report=WarehouseShortageReport(shortage_ref=next_serial_reference("SHR",pad=6),source_type=SHORTAGE_SOURCE_PURCHASE,purchase_order_id=int(line.purchase_order_id),purchase_order_line_id=int(line.purchase_order_line_id),dispatch_id=shipment.dispatch_id,shipment_id=shipment.id,shipment_line_id=line.id,warehouse_receipt_id=receipt.id,inbound_receipt_id=inbound.id,inbound_receipt_line_id=inbound_line.id,item_id=line.item_id,expected_qty=expected,good_qty=good,damage_qty=damage,missing_qty=missing,recorded_by=actor_id,recorded_at=utcnow(),created_at=utcnow()); db.session.add(shortage_report); db.session.flush()
                add_audit_event(module="shortage_reports",action="purchase_shortage_report_created",summary=f"Shortage Report {shortage_report.shortage_ref} recorded {missing:,} missing units for Shipment {shipment.shipment_ref} Batch {b.batch_number}.",entity_type="warehouse_shortage_report",entity_id=shortage_report.id,reference=shortage_report.shortage_ref,metadata={"shipment_id":shipment.id,"shipment_line_id":line.id,"shipment_line_batch_id":b.id,"warehouse_receipt_id":receipt.id,"expected_qty":expected,"good_qty":good,"damage_qty":damage,"missing_qty":missing},actor_id=actor_id)
            audit_rows.append({"shipment_line_id":line.id,"shipment_line_batch_id":b.id,"batch":b.batch_number,"expected_qty":expected,"good_qty":good,"damage_qty":damage,"missing_qty":missing,"warehouse_receipt_id":receipt.id,"damage_ref":damage_report.damage_ref if damage_report else None,"shortage_ref":shortage_report.shortage_ref if shortage_report else None})
        # Apply saved per-batch physical allocations BEFORE the one receipt commit.
        # Flush receipt/lot/source positions first: the placement service validates
        # these canonical BIGINT-linked rows, even on the very first receipt.
        db.session.flush()
        for pending_line, pending_batch, destinations in placement_rows:
            try:
                _place_purchase_batches_from_unallocated(
                    inbound=inbound,line=pending_line,actor_id=actor_id,
                    raw_rows=[{"batch_id":pending_batch.id,"allocations":destinations}],commit=False,
                )
            except InventoryValidationError as exc:
                raise WarehouseReceiptValidationError(str(exc)) from None
        db.session.flush()
        # Database postconditions: never report Confirm Receipt as successful if a
        # saved allocation did not actually move stock and record its movements.
        # A mismatch raises before commit and rolls back Receipt + Inventory.
        if placement_rows:
            receipt_ids = tuple(int(batch.inventory_receipt_id) for _, batch, _ in placement_rows)
            positions = db.session.execute(
                select(InventoryReceiptLocation.receipt_id, InventoryReceiptLocation.location_id,
                       InventoryReceiptLocation.quantity)
                .where(InventoryReceiptLocation.receipt_id.in_(receipt_ids))
            ).all()
            positions_by_receipt = {}
            for receipt_id, location_id, quantity in positions:
                positions_by_receipt.setdefault(int(receipt_id), {})[int(location_id)] = int(quantity)
            movements = db.session.execute(
                select(StockActivity.inventory_receipt_id, StockActivity.from_location_id,
                       StockActivity.to_location_id, StockActivity.quantity_out)
                .where(StockActivity.inventory_receipt_id.in_(receipt_ids),
                       StockActivity.activity_type == "ALLOCATION_PLACEMENT")
            ).all()
            movements_by_receipt = {}
            for receipt_id, from_id, to_id, qty in movements:
                movements_by_receipt.setdefault(int(receipt_id), []).append(
                    (int(from_id or 0), int(to_id or 0), int(qty or 0))
                )
            for pending_line, pending_batch, destinations in placement_rows:
                rid = int(pending_batch.inventory_receipt_id)
                good = int(pending_batch.quantity)
                expected_allocations = {int(r["location_id"]): int(r["quantity"]) for r in destinations}
                moved = sum(expected_allocations.values())
                expected_positions = {int(unallocated_location.id): good - moved, **expected_allocations}
                expected_movements = sorted(
                    (int(unallocated_location.id), dest_id, qty)
                    for dest_id, qty in expected_allocations.items()
                )
                if (positions_by_receipt.get(rid, {}) != expected_positions
                        or sorted(movements_by_receipt.get(rid, [])) != expected_movements):
                    raise WarehouseReceiptValidationError(
                        f"Batch {pending_batch.batch}: saved physical allocation did not reconcile "
                        "with Inventory and Movement History. The entire receipt was rolled back."
                    )
        _refresh_inbound_allocation_status(inbound)
        after=receiving_progress(shipment.id)
        if after.remaining_qty != 0: raise WarehouseReceiptValidationError("Full Shipment Batch receipt validation failed after save preparation. Nothing was committed.")
        old_status=shipment.status; shipment.status=SHIPMENT_RECEIVED_WAREHOUSE; shipment.updated_at=utcnow()
        status_activity=ShipmentActivity(activity_ref=next_serial_reference("STA",pad=6),shipment_id=shipment.id,purchase_order_id=shipment.purchase_order_id,activity_type="STATUS_CHANGED",old_status=old_status,new_status=SHIPMENT_RECEIVED_WAREHOUSE,reason=None,performed_by=actor_id,created_at=utcnow(),activity_metadata={"dispatch_id":shipment.dispatch_id,"shipment_ref":shipment.shipment_ref,"inbound_receipt_id":inbound.id,"inbound_receipt_ref":inbound.receipt_ref,"warehouse_receipt_refs":[r.receipt_ref for r in created_receipts],"batch_line_receipt":True,"accounted_qty":after.accounted_qty,"good_received_qty":after.accepted_qty,"damage_qty":after.damage_qty,"missing_qty":after.missing_qty})
        db.session.add(status_activity)
        for po in locked_pos: refresh_po_status(po)
        add_audit_event(module="warehouse_receipt",action="warehouse_batch_receipt_confirmed",summary=f"Shipment {shipment.shipment_ref} received across {len(created_receipts)} Batch line(s).",entity_type="inbound_receipt",entity_id=inbound.id,reference=inbound.receipt_ref,metadata={"shipment_id":shipment.id,"batch_line_count":len(created_receipts),"lines":audit_rows,"good_enters_inventory_immediately":True,"receiving_warehouse_id":warehouse.id,"unallocated_location_id":unallocated_location.id},actor_id=actor_id)
        dispatch_ref=shipment.dispatch.dispatch_ref if shipment.dispatch else shipment.shipment_ref
        po_refs=", ".join(po.po_ref for po in locked_pos)
        requester_targets={int(po.requester_id):(int(po.id),po.po_ref) for po in locked_pos if po.requester_id is not None}
        requester_ids=tuple(sorted(requester_targets))
        received_message=f"Warehouse receipt has been confirmed for {po_refs or shipment.shipment_ref} / {dispatch_ref}. Received: {after.accounted_qty:,} pcs. Damaged: {after.damage_qty:,} pcs. Missing: {after.missing_qty:,} pcs. Usable: {after.accepted_qty:,} pcs."
        for requester_id,(requester_po_id,requester_po_ref) in requester_targets.items():
            emit_event(event_code="SHIPMENT_RECEIVED",user_ids=(requester_id,),permission_key="procurement_my_orders",message=received_message,source_type="PURCHASE_ORDER",source_id=requester_po_id,target_action="PROCUREMENT_MY_ORDER",event_key=f"shipment-received:{status_activity.id}",reference=requester_po_ref)
        emit_permission_event(event_code="SHIPMENT_RECEIVED",permission_key="procurement_upcoming_shipments",capability="view",exclude_user_ids=requester_ids,message=received_message,source_type="SHIPMENT",source_id=shipment.id,target_action="SHIPMENT_STATUS",event_key=f"shipment-received:{status_activity.id}",reference=dispatch_ref)
        emit_permission_event(event_code="SHIPMENT_RECEIVED",permission_key="warehouse_receipt",capability="view",message=received_message,source_type="SHIPMENT",source_id=shipment.id,target_action="WAREHOUSE_RECEIPT",event_key=f"shipment-received:{status_activity.id}",reference=dispatch_ref)
        pending_balance=current_unallocated_by_inventory(created_receipts)
        for pending_line in created_inbound_lines:
            remaining=int(pending_balance.get(int(pending_line.warehouse_receipt.inventory_receipt_id),0)) if pending_line.warehouse_receipt and pending_line.warehouse_receipt.inventory_receipt_id else 0
            if remaining<=0: continue
            emit_permission_event(event_code="STOCK_PENDING_ALLOCATION",permission_key="pending_allocation",capability="edit",message=f"{remaining:,} pcs from {po_refs or shipment.shipment_ref} / {dispatch_ref} are available at {warehouse.warehouse_code} - Unallocated and pending physical placement.",source_type="INVENTORY",source_id=pending_line.id,target_action="PENDING_ALLOCATION",event_key=f"warehouse-pending-allocation:{pending_line.id}",reference=inbound.receipt_ref)
        _refresh_inbound_allocation_status(inbound)
        db.session.commit(); return created_receipts,damage_reports,after,inbound
    except IntegrityError as exc:
        import logging
        logging.getLogger(__name__).exception(
            "Warehouse Receipt database validation failed: SQLSTATE=%s constraint=%s table=%s column=%s statement=%s",
            getattr(exc.orig, "sqlstate", None),
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None),
            getattr(getattr(exc.orig, "diag", None), "table_name", None),
            getattr(getattr(exc.orig, "diag", None), "column_name", None),
            exc.statement,
        )
        db.session.rollback()
        raise WarehouseReceiptValidationError("Warehouse Batch receipt failed database validation. No receipt lines were saved. Please report the error reference to support.") from None
    except WarehouseReceiptValidationError:
        db.session.rollback(); raise
    except Exception:
        db.session.rollback(); raise

def receive_shipment_batches(
    *,
    shipment_id: int,
    actor_id: int,
    shipment_line_id=None,
    good_qty=None,
    damage_found=False,
    damage_qty=None,
    damage_remarks=None,
    batches: Iterable[dict] | None = None,
    sfda_status=None,
) -> tuple[list[WarehouseReceipt], WarehouseDamageReport | None, ReceivingProgress, InboundReceipt]:
    """Physically receive one Shipment Product with one or many normalized Batches.

    Stage 1 never creates active Inventory and never requires a Location.  Batch
    rows are relational entities, not JSON storage.  Damage is accounted against
    the Shipment line but is never represented as allocatable batch quantity.
    """
    good = _whole(good_qty, "Good Received Quantity", allow_zero=True)
    damage, damage_reason = _damage_values(
        damage_found=damage_found,
        damage_qty=damage_qty,
        damage_remarks=damage_remarks,
    )
    accounted_now = good + damage
    if accounted_now <= 0:
        raise WarehouseReceiptValidationError("Enter a Good Received Quantity or a Damage Quantity greater than zero.")

    raw_batches = list(batches or [])
    normalized_batches: list[dict] = []
    if good > 0:
        if not raw_batches:
            raise WarehouseReceiptValidationError("At least one Batch is required for Good Received Quantity.")
        for index, row in enumerate(raw_batches, start=1):
            if not isinstance(row, dict):
                raise WarehouseReceiptValidationError(f"Batch row {index} is invalid.")
            qty = _whole(row.get("quantity"), f"Batch {index} Quantity")
            try:
                lot = normalize_receipt_values(
                    batch=row.get("batch"),
                    received_qty=qty,
                    mfg_date=row.get("mfg_date"),
                    exp_date=row.get("exp_date"),
                )
            except InventoryValidationError as exc:
                raise WarehouseReceiptValidationError(f"Batch {index}: {exc}") from None
            normalized_batches.append({**lot, "quantity": qty})
        batch_total = sum(int(row["quantity"]) for row in normalized_batches)
        if batch_total != good:
            raise WarehouseReceiptValidationError(
                f"Total Batch Quantity must equal Good Received Quantity. Batch total is {batch_total:,}; Good Quantity is {good:,}."
            )
    elif raw_batches:
        raise WarehouseReceiptValidationError("Batch rows are only required for Good Received Quantity.")

    try:
        shipment = db.session.execute(
            select(Shipment).where(Shipment.id == int(shipment_id)).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if shipment is None:
            raise WarehouseReceiptValidationError("Shipment was not found.")
        _require_life_receiving(shipment)
        if shipment.status != SHIPMENT_ARRIVED_WAREHOUSE:
            raise WarehouseReceiptValidationError(
                "Physical Warehouse Receipt becomes available only after Warehouse confirms the Shipment Arrived in Warehouse."
            )

        shipment_lines = list(db.session.execute(
            select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id).order_by(ShipmentLine.id).with_for_update()
        ).scalars())
        if not shipment_lines:
            raise WarehouseReceiptValidationError("Shipment Product lines could not be resolved.")
        if shipment_line_id in (None, ""):
            if len(shipment_lines) != 1:
                raise WarehouseReceiptValidationError("Select the Product being physically received.")
            shipment_line = shipment_lines[0]
        else:
            try:
                line_pk = int(shipment_line_id)
            except (TypeError, ValueError):
                raise WarehouseReceiptValidationError("Selected Shipment Product is invalid.") from None
            shipment_line = next((row for row in shipment_lines if row.id == line_pk), None)
            if shipment_line is None:
                raise WarehouseReceiptValidationError("Selected Product does not belong to this Shipment.")

        po_ids = sorted({int(row.purchase_order_id) for row in shipment_lines})
        locked_pos = list(db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids)).order_by(PurchaseOrder.id).with_for_update()
        ).scalars())
        po_map = {row.id: row for row in locked_pos}
        po = po_map.get(int(shipment_line.purchase_order_id))
        if po is None or len(po_map) != len(po_ids):
            raise WarehouseReceiptValidationError("Shipment Purchase Order linkage is invalid.")

        _validate_local_line_balances(locked_pos,{int(shipment_line.purchase_order_line_id):good+damage})
        line_receipts = list(db.session.execute(
            select(WarehouseReceipt).where(WarehouseReceipt.shipment_line_id == shipment_line.id).order_by(WarehouseReceipt.id)
        ).scalars())
        before_line = receiving_progress_for_line(shipment_line, line_receipts)
        if before_line.remaining_qty <= 0:
            raise WarehouseReceiptValidationError(f"{shipment_line.item.item_code} has already been fully physically accounted for.")
        if accounted_now > before_line.remaining_qty:
            raise WarehouseReceiptValidationError(
                f"Good Quantity plus Damage Quantity cannot exceed the remaining quantity for {shipment_line.item.item_code}. "
                f"Maximum accountable is {before_line.remaining_qty:,}."
            )

        po_values = po_progress(po.id)
        effective_po_qty = int(po_values["effective"])
        po_accounted_before = _po_accounted_qty(po.id)
        po_remaining = max(0, effective_po_qty - po_accounted_before)
        if accounted_now > po_remaining:
            raise WarehouseReceiptValidationError(
                "Total warehouse quantity cannot exceed the effective PO quantity. "
                f"Maximum accountable is {po_remaining:,}."
            )

        inbound = InboundReceipt(
            receipt_ref=next_serial_reference("INB", pad=6),
            source_type=INBOUND_SOURCE_PURCHASE,
            purchase_order_id=po.id,
            shipment_id=shipment.id,
            dispatch_id=shipment.dispatch_id,
            status=INBOUND_AWAITING_ALLOCATION if good > 0 else INBOUND_ALLOCATED,
            created_by=actor_id,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        db.session.add(inbound)
        db.session.flush()
        inbound_line = InboundReceiptLine(
            inbound_receipt_id=inbound.id,
            item_id=shipment_line.item_id,
            shipment_line_id=shipment_line.id,
            received_qty=accounted_now,
            good_qty=good,
            damage_qty=damage,
            damage_remarks=damage_reason,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        db.session.add(inbound_line)
        db.session.flush()

        if shipment.sfda_status in {SFDA_CLEARED, SFDA_PENDING}:
            receipt_sfda_status = shipment.sfda_status
        else:
            try:
                receipt_sfda_status = normalize_sfda_status(sfda_status)
            except ValueError:
                raise WarehouseReceiptValidationError(
                    "SFDA Status is required before final Warehouse Receipt. Select SFDA Cleared or SFDA Pending."
                ) from None
        warehouse_receipts: list[WarehouseReceipt] = []
        damage_report: WarehouseDamageReport | None = None
        # Damage is attached to the first physical RCV for compatibility with the
        # existing immutable damage-report relationship.  It is never part of an
        # InboundReceiptBatch quantity and therefore can never be allocated.
        if normalized_batches:
            for index, lot in enumerate(normalized_batches):
                receipt = WarehouseReceipt(
                    receipt_ref=next_serial_reference("RCV", pad=6),
                    purchase_order_id=po.id,
                    shipment_id=shipment.id,
                    shipment_line_id=shipment_line.id,
                    dispatch_id=shipment.dispatch_id,
                    inventory_receipt_id=None,
                    received_qty=int(lot["quantity"]) + (damage if index == 0 else 0),
                    accepted_qty=int(lot["quantity"]),
                    batch=lot["batch"],
                    mfg_date=lot["mfg_date"],
                    exp_date=lot["exp_date"],
                    sfda_status=receipt_sfda_status,
                    created_by=actor_id,
                    created_at=utcnow(),
                )
                db.session.add(receipt)
                db.session.flush()
                warehouse_receipts.append(receipt)
                db.session.add(InboundReceiptBatch(
                    inbound_receipt_line_id=inbound_line.id,
                    batch=lot["batch"], quantity=int(lot["quantity"]),
                    mfg_date=lot["mfg_date"], exp_date=lot["exp_date"],
                    warehouse_receipt_id=receipt.id, inventory_receipt_id=None,
                    created_at=utcnow(), updated_at=utcnow(),
                ))
                db.session.flush()
        else:
            # Damage-only receipt has no allocatable batch row.  Keep one legacy
            # RCV projection for traceability using a non-stock sentinel lot.
            today = utcnow().date()
            from datetime import timedelta
            receipt = WarehouseReceipt(
                receipt_ref=next_serial_reference("RCV", pad=6),
                purchase_order_id=po.id,
                shipment_id=shipment.id,
                shipment_line_id=shipment_line.id,
                dispatch_id=shipment.dispatch_id,
                inventory_receipt_id=None,
                received_qty=damage,
                accepted_qty=0,
                batch="DAMAGE-ONLY",
                mfg_date=today - timedelta(days=1),
                exp_date=today + timedelta(days=1),
                sfda_status=receipt_sfda_status,
                created_by=actor_id,
                created_at=utcnow(),
            )
            db.session.add(receipt)
            db.session.flush()
            warehouse_receipts.append(receipt)

        primary_receipt = warehouse_receipts[0]
        # Keep the legacy Inbound line anchored to the physical Warehouse Receipt
        # so Pending Allocation inherits the exact SFDA status just like the current flow.
        inbound_line.warehouse_receipt_id = primary_receipt.id
        db.session.flush()
        if damage > 0:
            damage_report = WarehouseDamageReport(
                damage_ref=next_serial_reference("DMG", pad=6),
                purchase_order_id=po.id,
                dispatch_id=shipment.dispatch_id,
                shipment_id=shipment.id,
                warehouse_receipt_id=primary_receipt.id,
                item_id=shipment_line.item_id,
                damage_qty=damage,
                remarks=damage_reason,
                reported_by=actor_id,
                reported_at=utcnow(),
                created_at=utcnow(),
            )
            db.session.add(damage_report)
            db.session.flush()
            add_audit_event(
                module="damage_reports", action="warehouse_damage_report_created",
                summary=f"Damage Report {damage_report.damage_ref} recorded {damage:,} damaged units for Shipment {shipment.shipment_ref}.",
                entity_type="warehouse_damage_report", entity_id=damage_report.id, reference=damage_report.damage_ref,
                metadata={"shipment_id": shipment.id, "shipment_line_id": shipment_line.id, "item_id": shipment_line.item_id,
                          "warehouse_receipt_id": primary_receipt.id, "damage_qty": damage, "remarks": damage_reason},
                actor_id=actor_id,
            )

        add_audit_event(
            module="warehouse_receipt", action="warehouse_physical_receipt_confirmed",
            summary=(f"Inbound receipt {inbound.receipt_ref} physically accounted {accounted_now:,} units from Shipment "
                     f"{shipment.shipment_ref}: {good:,} good across {len(normalized_batches)} batch(es), {damage:,} damaged."),
            entity_type="inbound_receipt", entity_id=inbound.id, reference=inbound.receipt_ref,
            metadata={
                "purchase_order_id": po.id, "po_effective_qty": effective_po_qty,
                "po_accounted_before": po_accounted_before, "po_accounted_after": po_accounted_before + accounted_now,
                "dispatch_id": shipment.dispatch_id, "shipment_id": shipment.id, "shipment_ref": shipment.shipment_ref,
                "shipment_line_id": shipment_line.id, "purchase_order_line_id": shipment_line.purchase_order_line_id,
                "item_id": shipment_line.item_id, "good_qty": good, "damage_qty": damage, "accounted_qty": accounted_now,
                "sfda_status": receipt_sfda_status,
                "batch_count": len(normalized_batches), "warehouse_receipt_refs": [r.receipt_ref for r in warehouse_receipts],
                "active_inventory_created": False,
            }, actor_id=actor_id,
        )

        db.session.flush()
        after = receiving_progress(shipment.id)
        if after.remaining_qty == 0:
            old_status = shipment.status
            shipment.status = SHIPMENT_RECEIVED_WAREHOUSE
            shipment.updated_at = utcnow()
            status_activity = ShipmentActivity(
                activity_ref=next_serial_reference("STA", pad=6), shipment_id=shipment.id,
                purchase_order_id=shipment.purchase_order_id, activity_type="STATUS_CHANGED",
                old_status=old_status, new_status=SHIPMENT_RECEIVED_WAREHOUSE, reason=None,
                performed_by=actor_id, created_at=utcnow(),
                activity_metadata={"dispatch_id": shipment.dispatch_id, "shipment_ref": shipment.shipment_ref,
                                   "inbound_receipt_id": inbound.id, "inbound_receipt_ref": inbound.receipt_ref,
                                   "warehouse_receipt_id": primary_receipt.id, "warehouse_receipt_ref": primary_receipt.receipt_ref,
                                   "accounted_qty": after.accounted_qty, "good_received_qty": after.accepted_qty,
                                   "damage_qty": after.damage_qty, "automatic_from_warehouse_receipt": True,
                                   "allocation_required_qty": after.awaiting_allocation_qty},
            )
            db.session.add(status_activity)
            db.session.flush()
            for related_po in locked_pos:
                refresh_po_status(related_po)
            add_audit_event(
                module="shipments", action="shipment_status_updated",
                summary=(f"Shipment {shipment.shipment_ref} moved from {old_status.replace('_', ' ').title()} "
                         "to Received in Warehouse after physical receipt fully accounted the Shipment."),
                entity_type="shipment", entity_id=shipment.id, reference=shipment.shipment_ref,
                metadata={"purchase_order_id": shipment.purchase_order_id, "purchase_order_ids": po_ids,
                          "dispatch_id": shipment.dispatch_id, "shipment_id": shipment.id,
                          "old_status": old_status, "new_status": SHIPMENT_RECEIVED_WAREHOUSE,
                          "shipment_qty": int(shipment.shipped_qty), "accounted_qty": after.accounted_qty,
                          "good_received_qty": after.accepted_qty, "damage_qty": after.damage_qty,
                          "activity_ref": status_activity.activity_ref, "physical_receipt_complete": True,
                          "allocation_affects_shipment_timeline": False}, actor_id=actor_id,
            )

        _refresh_inbound_status(inbound)
        db.session.commit()
        return warehouse_receipts, damage_report, after, inbound
    except IntegrityError:
        db.session.rollback()
        raise WarehouseReceiptValidationError(
            "Warehouse Receipt failed database validation. No Inventory or Damage Report was created."
        ) from None
    except WarehouseReceiptValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        raise


def receive_shipment(
    *, shipment_id: int, actor_id: int, shipment_line_id=None, good_qty=None, received_qty=None,
    damage_found=False, damage_qty=None, damage_remarks=None, batch=None, mfg_date=None,
    exp_date=None, allocations: Iterable[dict] | None = None, sfda_status=None,
) -> tuple[WarehouseReceipt, None, ReceivingProgress]:
    """Backward-compatible single-batch wrapper for existing callers/tests."""
    supplied_allocations = list(allocations or [])
    if any(str(row.get("location_id") or "").strip() or str(row.get("quantity") or "").strip() for row in supplied_allocations):
        raise WarehouseReceiptValidationError(
            "Location allocation is a separate step after physical receipt. Confirm Receive first, then use Allocate."
        )
    if good_qty is None and received_qty is not None:
        good_qty = received_qty
    good = _whole(good_qty, "Good Received Quantity", allow_zero=True)
    batches = [] if good == 0 else [{"batch": batch, "quantity": good, "mfg_date": mfg_date, "exp_date": exp_date}]
    receipts, _damage, progress, _inbound = receive_shipment_batches(
        shipment_id=shipment_id, actor_id=actor_id, shipment_line_id=shipment_line_id,
        good_qty=good, damage_found=damage_found, damage_qty=damage_qty,
        damage_remarks=damage_remarks, batches=batches, sfda_status=sfda_status,
    )
    return receipts[0], None, progress


def allocate_receipt(
    *,
    receipt_id: int,
    actor_id: int,
    allocations: Iterable[dict],
) -> tuple[WarehouseReceipt, InventoryReceipt, ReceivingProgress]:
    """Stage 2: allocate one RCV's good quantity into active Inventory.

    The WarehouseReceipt row is locked and revalidated so concurrent users
    cannot allocate the same good quantity twice. Full allocation is required
    in one operation; damaged quantity is excluded by construction.
    """
    try:
        receipt = db.session.execute(
            select(WarehouseReceipt).where(WarehouseReceipt.id == int(receipt_id)).with_for_update()
        ).scalar_one_or_none()
        if receipt is None:
            raise WarehouseReceiptValidationError("Warehouse Receipt was not found.")
        if int(receipt.accepted_qty or 0) <= 0:
            raise WarehouseReceiptValidationError("This Warehouse Receipt has no Good Quantity requiring allocation.")
        if receipt.inventory_receipt_id is not None:
            raise WarehouseReceiptValidationError("This Warehouse Receipt has already been allocated.")

        shipment = db.session.execute(
            select(Shipment).where(Shipment.id == receipt.shipment_id).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if shipment is None:
            raise WarehouseReceiptValidationError("Shipment relationship is invalid.")
        _require_life_receiving(shipment)
        if receiving_progress(shipment.id).remaining_qty > 0:
            raise WarehouseReceiptValidationError(
                "Complete physical receipt for all Shipment Products before Warehouse Allocation."
            )
        shipment_line = db.session.get(ShipmentLine, receipt.shipment_line_id) if receipt.shipment_line_id else None
        item_id = shipment_line.item_id if shipment_line is not None else shipment.item_id

        try:
            inventory_receipt, normalized_allocations = create_receipt_in_transaction(
                actor_id=actor_id,
                item_id=item_id,
                allocations=list(allocations or []),
                batch=receipt.batch,
                received_qty=int(receipt.accepted_qty),
                mfg_date=receipt.mfg_date,
                exp_date=receipt.exp_date,
                purchase_order_id=receipt.purchase_order_id,
                shipment_id=receipt.shipment_id,
                dispatch_id=receipt.dispatch_id,
                inventory_ref=next_serial_reference("INV", pad=6),
                require_active_item=True,
                sfda_status=receipt.sfda_status,
            )
        except InventoryValidationError as exc:
            raise WarehouseReceiptValidationError(str(exc)) from None

        inventory_receipt.warehouse_receipt_id = receipt.id
        db.session.flush()
        receipt.inventory_receipt_id = inventory_receipt.id
        inbound_batch = db.session.execute(
            select(InboundReceiptBatch).where(InboundReceiptBatch.warehouse_receipt_id == receipt.id).with_for_update()
        ).scalar_one_or_none()
        if inbound_batch is not None:
            inbound_batch.inventory_receipt_id = inventory_receipt.id
            inbound_batch.updated_at = utcnow()
            inbound = db.session.get(InboundReceipt, inbound_batch.line.inbound_receipt_id)
            if inbound is not None:
                _refresh_inbound_status(inbound)
        db.session.flush()

        allocation_metadata = [
            {
                "location_id": row.location.id,
                "location": f"{row.location.main_location} — {row.location.rack}",
                "quantity": int(row.quantity),
            }
            for row in normalized_allocations
        ]
        stock_activity = record_stock_activity(
            receipt=inventory_receipt,
            activity_type="RECEIVED",
            reason=f"Warehouse allocation {receipt.receipt_ref}",
            actor_id=actor_id,
            old_quantity=0,
            new_quantity=int(receipt.accepted_qty),
            metadata={
                "warehouse_allocation": True,
                "warehouse_receipt_id": receipt.id,
                "warehouse_receipt_ref": receipt.receipt_ref,
                "purchase_order_id": receipt.purchase_order_id,
                "dispatch_id": receipt.dispatch_id,
                "shipment_id": receipt.shipment_id,
                "shipment_ref": shipment.shipment_ref,
                "shipment_line_id": shipment_line.id if shipment_line else None,
                "purchase_order_line_id": shipment_line.purchase_order_line_id if shipment_line else None,
                "item_id": item_id,
                "item_code": shipment_line.item.item_code if shipment_line else shipment.item.item_code,
                "item_name": shipment_line.item.item_name if shipment_line else shipment.item.item_name,
                "batch": receipt.batch,
                "good_qty": int(receipt.accepted_qty),
                "damage_qty": int(receipt.damage_qty),
                "allocations": allocation_metadata,
            },
        )
        db.session.flush()

        add_audit_event(
            module="warehouse_receipt",
            action="warehouse_location_allocation_completed",
            summary=(
                f"Warehouse receipt {receipt.receipt_ref} allocated {int(receipt.accepted_qty):,} good units "
                f"to active Inventory {inventory_receipt.inventory_ref}."
            ),
            entity_type="warehouse_receipt",
            entity_id=receipt.id,
            reference=receipt.receipt_ref,
            metadata={
                "purchase_order_id": receipt.purchase_order_id,
                "dispatch_id": receipt.dispatch_id,
                "shipment_id": receipt.shipment_id,
                "warehouse_receipt_id": receipt.id,
                "warehouse_receipt_ref": receipt.receipt_ref,
                "inventory_receipt_id": inventory_receipt.id,
                "inventory_ref": inventory_receipt.inventory_ref,
                "good_qty": int(receipt.accepted_qty),
                "damage_qty": int(receipt.damage_qty),
                "allocations": allocation_metadata,
                "stock_activity_ref": stock_activity.activity_ref,
                "shipment_status_changed": False,
            },
            actor_id=actor_id,
        )

        db.session.flush()
        progress = receiving_progress(receipt.shipment_id)
        db.session.commit()
        return receipt, inventory_receipt, progress
    except IntegrityError:
        db.session.rollback()
        raise WarehouseReceiptValidationError(
            "Warehouse allocation failed database validation. No Inventory changes were saved."
        ) from None
    except WarehouseReceiptValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        raise
