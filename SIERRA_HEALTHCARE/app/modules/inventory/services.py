from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Iterable

from openpyxl import load_workbook
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.exc import DBAPIError, IntegrityError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.quantity_labels import quantity_header_key
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_serial_references
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport
from SIERRA_HEALTHCARE.app.modules.shortage_reports.models import SHORTAGE_SOURCE_DIRECT, WarehouseShortageReport
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery, operational_location_balance_subquery, load_current_receipt_balances
from SIERRA_HEALTHCARE.app.modules.inventory.position_reservations import (PositionReservationError, locked_active_position_reservations,
    move_active_position_reservations, relabel_active_position_reservations)
from SIERRA_HEALTHCARE.app.modules.inventory.relocation_input import positive_quantity, request_identity, request_fingerprint
from SIERRA_HEALTHCARE.app.modules.inventory.relocation_errors import relocation_database_message
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import SFDA_CLEARED, SFDA_PENDING, normalize_sfda_status
from SIERRA_HEALTHCARE.app.modules.inventory.models import (
    INBOUND_ALLOCATED, INBOUND_AWAITING_ALLOCATION, INBOUND_PARTIALLY_ALLOCATED, INBOUND_SOURCE_DIRECT, INBOUND_SOURCE_PURCHASE,
    InboundReceipt, InboundReceiptBatch, InboundReceiptLine, InventoryReceipt, InventoryReceiptLocation,
    InventoryStockRemoval, StockActivity, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_CLEAR, STOCK_ISSUE_RESOLVED,
)
from SIERRA_HEALTHCARE.app.modules.items.models import Item, ItemFlavour
from ..items import flavours
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_PHYSICAL, LOCATION_KIND_UNALLOCATED, LOCATION_KIND_AISLE
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display, location_display_name
from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_event, emit_permission_event
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOutLine

REQUIRED_HEADERS = [
    "Select Item By",
    "Select Item",
    "Item Code",
    "NUPCO Code",
    "Item Name",
    "Batch",
    "MFG Date",
    "EXP Date",
    "Location",
    "Location Quantity",
]
# Backward compatibility for the immediately previous dynamic Inventory template.
# The old QTY value is never trusted independently: it must reconcile exactly to
# the sum of Location Qty rows for the derived receipt group or the upload is rejected.
PREVIOUS_DYNAMIC_HEADERS = [
    "Select Item By", "Select Item", "Item Code", "NUPCO Code", "Item Name",
    "Batch", "QUANTITY", "MFG Date", "EXP Date", "Location", "Location Quantity",
]
# Compatibility only: an older dynamic template exposed Inventory Group before the
# previous duplicate-QTY format. It remains accepted with the same reconciliation rule.
LEGACY_DYNAMIC_HEADERS = ["Inventory Group", *PREVIOUS_DYNAMIC_HEADERS]
LEGACY_REQUIRED_HEADERS = [
    "Inventory Group",
    "Item Code",
    "Batch",
    "Received Quantity",
    "MFG Date",
    "EXP Date",
    "Main Location",
    "Rack",
    "Location Quantity",
]
ITEM_SELECTOR_MODES = {"Item Code", "NUPCO Code", "NUPCO Trade Code", "Item Name"}


class InventoryValidationError(ValueError):
    pass


@dataclass(frozen=True)
class ImportRow:
    excel_row: int
    inventory_group: str
    item_code: str
    batch: str
    received_qty: str
    mfg_date: str
    exp_date: str
    main_location: str
    rack: str
    location_qty: str
    legacy_received_qty: str = ""
    select_item_by: str = ""
    select_item: str = ""
    nupco_code: str = ""
    item_name: str = ""
    location: str = ""
    matched_item: str = ""
    matched_flavour: str = ""
    matched_location: str = ""
    errors: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {
            "excel_row": self.excel_row,
            "inventory_group": self.inventory_group,
            "item_code": self.item_code,
            "select_item_by": self.select_item_by,
            "select_item": self.select_item,
            "nupco_code": self.nupco_code,
            "item_name": self.item_name,
            "batch": self.batch,
            "received_qty": self.received_qty,
            "mfg_date": self.mfg_date,
            "exp_date": self.exp_date,
            "main_location": self.main_location,
            "rack": self.rack,
            "location": self.location,
            "location_qty": self.location_qty,
            "legacy_received_qty": self.legacy_received_qty,
            "errors": list(self.errors),
            **({"matched_item": self.matched_item, "matched_location": self.matched_location, "matched_flavour":self.matched_flavour}
               if self.matched_item or self.matched_location else {}),
        }


@dataclass(frozen=True)
class ImportPreview:
    rows: tuple[ImportRow, ...]

    @property
    def groups(self) -> dict[str, tuple[ImportRow, ...]]:
        grouped: dict[str, list[ImportRow]] = defaultdict(list)
        for row in self.rows:
            grouped[row.inventory_group or f"__row_{row.excel_row}"].append(row)
        return {key: tuple(value) for key, value in grouped.items()}

    @property
    def display_groups(self) -> tuple[dict, ...]:
        return self.display_group_summaries()

    def display_group_summaries(self, *, include_locations=True) -> tuple[dict, ...]:
        """Presentation-only Item + Batch summaries while preserving exact Location rows."""
        grouped: dict[tuple[str, str], list[ImportRow]] = defaultdict(list)
        for row in self.rows:
            grouped[(row.item_code or row.item_name, row.batch)].append(row)
        summaries: list[dict] = []
        for (_item_key, _batch_key), rows in grouped.items():
            first = rows[0]
            valid_qty = 0
            for row in rows:
                try:
                    valid_qty += _parse_integer_quantity(row.location_qty, "Location Quantity")
                except InventoryValidationError:
                    pass
            mfg_values = {row.mfg_date for row in rows if row.mfg_date}
            exp_values = {row.exp_date for row in rows if row.exp_date}
            errors = tuple(dict.fromkeys(error for row in rows for error in row.errors))
            summaries.append({
                "item_code": first.item_code,
                "nupco_code": first.nupco_code,
                "item_name": first.item_name,
                "batch": first.batch,
                "mfg_date": next(iter(mfg_values)) if len(mfg_values) == 1 else ("Multiple" if mfg_values else ""),
                "exp_date": next(iter(exp_values)) if len(exp_values) == 1 else ("Multiple" if exp_values else ""),
                "total_qty": valid_qty,
                "location_count": len(rows),
                **({"rows":tuple(rows),"locations":tuple(row.as_dict() for row in rows)} if include_locations else {}),
                "valid": not errors,
                "errors": errors,
            })
        return tuple(summaries)

    @property
    def total(self) -> int:
        return len(self.groups)

    @property
    def valid_count(self) -> int:
        return sum(1 for rows in self.groups.values() if rows and all(row.valid for row in rows))

    @property
    def invalid_count(self) -> int:
        return self.total - self.valid_count


@dataclass(frozen=True)
class NormalizedAllocation:
    location: Location
    quantity: int



def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _parse_date(value, label: str) -> date:
    from apex_runtime.date_formats import parse_date
    try:
        return parse_date(value, label)
    except ValueError as exc:
        raise InventoryValidationError(str(exc)) from exc


def _parse_integer_quantity(value, label: str) -> int:
    """Parse a positive whole-number quantity without rounding decimals."""
    if value is None:
        raise InventoryValidationError(f"{label} is required.")
    if isinstance(value, bool):
        raise InventoryValidationError(f"{label} must be a whole number.")
    if isinstance(value, int):
        qty = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise InventoryValidationError(f"{label} must be a whole number.")
        qty = int(value)
    else:
        text_value = str(value).strip()
        if not text_value:
            raise InventoryValidationError(f"{label} is required.")
        if not text_value.isdigit():
            raise InventoryValidationError(f"{label} must be a whole number.")
        qty = int(text_value)
    if qty <= 0:
        raise InventoryValidationError(f"{label} must be greater than zero.")
    if qty > 9_223_372_036_854_775_807:
        raise InventoryValidationError(f"{label} is too large.")
    return qty


def _parse_qty(value) -> int:
    return _parse_integer_quantity(value, "Received Quantity")


def _parse_nonnegative_integer_quantity(value, label: str) -> int:
    if value is None or isinstance(value, bool):
        raise InventoryValidationError(f"{label} is required.")
    text = str(value).strip()
    if not text or not text.isdigit():
        raise InventoryValidationError(f"{label} must be a whole number.")
    qty = int(text)
    if qty < 0 or qty > 9_223_372_036_854_775_807:
        raise InventoryValidationError(f"{label} is invalid.")
    return qty

def _validate_business_dates(mfg: date, exp: date, *, existing=None, released_production=False) -> None:
    from apex_runtime.business_dates import batch_dates
    try:batch_dates(mfg,exp,old_mfg=getattr(existing,'mfg_date',None),old_exp=getattr(existing,'exp_date',None),released_production=released_production)
    except ValueError as error:raise InventoryValidationError(str(error)) from None


def normalize_receipt_values(*, batch, received_qty, mfg_date, exp_date, _existing=None, _released_production=False) -> dict:
    batch_value = str(batch or "").strip()
    if not batch_value:
        raise InventoryValidationError("Batch is required.")
    if len(batch_value) > 128:
        raise InventoryValidationError("Batch is too long.")
    qty = _parse_qty(received_qty)
    mfg = _parse_date(mfg_date, "MFG Date")
    exp = _parse_date(exp_date, "EXP Date")
    _validate_business_dates(mfg, exp, existing=_existing, released_production=_released_production)
    return {"batch": batch_value, "received_qty": qty, "mfg_date": mfg, "exp_date": exp}


def _get_item(item_id, *, require_active: bool) -> Item:
    if item_id in (None, ""):
        raise InventoryValidationError("Item Code is required.")
    try:
        value = int(item_id)
    except (TypeError, ValueError):
        raise InventoryValidationError("Selected Item is invalid.") from None
    if value <= 0:
        raise InventoryValidationError("Selected Item is invalid.")
    item = db.session.get(Item, value)
    if item is None:
        raise InventoryValidationError("Selected Item is invalid.")
    if require_active and not item.is_active:
        raise InventoryValidationError("Selected Item is inactive.")
    return item


def _qty_text(value: int) -> str:
    return str(int(value))


def _json_safe(value):
    """Convert stock-change metadata to JSONB-safe primitive values.

    Inventory updates may contain Python date/datetime objects. Passing those
    directly into PostgreSQL JSONB causes the transaction to fail during JSON
    serialization. Keep business values typed on the receipt, but serialize
    operational/audit metadata deliberately at the boundary.
    """
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return value


def _stock_activity(
    *,
    receipt: InventoryReceipt,
    activity_type: str,
    reason: str,
    actor_id: int | None,
    old_quantity: int | None,
    new_quantity: int | None,
    metadata: dict | None = None,
    quantity_in: int | None = None,
    quantity_out: int | None = None,
    from_location_id: int | None = None,
    to_location_id: int | None = None,
    transfer_out_id: int | None = None,
    transfer_return_id: int | None = None,
) -> StockActivity:
    safe_metadata = _json_safe(metadata or {})
    activity_key = str(activity_type or "").strip().upper()
    old_value = int(old_quantity) if old_quantity is not None else None
    new_value = int(new_quantity) if new_quantity is not None else None
    delta = (new_value - old_value) if old_value is not None and new_value is not None else None
    metadata_qty = safe_metadata.get("quantity") or safe_metadata.get("quantity_removed")
    if quantity_in is None and quantity_out is None:
        if activity_key in {"RECEIVED", "TRANSFER_RETURN"}:
            quantity_in = int(metadata_qty or (delta if delta and delta > 0 else new_value or 0)) or None
        elif activity_key in {"TRANSFER_OUT", "REMOVED"}:
            quantity_out = int(metadata_qty or (-delta if delta and delta < 0 else old_value or 0)) or None
        elif activity_key == "UPDATED" and delta:
            if delta > 0:
                quantity_in = delta
            elif delta < 0:
                quantity_out = abs(delta)
    if from_location_id is None:
        from_location_id = safe_metadata.get("from_location_id")
        if from_location_id is None and activity_key in {"TRANSFER_OUT", "REMOVED"}:
            from_location_id = safe_metadata.get("location_id")
    if to_location_id is None:
        to_location_id = safe_metadata.get("to_location_id")
        if to_location_id is None and activity_key == "TRANSFER_RETURN":
            to_location_id = safe_metadata.get("location_id")
    if transfer_out_id is None:
        transfer_out_id = safe_metadata.get("transfer_out_id")
    if transfer_return_id is None:
        transfer_return_id = safe_metadata.get("transfer_return_id")
    source_reference = ""
    for reference_key in (
        "return_ref", "transfer_ref", "direct_receipt_ref", "inbound_receipt_ref",
        "warehouse_receipt_ref", "damage_report_ref", "removal_ref", "holding_ref",
    ):
        source_reference = str(safe_metadata.get(reference_key) or "").strip()
        if source_reference:
            break
    activity = StockActivity(
        activity_ref=next_serial_reference("STA", pad=6),
        inventory_receipt_id=receipt.id,
        item_id=receipt.item_id,
        activity_type=activity_type,
        source_reference=source_reference or None,
        old_quantity=old_quantity,
        new_quantity=new_quantity,
        reason=reason,
        performed_by=actor_id,
        purchase_order_id=getattr(receipt, "purchase_order_id", None),
        shipment_id=getattr(receipt, "shipment_id", None),
        dispatch_id=getattr(receipt, "dispatch_id", None),
        warehouse_receipt_id=getattr(receipt, "warehouse_receipt_id", None),
        from_location_id=int(from_location_id) if from_location_id else None,
        to_location_id=int(to_location_id) if to_location_id else None,
        quantity_in=int(quantity_in) if quantity_in else None,
        quantity_out=int(quantity_out) if quantity_out else None,
        transfer_out_id=int(transfer_out_id) if transfer_out_id else None,
        transfer_return_id=int(transfer_return_id) if transfer_return_id else None,
        created_at=utcnow(),
        activity_metadata=safe_metadata,
    )
    db.session.add(activity)
    return activity

def _load_locations(location_ids: set[int]) -> dict[int, Location]:
    if not location_ids:
        return {}
    return {
        location.id: location
        for location in db.session.execute(select(Location).where(Location.id.in_(location_ids)).options(selectinload(Location.warehouse)).order_by(Location.id).with_for_update(of=Location).execution_options(populate_existing=True)).scalars()
    }


def normalize_allocations(
    allocations: Iterable[dict],
    *,
    received_qty: int,
    existing_location_ids: set[int] | None = None,
    _locked_locations: dict[int, Location] | None = None,
) -> list[NormalizedAllocation]:
    raw_rows = list(allocations or [])
    if not raw_rows:
        raise InventoryValidationError("At least one storage location is required.")

    existing_location_ids = existing_location_ids or set()
    parsed: list[tuple[int, int]] = []
    seen: set[int] = set()
    for index, row in enumerate(raw_rows, start=1):
        raw_id = row.get("location_id")
        if raw_id in (None, ""):
            raise InventoryValidationError(f"Storage allocation row {index}: Location is required.")
        try:
            location_id = int(raw_id)
        except (TypeError, ValueError):
            raise InventoryValidationError(f"Storage allocation row {index}: Selected location is invalid.") from None
        if location_id <= 0:
            raise InventoryValidationError(f"Storage allocation row {index}: Selected location is invalid.")
        if location_id in seen:
            raise InventoryValidationError("The same storage location cannot be selected twice for one receipt.")
        seen.add(location_id)
        quantity = _parse_integer_quantity(row.get("quantity"), f"Storage allocation row {index} quantity")
        parsed.append((location_id, quantity))

    locations = _locked_locations if _locked_locations is not None else _load_locations({location_id for location_id, _ in parsed})
    normalized: list[NormalizedAllocation] = []
    for location_id, quantity in parsed:
        location = locations.get(location_id)
        if location is None:
            raise InventoryValidationError("Selected location is invalid.")
        location_label = location_display_name(location)
        if not location.is_active and location_id not in existing_location_ids:
            raise InventoryValidationError(f"Selected location {location_label} is inactive.")
        if location.location_kind == LOCATION_KIND_AISLE:
            from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisle_locations import require_eligible_aisle
            require_eligible_aisle(location, InventoryValidationError)
        elif location.location_kind == LOCATION_KIND_UNALLOCATED:
            pass
        elif location.warehouse is not None and not location.warehouse.is_rack_based:
            pass
        elif not str(location.level or "").strip() and location_id not in existing_location_ids:
            raise InventoryValidationError(f"Selected location {location_label} has no Level assigned and cannot be used for a new allocation.")
        normalized.append(NormalizedAllocation(location=location, quantity=quantity))

    total = sum(allocation.quantity for allocation in normalized)
    if total < received_qty:
        raise InventoryValidationError(f"{_qty_text(received_qty - total)} quantity is still unallocated.")
    if total > received_qty:
        raise InventoryValidationError(f"Allocated quantity exceeds received quantity by {_qty_text(total - received_qty)}.")
    return normalized


def _allocation_metadata(allocations: Iterable[NormalizedAllocation]) -> list[dict]:
    return [
        {
            "location_id": allocation.location.id,
            "location": location_display_name(allocation.location),
            "warehouse_id": allocation.location.warehouse_id,
            "warehouse": allocation.location.warehouse_code,
            "quantity": int(allocation.quantity),
        }
        for allocation in allocations
    ]


def create_receipt_in_transaction(
    *,
    actor_id: int | None,
    item_id,
    allocations: Iterable[dict],
    batch,
    received_qty,
    mfg_date,
    exp_date,
    purchase_order_id: int | None = None,
    purchase_order_line_id: int | None = None,
    shipment_id: int | None = None,
    dispatch_id: int | None = None,
    inventory_ref: str | None = None,
    require_active_item: bool = True,
    sfda_status: str = SFDA_CLEARED,
    _released_production: bool = False,
    flavour_id=None, preserve_unassigned=False, _flavour_choices=None,
) -> tuple[InventoryReceipt, list[NormalizedAllocation]]:
    """Build one Inventory receipt inside the caller's transaction.

    Reused by Phase 5 Warehouse Receipt so Inventory + PO/Shipment receiving +
    Stock Activity + audit can commit atomically. Existing manual Inventory
    creation continues to use ``create_receipt`` below.
    """
    values = normalize_receipt_values(batch=batch, received_qty=received_qty, mfg_date=mfg_date, exp_date=exp_date,
        _released_production=_released_production)
    return _persist_validated_receipt(actor_id=actor_id, item_id=item_id, allocations=allocations,
        values=values, purchase_order_id=purchase_order_id, purchase_order_line_id=purchase_order_line_id,
        shipment_id=shipment_id, dispatch_id=dispatch_id, inventory_ref=inventory_ref,
        require_active_item=require_active_item, sfda_status=sfda_status, flavour_id=flavour_id,
        preserve_unassigned=preserve_unassigned, _flavour_choices=_flavour_choices)


def _expired_values(*, batch, received_qty, mfg_date, exp_date, _import=False):
    """Value validation only. No return or posting is created here."""
    batch_value = str(batch or "").strip()
    if not batch_value or len(batch_value) > 128 or any(ord(c) < 32 for c in batch_value):
        raise InventoryValidationError("Batch is required and must be at most 128 characters.")
    qty = _parse_qty(received_qty)
    mfg, exp = _parse_date(mfg_date, "MFG Date"), _parse_date(exp_date, "EXP Date")
    if _import:
        _expired_import_dates(mfg, exp)
    elif exp >= business_today():
        raise InventoryValidationError("Only expired stock can be received here. Use the normal return workflow for unexpired stock.")
    if exp <= mfg:
        raise InventoryValidationError("EXP Date must be after MFG Date.")
    return {"batch": batch_value, "received_qty": qty, "mfg_date": mfg, "exp_date": exp}


def normalize_expired_return_values(*, batch, received_qty, mfg_date, exp_date):
    return _expired_values(batch=batch, received_qty=received_qty, mfg_date=mfg_date, exp_date=exp_date)


def create_expired_return_receipt_in_transaction(*, actor_id, item_id, allocations, batch, received_qty, mfg_date, exp_date, flavour_id=None, preserve_unassigned=False, _flavour_choices=None):
    values = normalize_expired_return_values(batch=batch, received_qty=received_qty, mfg_date=mfg_date, exp_date=exp_date)
    return _persist_validated_receipt(actor_id=actor_id, item_id=item_id, allocations=allocations, values=values,
        flavour_id=flavour_id, preserve_unassigned=preserve_unassigned, _flavour_choices=_flavour_choices)


def _persist_validated_receipt(*, actor_id, item_id, allocations, values, purchase_order_id=None,
        purchase_order_line_id=None, shipment_id=None, dispatch_id=None, inventory_ref=None,
        require_active_item=True, sfda_status=SFDA_CLEARED, flavour_id=None, preserve_unassigned=False, _flavour_choices=None):
    """Single canonical receipt/allocation writer, after workflow-specific validation."""
    item = _get_item(item_id, require_active=require_active_item)
    if not (preserve_unassigned and flavour_id in (None,'')):
        try:
            options = _flavour_choices if _flavour_choices is not None else flavours.choices_for([item.id], active_only=False, lock=True)
            selected = flavours.resolve_choice(options.get(item.id, ()), flavour_id)
            if selected:
                values = {**values, 'flavour_id':selected.id}
        except ValueError as exc:
            raise InventoryValidationError(str(exc)) from None
    normalized_allocations = normalize_allocations(allocations, received_qty=values["received_qty"])
    try:
        normalized_sfda_status = normalize_sfda_status(sfda_status)
    except ValueError as exc:
        raise InventoryValidationError(str(exc)) from None
    receipt = InventoryReceipt(
        inventory_ref=inventory_ref or next_serial_reference("INT", pad=6),
        item_id=item.id,
        created_by=actor_id,
        updated_by=actor_id,
        purchase_order_id=purchase_order_id,
        purchase_order_line_id=purchase_order_line_id,
        shipment_id=shipment_id,
        dispatch_id=dispatch_id,
        sfda_status=normalized_sfda_status,
        **values,
    )
    db.session.add(receipt)
    db.session.flush()
    for allocation in normalized_allocations:
        db.session.add(InventoryReceiptLocation(
            receipt_id=receipt.id,
            location_id=allocation.location.id,
            quantity=allocation.quantity,
        ))
    db.session.flush()
    add_audit_event(
        module="inventory",
        action="inventory_receipt_created",
        summary=f"Inventory receipt {receipt.inventory_ref} was created for Item {item.item_code}.",
        entity_type="inventory_receipt",
        entity_id=receipt.id,
        reference=receipt.inventory_ref,
        metadata={
            "item_id": item.id,
            "item_code": item.item_code,
            "batch": receipt.batch,
            "mfg_date": receipt.mfg_date.isoformat(),
            "exp_date": receipt.exp_date.isoformat(),
            "received_qty": int(receipt.received_qty),
            "allocations": _allocation_metadata(normalized_allocations),
            "purchase_order_id": purchase_order_id,
            "purchase_order_line_id": purchase_order_line_id,
            "shipment_id": shipment_id,
            "dispatch_id": dispatch_id,
            "sfda_status": normalized_sfda_status,
        },
        actor_id=actor_id,
    )
    return receipt, normalized_allocations


def record_stock_activity(
    *,
    receipt: InventoryReceipt,
    activity_type: str,
    reason: str,
    actor_id: int | None,
    old_quantity: int | None = None,
    new_quantity: int | None = None,
    metadata: dict | None = None,
    quantity_in: int | None = None,
    quantity_out: int | None = None,
    from_location_id: int | None = None,
    to_location_id: int | None = None,
    transfer_out_id: int | None = None,
    transfer_return_id: int | None = None,
) -> StockActivity:
    """Public transactional Stock Activity hook for cross-module stock actions."""
    return _stock_activity(
        receipt=receipt,
        activity_type=activity_type,
        reason=reason,
        actor_id=actor_id,
        old_quantity=old_quantity,
        new_quantity=new_quantity,
        metadata=metadata,
        quantity_in=quantity_in,
        quantity_out=quantity_out,
        from_location_id=from_location_id,
        to_location_id=to_location_id,
        transfer_out_id=transfer_out_id,
        transfer_return_id=transfer_return_id,
    )


def relocate_inventory_location(
    *,
    inventory_allocation_id: int,
    destination_location_id: int,
    actor_id: int | None,
    reason,
    quantity=None,
    request_id=None,
    expected_source_location_id: int | None = None,
    expected_warehouse_id: int | None = None,
) -> dict:
    """Atomically move a requested physical quantity using canonical stock positions.

    Full moves retain the existing allocation identity where possible. Partial
    moves split only the exact receipt/location position and reuse the existing
    reservation split service. No receipt, receiving or pending-allocation
    workflow is called. The caller must supply an explicit Quantity and retry UUID;
    old browser code cannot silently request a full-stock movement.
    """
    try:
        try:
            normalized_reason = normalize_reason(reason, label="Relocation Reason")
        except ChangeReasonError as exc:
            raise InventoryValidationError(str(exc)) from exc

        try:
            moved_qty = positive_quantity(quantity)
            retry_id = request_identity(request_id)
        except ValueError as exc:
            raise InventoryValidationError(str(exc)) from exc

        try:
            allocation_id = int(inventory_allocation_id)
            destination_id = int(destination_location_id)
        except (TypeError, ValueError):
            raise InventoryValidationError("Selected Inventory stock or destination location is invalid.") from None
        if allocation_id <= 0 or destination_id <= 0:
            raise InventoryValidationError("Selected Inventory stock or destination location is invalid.")

        # Resolve the parent receipt first, then use the existing canonical lot lock
        # order (receipt -> all location allocations).  This prevents a concurrent
        # Transfer/Allocation writer from changing the exact source while relocation
        # is being confirmed.
        receipt_id = db.session.execute(
            select(InventoryReceiptLocation.receipt_id).where(InventoryReceiptLocation.id == allocation_id)
        ).scalar_one_or_none()
        if receipt_id is None:
            raise InventoryValidationError("The selected stock is no longer available. Refresh and try again.")

        receipt, allocations = _lock_inventory_lot(int(receipt_id), refresh_existing=True)
        try:
            fingerprint = request_fingerprint(
                allocation_id=allocation_id, destination_id=destination_id, quantity=moved_qty,
                source_location_id=expected_source_location_id, warehouse_id=expected_warehouse_id,
                reason=normalized_reason,
            )
        except (ValueError, TypeError):
            raise InventoryValidationError("Selected source location or warehouse is invalid.") from None
        # The canonical receipt lock serializes all relocations of this lot.
        # Query the EXISTING movement ledger only after that lock is acquired.
        # A committed request is replayed without a second movement or audit.
        previous = db.session.execute(
            select(StockActivity).where(
                StockActivity.inventory_receipt_id == int(receipt.id),
                StockActivity.activity_type == "RELOCATION",
                StockActivity.performed_by == actor_id,
                StockActivity.activity_metadata["relocation_request_id"].astext == retry_id,
            ).order_by(StockActivity.id.asc()).limit(1)
        ).scalar_one_or_none()
        if previous is not None:
            saved = previous.activity_metadata or {}
            if saved.get("relocation_fingerprint") != fingerprint or not isinstance(saved.get("relocation_result"), dict):
                raise InventoryValidationError("This relocation confirmation was already used for different details. Refresh and try again.")
            result = dict(saved["relocation_result"])
            result["replayed"] = True
            db.session.commit()  # release read/row locks; no stock write
            return result
        if receipt.stock_removed:
            raise InventoryValidationError("The selected stock is no longer available. Refresh and try again.")
        source_allocation = next((row for row in allocations if int(row.id) == allocation_id), None)
        if source_allocation is None:
            raise InventoryValidationError("The selected stock is no longer available. Refresh and try again.")
        source_location_id = int(source_allocation.location_id)

        if expected_source_location_id is not None:
            try:
                expected_source_id = int(expected_source_location_id)
            except (TypeError, ValueError):
                raise InventoryValidationError("Selected source location is invalid. Refresh and try again.") from None
            if expected_source_id != source_location_id:
                raise InventoryValidationError("Stock location changed. Refresh the 3D Warehouse and try again.")
        if source_location_id == destination_id:
            raise InventoryValidationError("Select a different destination location.")

        location_rows = list(db.session.execute(
            select(Location)
            .where(Location.id.in_({source_location_id, destination_id}))
            .order_by(Location.id.asc())
            .with_for_update(of=Location)
            .execution_options(populate_existing=True)
        ).scalars())
        locations = {int(row.id): row for row in location_rows}
        source_location = locations.get(source_location_id)
        destination_location = locations.get(destination_id)
        if source_location is None:
            raise InventoryValidationError("The source location no longer exists. Refresh and try again.")
        if destination_location is None or not destination_location.is_active:
            raise InventoryValidationError("Destination location is no longer active.")
        if not source_location.is_active:
            raise InventoryValidationError("The source location is no longer active. Refresh and try again.")
        if source_location.location_kind == "WAREHOUSE_HOLDING":
            raise InventoryValidationError("Use the Holding Release/Transfer workflow to move protected Holding Area stock.")
        if destination_location.location_kind == LOCATION_KIND_AISLE:
            from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisle_locations import require_eligible_aisle
            require_eligible_aisle(destination_location, InventoryValidationError)
        elif destination_location.location_kind != LOCATION_KIND_PHYSICAL or not str(destination_location.rack or "").strip() or not str(destination_location.level or "").strip():
            raise InventoryValidationError("Select an active rack/shelf or approved storage aisle destination.")
        if source_location.warehouse_id is None or destination_location.warehouse_id is None:
            raise InventoryValidationError("Source and destination must belong to the same warehouse.")
        if int(source_location.warehouse_id) != int(destination_location.warehouse_id):
            raise InventoryValidationError("Direct 3D relocation is limited to locations inside the same warehouse.")
        if expected_warehouse_id is not None:
            try:
                expected_warehouse = int(expected_warehouse_id)
            except (TypeError, ValueError):
                raise InventoryValidationError("Selected warehouse is invalid. Refresh and try again.") from None
            if int(source_location.warehouse_id) != expected_warehouse:
                raise InventoryValidationError("The selected stock no longer belongs to the active 3D warehouse. Refresh and try again.")

        # Occupancy is not a relocation restriction: a Location may hold many
        # different Item/Batch/receipt positions. Keep the unique same-receipt
        # (receipt_id, location_id) contract by merging compatible position qty
        # when this precise Inventory receipt already has a destination row.
        destination_same_receipt = next(
            (row for row in allocations if int(row.id) != allocation_id and int(row.location_id) == destination_id),
            None,
        )

        balances = inventory_location_balance_subquery("inventory_3d_relocation_balance")
        balance = db.session.execute(
            select(
                balances.c.remaining_qty, balances.c.unavailable_shelf_qty,
                balances.c.direct_allocated_qty,
                balances.c.booking_allocated_qty,
                balances.c.on_hold_qty,
                balances.c.warehouse_held_qty,
            ).where(balances.c.allocation_id == allocation_id)
        ).one_or_none()
        if balance is None or int(balance.remaining_qty or 0) <= 0:
            raise InventoryValidationError("Stock availability changed. Refresh and try again.")
        source_on_hand = int(balance.remaining_qty or 0)
        if moved_qty > source_on_hand - int(balance.unavailable_shelf_qty) and balance.unavailable_shelf_qty:
            raise InventoryValidationError("Expired goods, damage and samples must stay at their recorded location.")
        if moved_qty > source_on_hand:
            raise InventoryValidationError(
                f"Relocation Quantity exceeds the current physical source quantity ({source_on_hand:,}). Refresh and try again."
            )
        allocated_qty = int(balance.booking_allocated_qty or 0)
        on_hold_qty = int(balance.on_hold_qty or 0)
        warehouse_held_qty = int(balance.warehouse_held_qty or 0)
        if allocated_qty + on_hold_qty + warehouse_held_qty + int(balance.direct_allocated_qty or 0) > source_on_hand:
            raise InventoryValidationError(
                "Current reservations exceed physical stock at this location. "
                "Relocation has been stopped to protect Booking and Hold lineage."
            )

        before_balance = load_current_receipt_balances([int(receipt.id)]).get(int(receipt.id), {})
        before_total = int(before_balance.get("remaining_qty", 0) or 0)
        destination_before = 0
        if destination_same_receipt is not None:
            destination_before = int(db.session.execute(
                select(balances.c.remaining_qty).where(balances.c.allocation_id == int(destination_same_receipt.id))
            ).scalar_one_or_none() or 0)
        now = utcnow()
        source_label = source_location.display_name
        destination_label = destination_location.display_name

        internal_activity = None
        target_allocation = source_allocation
        from ..damage_samples.models import ShelfPosition
        # Even a fully delivered sample can be reversed to its original shelf.
        full_position_move = (moved_qty == source_on_hand and destination_same_receipt is None
            and not db.session.scalar(select(ShelfPosition.id).where(
                ShelfPosition.position_id==allocation_id).limit(1)))
        if full_position_move:
            # Destination might contain other Items/Batches. Keep the existing
            # BIGINT allocation id so active reservation links remain canonical.
            try:
                relabel_active_position_reservations(source=source_allocation, destination_location_id=destination_id)
            except PositionReservationError as exc:
                raise InventoryValidationError(str(exc)) from exc
            source_allocation.location_id = destination_id
            source_allocation.updated_at = now
        else:
            # Partial move or compatible same-receipt merge. Keep the source
            # allocation for remaining stock and historic transfer/return links.
            # Different receipts/batches at the destination are never merged.
            if destination_same_receipt is None:
                destination_same_receipt = InventoryReceiptLocation(
                    receipt_id=int(receipt.id), location_id=destination_id, quantity=0,
                    created_at=now, updated_at=now,
                )
                db.session.add(destination_same_receipt)
                db.session.flush()
            target_allocation = destination_same_receipt
            try:
                move_active_position_reservations(
                    source=source_allocation, destination=destination_same_receipt,
                    move_qty=moved_qty, source_on_hand=source_on_hand-int(balance.unavailable_shelf_qty),
                )
            except PositionReservationError as exc:
                raise InventoryValidationError(str(exc)) from exc
            if int(source_allocation.quantity) < moved_qty:
                # A returned/released destination may have zero historical allocation.
                # Move its actual current stock through the same canonical ledger,
                # rather than making the immutable receipt allocation negative.
                from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import post_internal_movement
                target_allocation, internal_activity = post_internal_movement(
                    source=source_allocation, destination=destination_location, quantity=moved_qty,
                    actor_id=actor_id, reason=normalized_reason,
                    metadata={"movement_type": "RELOCATION", "relocation_request_id": retry_id,
                              "relocation_fingerprint": fingerprint})
            else:
                source_allocation.quantity = int(source_allocation.quantity) - moved_qty
                destination_same_receipt.quantity = int(destination_same_receipt.quantity) + moved_qty
            source_allocation.updated_at = now
            destination_same_receipt.updated_at = now
        receipt.updated_by = actor_id
        receipt.updated_at = now
        db.session.flush()

        after_balance = load_current_receipt_balances([int(receipt.id)]).get(int(receipt.id), {})
        after_total = int(after_balance.get("remaining_qty", 0) or 0)
        if after_total != before_total:
            raise InventoryValidationError("Relocation safety check failed because total On Hand changed. No changes were saved.")
        for key in ("booking_allocated_qty", "on_hold_qty", "warehouse_held_qty", "direct_allocated_qty"):
            if int(after_balance.get(key, 0) or 0) != int(before_balance.get(key, 0) or 0):
                raise InventoryValidationError("Relocation safety check failed because reserved quantities changed. No changes were saved.")
        # Verify physical conservation at the EXACT positions, not just Item totals.
        after_positions = list(db.session.execute(
            select(balances.c.allocation_id, balances.c.remaining_qty, balances.c.unavailable_shelf_qty,
                   balances.c.direct_allocated_qty,
                balances.c.booking_allocated_qty, balances.c.on_hold_qty, balances.c.warehouse_held_qty, balances.c.direct_allocated_qty)
            .where(balances.c.allocation_id.in_({allocation_id, int(target_allocation.id)}))
        ))
        position_by_id = {int(row.allocation_id): row for row in after_positions}
        actual_source = 0 if full_position_move else int(position_by_id[allocation_id].remaining_qty or 0)
        actual_target = int(position_by_id[int(target_allocation.id)].remaining_qty or 0)
        if actual_source != source_on_hand - moved_qty or actual_target != destination_before + moved_qty:
            raise InventoryValidationError("Relocation safety check failed for source/destination quantities. No changes were saved.")
        for row in after_positions:
            if int(row.unavailable_shelf_qty)+sum(int(getattr(row, key) or 0) for key in ("booking_allocated_qty", "on_hold_qty", "warehouse_held_qty", "direct_allocated_qty")) > int(row.remaining_qty or 0):
                raise InventoryValidationError("Relocation safety check failed for reservation lineage. No changes were saved.")

        activity = internal_activity or record_stock_activity(
            receipt=receipt,
            activity_type="RELOCATION",
            reason=normalized_reason,
            actor_id=actor_id,
            old_quantity=moved_qty,
            new_quantity=moved_qty,
            # Internal relocation is stock-neutral at the company ledger level.
            # Migration 0071 permits only ONE external direction per activity.
            # Preserve one event and its BIGINT From/To lineage; Movement History
            # projects the moved quantity on both location legs from metadata.
            quantity_in=None,
            quantity_out=None,
            from_location_id=source_location_id,
            to_location_id=destination_id,
            metadata={
                "movement_type": "RELOCATION",
                "relocation_request_id": retry_id,
                "relocation_fingerprint": fingerprint,
                "destination_inventory_allocation_id": int(target_allocation.id),
                "source_physical_before": source_on_hand,
                "source_physical_after": actual_source,
                "destination_physical_before": destination_before,
                "destination_physical_after": actual_target,
                "quantity": moved_qty,
                "inventory_allocation_id": allocation_id,
                "inventory_receipt_id": int(receipt.id),
                "item_id": int(receipt.item_id),
                "item_code": receipt.item.item_code,
                "item_name": receipt.item.item_name,
                "batch": receipt.batch,
                "from_location_id": source_location_id,
                "from_location": source_label,
                "to_location_id": destination_id,
                "to_location": destination_label,
                "warehouse_id": int(source_location.warehouse_id),
                "purchase_order_id": int(receipt.purchase_order_id) if receipt.purchase_order_id is not None else None,
            },
        )
        add_audit_event(
            module="inventory",
            action="inventory_stock_relocated",
            summary=(
                f"{moved_qty:,} pcs of {receipt.item.item_code} / Batch {receipt.batch} "
                f"relocated from {source_label} to {destination_label}."
            ),
            entity_type="inventory_receipt",
            entity_id=int(receipt.id),
            reference=receipt.inventory_ref,
            metadata={
                "inventory_allocation_id": allocation_id,
                "item_id": int(receipt.item_id),
                "batch": receipt.batch,
                "quantity": moved_qty,
                "from_location_id": source_location_id,
                "to_location_id": destination_id,
                "stock_activity_ref": activity.activity_ref,
                "reason": normalized_reason,
            },
            actor_id=actor_id,
        )
        result = {
            "inventory_allocation_id": allocation_id,
            "destination_inventory_allocation_id": int(target_allocation.id),
            "source_remaining_qty": actual_source,
            "destination_current_qty": actual_target,
            "request_id": retry_id,
            "replayed": False,
            "inventory_receipt_id": int(receipt.id),
            "inventory_ref": receipt.inventory_ref,
            "item_id": int(receipt.item_id),
            "item_code": receipt.item.item_code,
            "item_name": receipt.item.item_name,
            "batch": receipt.batch,
            "quantity": moved_qty,
            "source_location_id": source_location_id,
            "source_location": source_label,
            "destination_location_id": destination_id,
            "destination_location": destination_label,
            "warehouse_id": int(source_location.warehouse_id),
            "purchase_order_id": int(receipt.purchase_order_id) if receipt.purchase_order_id is not None else None,
            "activity_ref": activity.activity_ref,
        }
        # Assign a new JSON object so SQLAlchemy persists the retry receipt.
        # Canonical physical lineage remains in existing BIGINT FK columns.
        activity.activity_metadata = {**(activity.activity_metadata or {}), "relocation_result": result}
        db.session.commit()
        return result
    except DBAPIError as exc:
        db.session.rollback()
        # A CHECK/FK violation is not a concurrency conflict. Keep the original
        # database protections and log only safe SQLSTATE/constraint identifiers.
        raise InventoryValidationError(relocation_database_message(exc)) from None
    except InventoryValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        raise


def create_receipt(
    *,
    actor_id: int | None,
    item_id,
    allocations: Iterable[dict],
    batch,
    received_qty,
    mfg_date,
    exp_date,
    flavour_id=None,
) -> InventoryReceipt:
    try:
        receipt, _ = create_receipt_in_transaction(
            flavour_id=flavour_id,
            actor_id=actor_id,
            item_id=item_id,
            allocations=allocations,
            batch=batch,
            received_qty=received_qty,
            mfg_date=mfg_date,
            exp_date=exp_date,
        )
        db.session.commit()
        return receipt
    except IntegrityError:
        db.session.rollback()
        raise InventoryValidationError("The Inventory receipt could not be saved because database validation failed.") from None
    except Exception:
        db.session.rollback()
        raise



def purchase_physical_placement_totals(inventory_receipt_ids: Iterable[int]) -> dict[int, int]:
    """Count ONLY canonical Unallocated -> physical placement activities.

    Stock consumed by Transfer/Delivery is intentionally NOT physical placement.
    Uses BIGINT inventory_receipt_id and typed Location FKs, never labels/batch
    text or guesses from aggregate current stock.
    """
    from sqlalchemy.orm import aliased
    ids = sorted({int(i) for i in inventory_receipt_ids if i is not None and int(i) > 0})
    if not ids:
        return {}
    source = aliased(Location)
    destination = aliased(Location)
    rows = db.session.execute(
        select(StockActivity.inventory_receipt_id,
               func.coalesce(func.sum(StockActivity.quantity_out), 0))
        .join(source, source.id == StockActivity.from_location_id)
        .join(destination, destination.id == StockActivity.to_location_id)
        .where(StockActivity.inventory_receipt_id.in_(ids),
               StockActivity.activity_type == "ALLOCATION_PLACEMENT",
               source.location_kind == LOCATION_KIND_UNALLOCATED,
               destination.location_kind.in_((LOCATION_KIND_PHYSICAL, LOCATION_KIND_AISLE)),
               source.warehouse_id == destination.warehouse_id,
               StockActivity.quantity_out > 0)
        .group_by(StockActivity.inventory_receipt_id)
    ).all()
    return {int(receipt_id): int(qty) for receipt_id, qty in rows}


def _refresh_inbound_allocation_status(inbound: InboundReceipt) -> str:
    good_lines=[line for line in (inbound.lines or []) if int(line.good_qty or 0)>0 and line.inventory_reset_run_id is None and line.admin_removal_run_id is None]
    if not good_lines:
        inbound.status=INBOUND_ALLOCATED; inbound.updated_at=utcnow(); return inbound.status
    if inbound.source_type == INBOUND_SOURCE_PURCHASE:
        batches=[batch for line in good_lines for batch in (line.batches or [])]
        receipt_ids=[int(batch.inventory_receipt_id) for batch in batches if batch.inventory_receipt_id is not None]
        original=sum(int(line.good_qty or 0) for line in good_lines)
        placed=sum(purchase_physical_placement_totals(receipt_ids).values())
        # Disappearance from Unallocated can also be due to Delivery/Transfer:
        # only linked PLACEMENT movements may complete physical placement.
        if original<=0 or not receipt_ids:
            inbound.status=INBOUND_AWAITING_ALLOCATION
        elif placed>=original:
            inbound.status=INBOUND_ALLOCATED
        elif placed>0:
            inbound.status=INBOUND_PARTIALLY_ALLOCATED
        else:
            inbound.status=INBOUND_AWAITING_ALLOCATION
        inbound.updated_at=utcnow(); return inbound.status
    complete=0; started=0
    for line in good_lines:
        batches=list(line.batches or []); batch_total=sum(int(batch.quantity or 0) for batch in batches); allocated_total=sum(int(batch.quantity or 0) for batch in batches if batch.inventory_receipt_id is not None)
        if batches or allocated_total: started+=1
        if batches and batch_total==int(line.good_qty) and allocated_total==int(line.good_qty): complete+=1
    inbound.status=INBOUND_ALLOCATED if complete==len(good_lines) else INBOUND_PARTIALLY_ALLOCATED if (started or complete) else INBOUND_AWAITING_ALLOCATION
    inbound.updated_at=utcnow(); return inbound.status

def _refresh_direct_inbound_status(inbound: InboundReceipt) -> str:
    return _refresh_inbound_allocation_status(inbound)


def _purchase_notification_context(inbound: InboundReceipt) -> tuple[tuple[tuple[int, int, str], ...], str]:
    """Resolve requester -> owned PO deep-link targets from canonical purchase lineage.

    A requester notification must never deep-link to Inventory merely because the
    warehouse allocation produced Inventory rows.  The requester is routed to one
    of their own canonical Purchase Orders; Procurement shipment users are routed
    separately to the Shipment timeline.
    """
    if inbound.source_type != INBOUND_SOURCE_PURCHASE:
        return (), ""
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
    po_ids: set[int] = set()
    if inbound.purchase_order_id is not None:
        po_ids.add(int(inbound.purchase_order_id))
    if inbound.shipment_id is not None:
        from SIERRA_HEALTHCARE.app.modules.shipments.models import ShipmentLine
        po_ids.update(int(value) for value in db.session.execute(
            select(ShipmentLine.purchase_order_id).where(ShipmentLine.shipment_id == int(inbound.shipment_id))
        ).scalars() if value is not None)
    if not po_ids:
        return (), ""
    pos = list(db.session.execute(
        select(PurchaseOrder).where(PurchaseOrder.id.in_(tuple(sorted(po_ids)))).order_by(PurchaseOrder.id)
    ).scalars())
    requester_target_by_user: dict[int, tuple[int, int, str]] = {}
    for po in pos:
        if po.requester_id is None:
            continue
        uid = int(po.requester_id)
        requester_target_by_user.setdefault(uid, (uid, int(po.id), po.po_ref))
    return tuple(requester_target_by_user[key] for key in sorted(requester_target_by_user)), ", ".join(po.po_ref for po in pos)


def create_direct_physical_receipt(
    *,
    actor_id: int | None,
    item_id,
    received_qty,
    good_qty,
    damage_qty=0,
    missing_qty=0,
    damage_remarks=None,
) -> tuple[InboundReceipt, WarehouseDamageReport | None]:
    """Stage 1 Direct receipt: physical quantities only, no Batch/MFG/EXP/Location.

    Good Quantity is represented by the normalized InboundReceiptLine and becomes
    eligible for the shared Pending Allocation workflow. Damage is recorded in
    the existing Damage Reports table and never enters Inventory.
    """
    total = _parse_integer_quantity(received_qty, "Received Quantity")
    good = _parse_nonnegative_integer_quantity(good_qty, "Good Quantity")
    damage = _parse_nonnegative_integer_quantity(0 if str(damage_qty or "").strip() == "" else damage_qty, "Damage Quantity")
    missing = _parse_nonnegative_integer_quantity(0 if str(missing_qty or "").strip() == "" else missing_qty, "Missing Quantity")
    remaining = total - good - damage - missing
    if remaining != 0:
        raise InventoryValidationError(
            f"Expected / Received Quantity must equal Good Quantity plus Damage Quantity plus Missing Quantity. Remaining is {remaining:,}."
        )
    remarks = str(damage_remarks or "").strip() or None
    if damage > 0 and not remarks:
        raise InventoryValidationError("Damage Reason is required when Damage Quantity is greater than zero.")
    if damage == 0:
        remarks = None

    item = _get_item(item_id, require_active=True)
    try:
        inbound = InboundReceipt(
            receipt_ref=next_serial_reference("DRC", pad=6),
            source_type=INBOUND_SOURCE_DIRECT,
            purchase_order_id=None,
            shipment_id=None,
            dispatch_id=None,
            status=INBOUND_AWAITING_ALLOCATION if good > 0 else INBOUND_ALLOCATED,
            created_by=actor_id,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        db.session.add(inbound)
        db.session.flush()

        line = InboundReceiptLine(
            inbound_receipt_id=inbound.id,
            item_id=item.id,
            shipment_line_id=None,
            warehouse_receipt_id=None,
            received_qty=total,
            good_qty=good,
            damage_qty=damage,
            missing_qty=missing,
            damage_remarks=remarks,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        db.session.add(line)
        db.session.flush()

        damage_report = None
        if damage > 0:
            damage_report = WarehouseDamageReport(
                damage_ref=next_serial_reference("DMG", pad=6),
                purchase_order_id=None,
                dispatch_id=None,
                shipment_id=None,
                warehouse_receipt_id=None,
                inbound_receipt_line_id=line.id,
                item_id=item.id,
                damage_qty=damage,
                remarks=remarks,
                reported_by=actor_id,
                reported_at=utcnow(),
                created_at=utcnow(),
            )
            db.session.add(damage_report)
            db.session.flush()
            add_audit_event(
                module="damage_reports",
                action="direct_damage_report_created",
                summary=f"Damage Report {damage_report.damage_ref} recorded {damage:,} damaged units for Direct Receipt {inbound.receipt_ref}.",
                entity_type="warehouse_damage_report",
                entity_id=damage_report.id,
                reference=damage_report.damage_ref,
                metadata={
                    "source_type": INBOUND_SOURCE_DIRECT,
                    "inbound_receipt_id": inbound.id,
                    "inbound_receipt_line_id": line.id,
                    "direct_receipt_ref": inbound.receipt_ref,
                    "item_id": item.id,
                    "damage_qty": damage,
                    "remarks": remarks,
                },
                actor_id=actor_id,
            )

        shortage_report = None
        if missing > 0:
            shortage_report = WarehouseShortageReport(
                shortage_ref=next_serial_reference("SHR", pad=6),
                source_type=SHORTAGE_SOURCE_DIRECT,
                purchase_order_id=None,
                purchase_order_line_id=None,
                dispatch_id=None,
                shipment_id=None,
                shipment_line_id=None,
                warehouse_receipt_id=None,
                inbound_receipt_id=inbound.id,
                inbound_receipt_line_id=line.id,
                item_id=item.id,
                expected_qty=total,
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
                action="direct_shortage_report_created",
                summary=f"Shortage Report {shortage_report.shortage_ref} recorded {missing:,} missing units for Direct Receipt {inbound.receipt_ref}.",
                entity_type="warehouse_shortage_report",
                entity_id=shortage_report.id,
                reference=shortage_report.shortage_ref,
                metadata={
                    "source_type": SHORTAGE_SOURCE_DIRECT,
                    "inbound_receipt_id": inbound.id,
                    "inbound_receipt_line_id": line.id,
                    "direct_receipt_ref": inbound.receipt_ref,
                    "item_id": item.id,
                    "expected_qty": total,
                    "good_qty": good,
                    "damage_qty": damage,
                    "missing_qty": missing,
                },
                actor_id=actor_id,
            )

        add_audit_event(
            module="inventory",
            action="direct_physical_receipt_created",
            summary=(
                f"Direct receipt {inbound.receipt_ref} physically accounted {total:,} units of Item {item.item_code}: "
                f"{good:,} Good, {damage:,} damaged and {missing:,} missing. Batch and Location allocation remain pending for Good Quantity."
            ),
            entity_type="inbound_receipt",
            entity_id=inbound.id,
            reference=inbound.receipt_ref,
            metadata={
                "source_type": INBOUND_SOURCE_DIRECT,
                "item_id": item.id,
                "item_code": item.item_code,
                "received_qty": total,
                "good_qty": good,
                "damage_qty": damage,
                "missing_qty": missing,
                "damage_ref": damage_report.damage_ref if damage_report else None,
                "shortage_ref": shortage_report.shortage_ref if shortage_report else None,
                "batch_captured_at_physical_receipt": False,
                "location_captured_at_physical_receipt": False,
                "active_inventory_created": False,
            },
            actor_id=actor_id,
        )
        if good > 0:
            emit_permission_event(
                event_code="STOCK_PENDING_ALLOCATION", permission_key="pending_allocation", capability="edit",
                message=f"{good:,} pcs from Direct Receipt {inbound.receipt_ref} are pending warehouse allocation.",
                source_type="INVENTORY", source_id=line.id, target_action="PENDING_ALLOCATION",
                event_key=f"warehouse-pending-allocation:{line.id}", reference=inbound.receipt_ref,
            )
        db.session.commit()
        return inbound, damage_report
    except IntegrityError:
        db.session.rollback()
        raise InventoryValidationError("Direct physical receipt failed database validation. No receipt or stock was created.") from None
    except Exception:
        db.session.rollback()
        raise


def allocate_direct_batch(*, batch_id: int, actor_id: int | None, allocations: Iterable[dict], flavour_id=None) -> tuple[InboundReceiptBatch, InventoryReceipt]:
    """Stage 2 direct stock allocation. Inventory is created only here."""
    try:
        batch = db.session.execute(select(InboundReceiptBatch).where(InboundReceiptBatch.id == int(batch_id)).with_for_update()).scalar_one_or_none()
        if batch is None:
            raise InventoryValidationError("Direct receipt Batch was not found.")
        if batch.line.inventory_reset_run_id is not None or batch.line.admin_removal_run_id is not None:
            raise InventoryValidationError("This historical receipt was closed by an administrator Inventory Reset and cannot be allocated again.")
        inbound = batch.line.receipt
        if inbound.source_type != INBOUND_SOURCE_DIRECT:
            raise InventoryValidationError("Selected Batch is not a Direct Stock receipt.")
        if batch.inventory_receipt_id is not None:
            raise InventoryValidationError("This Direct receipt Batch has already been allocated.")
        receipt, normalized_allocations = create_receipt_in_transaction(
            actor_id=actor_id, item_id=batch.line.item_id, allocations=list(allocations or []), flavour_id=flavour_id,
            batch=batch.batch, received_qty=batch.quantity, mfg_date=batch.mfg_date, exp_date=batch.exp_date,
            inventory_ref=next_serial_reference("INT", pad=6), require_active_item=True,
        )
        batch.inventory_receipt_id = receipt.id; batch.updated_at = utcnow(); _refresh_direct_inbound_status(inbound)
        activity = record_stock_activity(
            receipt=receipt, activity_type="RECEIVED", reason=f"Direct allocation {inbound.receipt_ref}", actor_id=actor_id,
            old_quantity=0, new_quantity=int(batch.quantity),
            metadata={"direct_receipt_ref": inbound.receipt_ref, "inbound_batch_id": batch.id,
                      "allocations": _allocation_metadata(normalized_allocations)},
        )
        db.session.flush()
        add_audit_event(
            module="inventory", action="direct_receipt_batch_allocated",
            summary=f"Direct receipt {inbound.receipt_ref} Batch {batch.batch} allocated into active Inventory {receipt.inventory_ref}.",
            entity_type="inbound_receipt_batch", entity_id=batch.id, reference=inbound.receipt_ref,
            metadata={"inventory_receipt_id": receipt.id, "inventory_ref": receipt.inventory_ref,
                      "quantity": int(batch.quantity), "stock_activity_ref": activity.activity_ref}, actor_id=actor_id,
        )
        db.session.commit()
        return batch, receipt
    except IntegrityError:
        db.session.rollback()
        raise InventoryValidationError("Direct allocation failed database validation. No Inventory changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise



def unallocated_placement_state_for_batches(batch_ids: Iterable[int], *, operational: bool = False) -> dict[int, dict]:
    """Current physical Unallocated on-hand by exact received Batch.

    Booking and Hold are reservations, not physical outbound movements. They
    never reduce placeable stock; confirmed Transfer Out/Return does.
    """
    ids=[int(v) for v in batch_ids or [] if int(v)>0]
    if not ids:
        return {}
    balances=(operational_location_balance_subquery if operational else inventory_location_balance_subquery)("pending_purchase_unallocated_state")
    stmt=(
        select(
            InboundReceiptBatch.id.label("batch_id"),
            InboundReceiptBatch.inventory_receipt_id.label("inventory_receipt_id"),
            InventoryReceiptLocation.id.label("source_allocation_id"),
            Location.warehouse_id.label("warehouse_id"),
            func.coalesce(balances.c.remaining_qty,0).label("on_hand_qty"),
            func.coalesce(balances.c.available_qty,0).label("available_qty"),
            func.coalesce(balances.c.remaining_qty,0).label("placeable_qty"),
            func.coalesce(balances.c.allocated_qty,0).label("committed_qty"),
        )
        .select_from(InboundReceiptBatch)
        .join(balances, balances.c.receipt_id==InboundReceiptBatch.inventory_receipt_id)
        .join(InventoryReceiptLocation, InventoryReceiptLocation.id==balances.c.allocation_id)
        .join(Location, Location.id==balances.c.location_id)
        .outerjoin(InventoryStockRemoval, InventoryStockRemoval.inventory_receipt_id==InboundReceiptBatch.inventory_receipt_id)
        .where(InboundReceiptBatch.id.in_(ids), Location.location_kind==LOCATION_KIND_UNALLOCATED,
               InventoryStockRemoval.id.is_(None))
    )
    return {
        int(r.batch_id): {
            "inventory_receipt_id": int(r.inventory_receipt_id),
            "source_allocation_id": int(r.source_allocation_id),
            "warehouse_id": int(r.warehouse_id),
            "on_hand_qty": int(r.on_hand_qty or 0),
            "available_qty": int(r.available_qty or 0),
            "placeable_qty": int(r.placeable_qty or 0),
            "committed_qty": int(r.committed_qty or 0),
        } for r in db.session.execute(stmt)
    }


def _place_purchase_batches_from_unallocated(*, inbound: InboundReceipt, line: InboundReceiptLine, actor_id: int | None, raw_rows: list[dict], commit: bool = True, placement_token: str | None = None) -> list[InventoryReceipt]:
    existing_batches=list(db.session.execute(
        select(InboundReceiptBatch).where(InboundReceiptBatch.inbound_receipt_line_id==line.id).order_by(InboundReceiptBatch.id).with_for_update()
    ).scalars())
    if not existing_batches or any(batch.inventory_receipt_id is None for batch in existing_batches):
        raise InventoryValidationError("Purchase receipt Inventory lineage is incomplete. Refresh and retry.")
    by_id={int(b.id):b for b in existing_batches}
    states=unallocated_placement_state_for_batches(by_id)
    submitted={}
    seen_batch_ids=set()
    for idx,row in enumerate(raw_rows,start=1):
        if not isinstance(row,dict):
            raise InventoryValidationError(f"Batch row {idx} is invalid.")
        try: bid=int(row.get("batch_id"))
        except (TypeError,ValueError): raise InventoryValidationError(f"Batch row {idx} has an invalid Batch reference.") from None
        if bid not in by_id: raise InventoryValidationError(f"Batch row {idx} does not belong to this receipt line.")
        if bid in seen_batch_ids: raise InventoryValidationError("The same Batch cannot be submitted twice.")
        seen_batch_ids.add(bid)
        placements = row.get("allocations")
        if not isinstance(placements, list):
            raise InventoryValidationError(f"Batch row {idx} allocations must be a list.")
        if placements:
            submitted[bid]=placements
    # Partial physical placement is valid: omitted batches remain Unallocated.
    # Only process batches with submitted destination allocations.
    if not submitted:
        raise InventoryValidationError("Select at least one Batch and physical Location to allocate.")
    touched=[]
    for bid in sorted(submitted):
        batch=by_id[bid]; state=states.get(bid)
        if state is None: raise InventoryValidationError("No Unallocated stock remains for the selected Batch.")
        source_id=int(state["source_allocation_id"]); warehouse_id=int(state["warehouse_id"])
        source=db.session.execute(select(InventoryReceiptLocation).where(InventoryReceiptLocation.id==source_id).with_for_update()).scalar_one()
        # Re-read canonical balance after locking the source row.
        balances=inventory_location_balance_subquery(f"place_revalidate_{bid}")
        current=db.session.execute(select(balances.c.remaining_qty,balances.c.available_qty,balances.c.allocated_qty).where(balances.c.allocation_id==source_id)).one_or_none()
        if current is None: raise InventoryValidationError("Unallocated stock source no longer exists. Refresh and retry.")
        on_hand=int(current.remaining_qty or 0); committed=int(current.allocated_qty or 0)
        # Physical placement is a stock-position movement, not a new Booking.
        # Reservation/hold quantities MUST move with the stock and do not limit
        # the physical on-hand quantity that can be placed.
        placeable=on_hand
        if placeable<=0:
            raise InventoryValidationError("No physical stock remains at the Warehouse Unallocated location.")
        allocation_rows=submitted[bid]
        if not allocation_rows:
            raise InventoryValidationError("Choose at least one physical Location and a positive Placement Quantity.")
        requested_total=sum(_parse_integer_quantity(r.get("quantity"),"Placement Quantity") for r in allocation_rows)
        if requested_total>placeable:
            raise InventoryValidationError(f"Only {placeable:,} physical units remain at the Warehouse Unallocated location.")
        normalized=normalize_allocations(allocation_rows,received_qty=requested_total)
        for alloc in normalized:
            if alloc.location.location_kind not in (LOCATION_KIND_PHYSICAL, LOCATION_KIND_AISLE):
                raise InventoryValidationError("Pending Placement destinations must be physical Locations.")
            if int(alloc.location.warehouse_id or 0) != warehouse_id:
                raise InventoryValidationError("Pending Placement must stay within the Warehouse that physically received the stock.")
        receipt=db.session.execute(select(InventoryReceipt).where(InventoryReceipt.id==int(batch.inventory_receipt_id)).with_for_update()).scalar_one()
        if int(source.quantity or 0) < requested_total:
            raise InventoryValidationError("Unallocated physical stock is inconsistent. Placement was not saved.")
        # Batch-load/lock destinations in canonical ID order to avoid a lookup
        # query per shelf and reduce lock-order deadlocks under concurrency.
        destination_ids=tuple(sorted(int(alloc.location.id) for alloc in normalized))
        dest_by_location={int(r.location_id):r for r in db.session.execute(
            select(InventoryReceiptLocation)
            .where(InventoryReceiptLocation.receipt_id==receipt.id,
                   InventoryReceiptLocation.location_id.in_(destination_ids))
            .order_by(InventoryReceiptLocation.location_id)
            .with_for_update()
        ).scalars()}
        # Create missing destinations and lock both reservation families ONCE
        # for all selected positions, rather than one query per destination.
        for alloc in normalized:
            loc_id = int(alloc.location.id)
            if loc_id not in dest_by_location:
                destination = InventoryReceiptLocation(receipt_id=receipt.id, location_id=loc_id, quantity=0)
                db.session.add(destination)
                dest_by_location[loc_id] = destination
        db.session.flush()
        locked_reservations = locked_active_position_reservations(
            [source_id, *(int(row.id) for row in dest_by_location.values())]
        )
        for alloc in normalized:
            destination=dest_by_location[int(alloc.location.id)]
            physical_before_move = on_hand
            # Repoint/split linked active reservations in this SAME transaction.
            # This is not a new commercial Booking or Hold event.
            try:
                followed = move_active_position_reservations(
                    source=source, destination=destination,
                    move_qty=int(alloc.quantity), source_on_hand=on_hand,
                    locked_rows=locked_reservations,
                )
            except PositionReservationError as exc:
                raise InventoryValidationError(str(exc)) from exc
            destination.quantity=int(destination.quantity or 0)+int(alloc.quantity)
            destination.updated_at=utcnow()
            on_hand -= int(alloc.quantity)
            record_stock_activity(
                receipt=receipt,activity_type="ALLOCATION_PLACEMENT",reason=f"Pending placement {inbound.receipt_ref}",actor_id=actor_id,
                old_quantity=physical_before_move,new_quantity=physical_before_move,quantity_out=int(alloc.quantity),
                from_location_id=source.location_id,to_location_id=alloc.location.id,
                metadata={"inbound_receipt_id":inbound.id,"inbound_receipt_line_id":line.id,"inbound_batch_id":batch.id,"warehouse_receipt_id":batch.warehouse_receipt_id,"quantity":int(alloc.quantity),"source_location_id":source.location_id,"destination_location_id":alloc.location.id,"source_commitments_before_placement":committed,"booked_qty_followed":followed["booked"],"on_hold_qty_followed":followed["on_hold"],"placement_token":placement_token},
            )
        source.quantity=int(source.quantity)-requested_total
        source.updated_at=utcnow()
        touched.append(receipt)
    previous_inbound_status=inbound.status
    _refresh_inbound_allocation_status(inbound)
    if inbound.status == INBOUND_ALLOCATED and previous_inbound_status != INBOUND_ALLOCATED:
        emit_permission_event(
            event_code="WAREHOUSE_ALLOCATION_COMPLETED", permission_key="pending_allocation", capability="view",
            message=f"Stock placement work for {inbound.receipt_ref} is complete; no unallocated stock remains pending physical placement.",
            source_type="INVENTORY", source_id=int(line.id), target_action="PENDING_ALLOCATION",
            event_key=f"warehouse-allocation-completed:{inbound.id}", reference=inbound.receipt_ref,
        )
    add_audit_event(module="inventory",action="pending_placement_completed",summary=f"Inbound receipt {inbound.receipt_ref} moved physical Good stock from Unallocated to physical Location(s), retaining active reservations.",entity_type="inbound_receipt_line",entity_id=line.id,reference=inbound.receipt_ref,metadata={"batch_count":len(touched),"placed_receipt_ids":[int(r.id) for r in touched]},actor_id=actor_id)
    if commit:
        db.session.commit()
    else:
        db.session.flush()
    return touched

def allocate_inbound_line(
    *,
    line_id: int,
    actor_id: int | None,
    batches: Iterable[dict],
    free_locations_only: bool = False,
    placement_token: str | None = None,
) -> tuple[InboundReceiptLine, list[InventoryReceipt]]:
    """Define/validate Batches and allocate one received Good line atomically.

    New Purchase and Direct physical receipts arrive here without lot data.
    Legacy Direct receipts may already have normalized batches; those identities
    remain read-only and only their Location allocations are collected here.
    """
    raw_rows = list(batches or [])
    if not raw_rows:
        raise InventoryValidationError("At least one Batch is required for allocation.")

    try:
        line = db.session.execute(
            select(InboundReceiptLine).where(InboundReceiptLine.id == int(line_id)).with_for_update()
        ).scalar_one_or_none()
        if line is None:
            raise InventoryValidationError("Pending Allocation line was not found.")
        if line.inventory_reset_run_id is not None or line.admin_removal_run_id is not None:
            raise InventoryValidationError("This historical receipt was closed by an administrator Inventory Reset and cannot be allocated again.")
        if int(line.good_qty or 0) <= 0:
            raise InventoryValidationError("This receipt line has no Good Quantity requiring allocation.")
        inbound = db.session.execute(
            select(InboundReceipt).where(InboundReceipt.id == line.inbound_receipt_id).with_for_update()
        ).scalar_one()

        if inbound.source_type == INBOUND_SOURCE_PURCHASE:
            from SIERRA_HEALTHCARE.app.modules.shipments.models import SHIPMENT_RECEIVED_WAREHOUSE, Shipment
            if inbound.incoming_handover_id is not None:
                from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.intercompany import validate_incoming_inventory_line
                validate_incoming_inventory_line(inbound, line)
            elif inbound.shipment_id is None:
                # A local Factory receipt already entered the canonical stock
                # ledger without an international Shipment. Validate its actual
                # PO-line/receipt/item lineage, then use the same placement flow.
                from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderLine, PurchaseOrderDispatch, PurchaseOrderDispatchLine
                from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
                direct_source = and_(WarehouseReceipt.dispatch_id.is_(None),
                    WarehouseReceipt.dispatch_line_id.is_(None), InventoryReceipt.dispatch_id.is_(None),
                    inbound.dispatch_id is None)
                dispatched_source = and_(
                    PurchaseOrderDispatchLine.id == WarehouseReceipt.dispatch_line_id,
                    PurchaseOrderDispatchLine.dispatch_id == WarehouseReceipt.dispatch_id,
                    PurchaseOrderDispatchLine.purchase_order_id == inbound.purchase_order_id,
                    PurchaseOrderDispatchLine.purchase_order_line_id == line.purchase_order_line_id,
                    PurchaseOrderDispatchLine.item_id == line.item_id,
                    PurchaseOrderDispatch.id == WarehouseReceipt.dispatch_id,
                    or_(PurchaseOrderDispatch.purchase_order_id.is_(None),
                        PurchaseOrderDispatch.purchase_order_id == inbound.purchase_order_id),
                    PurchaseOrderDispatch.transport_mode == "LOCAL",
                    InventoryReceipt.dispatch_id == WarehouseReceipt.dispatch_id,
                    True if inbound.dispatch_id is None else WarehouseReceipt.dispatch_id == inbound.dispatch_id,
                )
                local_source = db.session.execute(
                    select(WarehouseReceipt.id)
                    .join(PurchaseOrderLine, PurchaseOrderLine.id == WarehouseReceipt.purchase_order_line_id)
                    .join(InventoryReceipt, InventoryReceipt.id == WarehouseReceipt.inventory_receipt_id)
                    .outerjoin(PurchaseOrderDispatchLine, PurchaseOrderDispatchLine.id == WarehouseReceipt.dispatch_line_id)
                    .outerjoin(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
                    .where(
                        WarehouseReceipt.id == line.warehouse_receipt_id,
                        WarehouseReceipt.purchase_order_id == inbound.purchase_order_id,
                        WarehouseReceipt.purchase_order_line_id == line.purchase_order_line_id,
                        WarehouseReceipt.shipment_id.is_(None),
                        WarehouseReceipt.shipment_line_id.is_(None), WarehouseReceipt.shipment_line_batch_id.is_(None),
                        PurchaseOrderLine.purchase_order_id == inbound.purchase_order_id,
                        PurchaseOrderLine.item_id == line.item_id,
                        InventoryReceipt.purchase_order_id == inbound.purchase_order_id,
                        InventoryReceipt.purchase_order_line_id == line.purchase_order_line_id,
                        InventoryReceipt.item_id == line.item_id,
                        InventoryReceipt.shipment_id.is_(None),
                        or_(direct_source, dispatched_source),
                    )
                ).scalar_one_or_none()
                if local_source is None or line.shipment_line_id is not None:
                    raise InventoryValidationError("Purchase receipt canonical Shipment or local PO-line linkage is missing.")
            else:
                purchase_shipment = db.session.execute(
                    select(Shipment).where(Shipment.id == inbound.shipment_id).with_for_update()
                ).scalar_one_or_none()
                if purchase_shipment is None or purchase_shipment.status != SHIPMENT_RECEIVED_WAREHOUSE:
                    raise InventoryValidationError(
                        "Purchase Good Quantity can be allocated only after all Shipment lines are physically received in Warehouse."
                    )

        existing_batches = list(db.session.execute(
            select(InboundReceiptBatch)
            .where(InboundReceiptBatch.inbound_receipt_line_id == line.id)
            .order_by(InboundReceiptBatch.id)
            .with_for_update()
        ).scalars())
        existing_by_id = {int(batch.id): batch for batch in existing_batches}
        existing_total = sum(int(batch.quantity or 0) for batch in existing_batches)

        if (inbound.source_type == INBOUND_SOURCE_PURCHASE and inbound.shipment_id is None
                and (not existing_batches or any(batch.inventory_receipt_id is None for batch in existing_batches))):
            raise InventoryValidationError("Local receipt Inventory lineage is incomplete. No stock was recreated.")

        # Purchase Good Qty now enters canonical Inventory immediately at the
        # Warehouse's protected Unallocated position. Pending Allocation therefore
        # moves the still-available source stock; it must never create a second lot.
        if inbound.source_type == INBOUND_SOURCE_PURCHASE and existing_batches and all(batch.inventory_receipt_id is not None for batch in existing_batches):
            if placement_token:
                from uuid import UUID
                try:
                    token = str(UUID(str(placement_token)))
                except (ValueError, TypeError, AttributeError):
                    raise InventoryValidationError("Invalid physical allocation request token.") from None
                receipt_ids = tuple(int(b.inventory_receipt_id) for b in existing_batches)
                saved_placements = list(db.session.execute(
                    select(StockActivity.inventory_receipt_id,
                           StockActivity.to_location_id, StockActivity.quantity_out)
                    .where(StockActivity.activity_type == "ALLOCATION_PLACEMENT",
                           StockActivity.inventory_receipt_id.in_(receipt_ids),
                           StockActivity.activity_metadata["placement_token"].astext == token)
                ))
                if saved_placements:
                    # The token must refer to exactly the same locations/qty.
                    # A user who edits a draft after an ambiguous network error
                    # must not receive a false success for a different movement.
                    original_by_receipt = {int(b.inventory_receipt_id): int(b.id) for b in existing_batches}
                    saved = sorted((original_by_receipt[int(rec_id)], int(loc_id), int(qty))
                                   for rec_id, loc_id, qty in saved_placements)
                    submitted = []
                    for row in raw_rows:
                        if not isinstance(row, dict):
                            raise InventoryValidationError("Placement retry payload is invalid.")
                        try:
                            submitted_batch_id = int(row.get("batch_id"))
                        except (ValueError, TypeError):
                            raise InventoryValidationError("Placement retry Batch identity is invalid.") from None
                        for destination in (row.get("allocations") or []):
                            try:
                                submitted.append((submitted_batch_id, int(destination["location_id"]),
                                                  _parse_integer_quantity(destination["quantity"], "Placement Quantity")))
                            except (KeyError, ValueError, TypeError):
                                raise InventoryValidationError("Placement retry destination is invalid.") from None
                    if sorted(submitted) != saved:
                        raise InventoryValidationError("This allocation request was already committed with different Location/Quantity values. Refresh the Pending Allocation page before submitting a new movement.")
                    setattr(line, "_placement_already_processed", True)
                    return line, []
            else:
                token = None
            return line, _place_purchase_batches_from_unallocated(inbound=inbound,line=line,actor_id=actor_id,raw_rows=raw_rows,placement_token=token)

        # Direct receipts use the older two-stage creation workflow. Keep
        # their stock creation once-only for a retried POST token as well.
        if inbound.source_type == INBOUND_SOURCE_DIRECT and placement_token:
            from uuid import UUID
            try:
                direct_token = str(UUID(str(placement_token)))
            except (ValueError, TypeError, AttributeError):
                raise InventoryValidationError("Invalid allocation request token.") from None
            already_saved = db.session.execute(
                select(StockActivity.id)
                .where(StockActivity.activity_type == "RECEIVED",
                       StockActivity.activity_metadata["inbound_receipt_line_id"].astext == str(line.id),
                       StockActivity.activity_metadata["placement_token"].astext == direct_token)
                .limit(1)
            ).scalar_one_or_none()
            if already_saved is not None:
                setattr(line, "_placement_already_processed", True)
                return line, []

        specs: list[dict] = []
        seen_existing: set[int] = set()
        new_total = 0
        for index, row in enumerate(raw_rows, start=1):
            if not isinstance(row, dict):
                raise InventoryValidationError(f"Batch row {index} is invalid.")
            batch_id = row.get("batch_id")
            allocations = list(row.get("allocations") or [])
            if batch_id not in (None, ""):
                try:
                    batch_pk = int(batch_id)
                except (TypeError, ValueError):
                    raise InventoryValidationError(f"Batch row {index} has an invalid Batch reference.") from None
                batch_obj = existing_by_id.get(batch_pk)
                if batch_obj is None:
                    raise InventoryValidationError(f"Batch row {index} does not belong to this receipt line.")
                if batch_pk in seen_existing:
                    raise InventoryValidationError("The same Batch cannot be submitted twice.")
                seen_existing.add(batch_pk)
                if batch_obj.inventory_receipt_id is not None:
                    # Already allocated batches are read-only history and do not
                    # need another allocation payload.
                    continue
                specs.append({"batch_obj": batch_obj, "allocations": allocations, "flavour_id":row.get("flavour_id")})
                continue

            qty = _parse_integer_quantity(row.get("quantity"), f"Batch {index} Quantity")
            lot = normalize_receipt_values(
                batch=row.get("batch"),
                received_qty=qty,
                mfg_date=row.get("mfg_date"),
                exp_date=row.get("exp_date"),
            )
            new_total += qty
            specs.append({
                "batch_obj": None, "flavour_id":row.get("flavour_id"),
                "lot": {**lot, "quantity": qty},
                "allocations": allocations,
            })

        unallocated_existing = [batch for batch in existing_batches if batch.inventory_receipt_id is None]
        missing_existing = [batch for batch in unallocated_existing if int(batch.id) not in seen_existing]
        if missing_existing:
            raise InventoryValidationError("Every unallocated existing Batch must have a Location allocation before final confirmation.")

        planned_total = existing_total + new_total
        good_qty = int(line.good_qty)
        if planned_total != good_qty:
            remaining = good_qty - planned_total
            raise InventoryValidationError(
                f"Total Batch Quantity must equal Good Quantity. Good Quantity is {good_qty:,}; "
                f"Batch total is {planned_total:,}; Remaining is {remaining:,}."
            )
        if not specs:
            raise InventoryValidationError("This receipt line is already fully allocated.")

        # If the user deliberately selected Free Locations Only, serialize on the
        # exact Location rows and revalidate canonical current stock before any
        # Inventory rows are created. This prevents a stale dropdown result from
        # silently allocating into a location that became occupied concurrently.
        if free_locations_only:
            selected_location_ids = sorted({
                int(row.get("location_id"))
                for spec in specs
                for row in (spec.get("allocations") or [])
                if str(row.get("location_id") or "").isdigit() and int(row.get("location_id")) > 0
            })
            if selected_location_ids:
                list(db.session.execute(
                    select(Location.id).where(Location.id.in_(selected_location_ids)).order_by(Location.id).with_for_update()
                ))
                balances = inventory_location_balance_subquery("pending_allocation_free_revalidate")
                removed_receipt = select(InventoryStockRemoval.inventory_receipt_id).where(InventoryStockRemoval.inventory_receipt_id == balances.c.receipt_id).exists()
                occupied_ids = {
                    int(location_id)
                    for location_id, qty in db.session.execute(
                        select(balances.c.location_id, func.sum(balances.c.remaining_qty))
                        .where(balances.c.location_id.in_(selected_location_ids), ~removed_receipt, balances.c.remaining_qty > 0)
                        .group_by(balances.c.location_id)
                        .having(func.sum(balances.c.remaining_qty) > 0)
                    )
                }
                if occupied_ids:
                    raise InventoryValidationError("A selected Free Location became occupied. Refresh the Location selector and choose another Free Location.")

        # Materialize any new normalized Batch rows only after all identity and
        # total validations have passed.
        for spec in specs:
            if spec["batch_obj"] is not None:
                continue
            lot = spec["lot"]
            batch_obj = InboundReceiptBatch(
                inbound_receipt_line_id=line.id,
                batch=lot["batch"],
                quantity=int(lot["quantity"]),
                mfg_date=lot["mfg_date"],
                exp_date=lot["exp_date"],
                warehouse_receipt_id=None,
                inventory_receipt_id=None,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            db.session.add(batch_obj)
            db.session.flush()
            spec["batch_obj"] = batch_obj

        shipment_line = line.shipment_line
        purchase_order_id = int(shipment_line.purchase_order_id) if shipment_line is not None else inbound.purchase_order_id
        shipment_id = inbound.shipment_id
        dispatch_id = inbound.dispatch_id
        sfda_status = SFDA_CLEARED
        if line.warehouse_receipt_id is not None:
            from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
            physical_sfda_receipt = db.session.execute(
                select(WarehouseReceipt).where(WarehouseReceipt.id == line.warehouse_receipt_id).with_for_update()
            ).scalar_one_or_none()
            if physical_sfda_receipt is None:
                raise InventoryValidationError("Warehouse Receipt lineage is invalid.")
            try:
                sfda_status = normalize_sfda_status(physical_sfda_receipt.sfda_status)
            except ValueError as exc:
                raise InventoryValidationError("Warehouse Receipt SFDA Status is invalid; Inventory allocation cannot continue.") from None
        inventory_receipts: list[InventoryReceipt] = []
        batch_audit_rows: list[dict] = []

        options = flavours.choices_for([line.item_id], active_only=False, lock=True)
        for spec in specs:
            batch_obj: InboundReceiptBatch = spec["batch_obj"]
            if batch_obj.inventory_receipt_id is not None:
                continue
            receipt, normalized_allocations = create_receipt_in_transaction(
                actor_id=actor_id,
                item_id=line.item_id,
                allocations=spec["allocations"], flavour_id=spec.get("flavour_id"), _flavour_choices=options,
                batch=batch_obj.batch,
                received_qty=int(batch_obj.quantity),
                mfg_date=batch_obj.mfg_date,
                exp_date=batch_obj.exp_date,
                purchase_order_id=purchase_order_id,
                shipment_id=shipment_id,
                dispatch_id=dispatch_id,
                inventory_ref=next_serial_reference("INT", pad=6),
                require_active_item=True,
                sfda_status=sfda_status,
            )
            receipt.warehouse_receipt_id = line.warehouse_receipt_id
            db.session.flush()
            batch_obj.inventory_receipt_id = receipt.id
            batch_obj.updated_at = utcnow()
            inventory_receipts.append(receipt)

            allocation_meta = _allocation_metadata(normalized_allocations)
            activity = record_stock_activity(
                receipt=receipt,
                activity_type="RECEIVED",
                reason=f"Pending allocation {inbound.receipt_ref}",
                actor_id=actor_id,
                old_quantity=0,
                new_quantity=int(batch_obj.quantity),
                metadata={
                    "inbound_receipt_id": inbound.id,
                    "inbound_receipt_ref": inbound.receipt_ref,
                    "inbound_receipt_line_id": line.id,
                    "placement_token": direct_token if inbound.source_type == INBOUND_SOURCE_DIRECT and placement_token else None,
                    "inbound_batch_id": batch_obj.id,
                    "warehouse_receipt_id": line.warehouse_receipt_id,
                    "purchase_order_id": purchase_order_id,
                    "shipment_id": shipment_id,
                    "dispatch_id": dispatch_id,
                    "batch": batch_obj.batch,
                    "sfda_status": sfda_status,
                    "allocations": allocation_meta,
                },
            )
            db.session.flush()
            batch_audit_rows.append({
                "inbound_batch_id": batch_obj.id, "flavour_id":receipt.flavour_id,
                "batch": batch_obj.batch,
                "quantity": int(batch_obj.quantity),
                "inventory_receipt_id": receipt.id,
                "inventory_ref": receipt.inventory_ref,
                "allocations": allocation_meta,
                "stock_activity_ref": activity.activity_ref,
            })

        # Preserve the historical single pointer as a projection for list/status
        # logic while the normalized batch table carries the full one-to-many
        # Inventory relationship.
        if line.warehouse_receipt_id and inventory_receipts:
            from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
            physical_receipt = db.session.execute(
                select(WarehouseReceipt).where(WarehouseReceipt.id == line.warehouse_receipt_id).with_for_update()
            ).scalar_one_or_none()
            if physical_receipt is not None and physical_receipt.inventory_receipt_id is None:
                physical_receipt.inventory_receipt_id = inventory_receipts[0].id

        previous_inbound_status = inbound.status
        _refresh_inbound_allocation_status(inbound)
        db.session.flush()
        add_audit_event(
            module="inventory",
            action="pending_allocation_completed",
            summary=(
                f"Inbound receipt {inbound.receipt_ref} line {line.id} allocated {good_qty:,} Good units "
                f"across {len([row for row in line.batches if row.inventory_receipt_id])} Batch(es)."
            ),
            entity_type="inbound_receipt_line",
            entity_id=line.id,
            reference=inbound.receipt_ref,
            metadata={
                "source_type": inbound.source_type,
                "purchase_order_id": purchase_order_id,
                "shipment_id": shipment_id,
                "dispatch_id": dispatch_id,
                "warehouse_receipt_id": line.warehouse_receipt_id,
                "sfda_status": sfda_status,
                "good_qty": good_qty,
                "batches": batch_audit_rows,
            },
            actor_id=actor_id,
        )
        if inbound.status == INBOUND_ALLOCATED and previous_inbound_status != INBOUND_ALLOCATED:
            requester_targets, po_refs = _purchase_notification_context(inbound)
            context_ref = po_refs or inbound.receipt_ref
            completed_message = f"Stock from {context_ref} has been fully allocated into warehouse location(s)."
            first_inventory_id = int(inventory_receipts[0].id) if inventory_receipts else None
            warehouse_target_action = "INVENTORY_DETAIL" if first_inventory_id else "PENDING_ALLOCATION"
            warehouse_source_id = first_inventory_id if first_inventory_id else int(line.id)
            stable_event_key = f"warehouse-allocation-completed:{inbound.id}"
            if first_inventory_id is not None:
                emit_permission_event(
                    event_code="WAREHOUSE_ALLOCATION_COMPLETED", permission_key="inventory", capability="view",
                    message=completed_message, source_type="INVENTORY", source_id=warehouse_source_id,
                    target_action="INVENTORY_DETAIL", event_key=stable_event_key,
                    reference=inbound.receipt_ref,
                )
            else:
                emit_permission_event(
                    event_code="WAREHOUSE_ALLOCATION_COMPLETED", permission_key="pending_allocation", capability="view",
                    message=completed_message, source_type="INVENTORY", source_id=int(line.id),
                    target_action="PENDING_ALLOCATION", event_key=stable_event_key,
                    reference=inbound.receipt_ref,
                )
            requester_ids = tuple(target[0] for target in requester_targets)
            for requester_id, po_id, po_ref in requester_targets:
                emit_event(
                    event_code="WAREHOUSE_ALLOCATION_COMPLETED", user_ids=(requester_id,), permission_key="procurement_my_orders",
                    message=completed_message, source_type="PURCHASE_ORDER", source_id=po_id,
                    target_action="PROCUREMENT_MY_ORDER", event_key=stable_event_key, reference=po_ref,
                )
            if inbound.shipment_id is not None:
                emit_permission_event(
                    event_code="WAREHOUSE_ALLOCATION_COMPLETED", permission_key="procurement_upcoming_shipments", capability="view",
                    exclude_user_ids=requester_ids, message=completed_message, source_type="SHIPMENT",
                    source_id=int(inbound.shipment_id), target_action="SHIPMENT_STATUS",
                    event_key=stable_event_key, reference=inbound.receipt_ref,
                )
        db.session.commit()
        return line, inventory_receipts
    except IntegrityError as exc:
        # Retain driver SQLSTATE/constraint/statement in server logs for root-cause analysis.
        import logging
        logging.getLogger(__name__).exception(
            "Pending Allocation PostgreSQL IntegrityError: SQLSTATE=%s constraint=%s table=%s column=%s statement=%s",
            getattr(getattr(exc.orig, "diag", None), "sqlstate", None) or getattr(exc.orig, "sqlstate", None),
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None),
            getattr(getattr(exc.orig, "diag", None), "table_name", None),
            getattr(getattr(exc.orig, "diag", None), "column_name", None),
            exc.statement,
        )
        db.session.rollback()
        raise InventoryValidationError("Pending Allocation failed database validation. No Inventory changes were saved. Check server logs for SQLSTATE and constraint details.") from None
    except InventoryValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        raise

def mark_sfda_cleared(*, receipt_id: int, actor_id: int | None, remark_reference) -> InventoryReceipt:
    remark = str(remark_reference or "").strip()
    if not remark:
        raise InventoryValidationError("SFDA Clearance Remark / Reference is required.")
    if len(remark) > 2000:
        raise InventoryValidationError("SFDA Clearance Remark / Reference must be 2000 characters or fewer.")
    try:
        receipt = db.session.execute(
            select(InventoryReceipt).where(InventoryReceipt.id == int(receipt_id)).with_for_update()
        ).scalar_one_or_none()
        if receipt is None:
            raise InventoryValidationError("Inventory receipt was not found.")
        if receipt.stock_removed:
            raise InventoryValidationError("Stock-removed Inventory cannot be marked SFDA Cleared.")
        if receipt.sfda_status != SFDA_PENDING:
            if receipt.sfda_status == SFDA_CLEARED:
                raise InventoryValidationError("This Inventory stock is already SFDA Cleared.")
            raise InventoryValidationError("Only SFDA Pending stock can be marked SFDA Cleared.")

        physical_qty = sum(
            max(0, int(a.quantity) - int(a.transferred_out_qty) + int(a.returned_qty))
            for a in receipt.allocations
        )
        previous = receipt.sfda_status
        receipt.sfda_status = SFDA_CLEARED
        receipt.updated_by = actor_id
        receipt.updated_at = utcnow()
        activity = record_stock_activity(
            receipt=receipt,
            activity_type="SFDA_STOCK_CLEARED",
            reason=remark,
            actor_id=actor_id,
            old_quantity=physical_qty,
            new_quantity=physical_qty,
            metadata={
                "inventory_receipt_id": receipt.id,
                "inventory_ref": receipt.inventory_ref,
                "warehouse_receipt_id": receipt.warehouse_receipt_id,
                "shipment_id": receipt.shipment_id,
                "item_id": receipt.item_id,
                "item_code": receipt.item.item_code if receipt.item else None,
                "batch": receipt.batch,
                "previous_sfda_status": previous,
                "new_sfda_status": SFDA_CLEARED,
                "remark_reference": remark,
            },
        )
        db.session.flush()
        add_audit_event(
            module="inventory",
            action="sfda_stock_cleared",
            summary=f"SFDA stock cleared for Inventory {receipt.inventory_ref}, Item {receipt.item.item_code}, Batch {receipt.batch}.",
            entity_type="inventory_receipt",
            entity_id=receipt.id,
            reference=receipt.inventory_ref,
            metadata={
                "inventory_receipt_id": receipt.id,
                "warehouse_receipt_id": receipt.warehouse_receipt_id,
                "shipment_id": receipt.shipment_id,
                "item_id": receipt.item_id,
                "batch": receipt.batch,
                "previous_sfda_status": previous,
                "new_sfda_status": SFDA_CLEARED,
                "remark_reference": remark,
                "stock_activity_ref": activity.activity_ref,
            },
            actor_id=actor_id,
        )
        sfda_message = (f"Inventory {receipt.inventory_ref} / Batch {receipt.batch} has been cleared for operational use.")
        for permission_key in ("inventory",):
            emit_permission_event(
                event_code="SFDA_CLEARED", permission_key=permission_key, capability="view",
                exclude_user_ids=((actor_id,) if actor_id is not None else ()), message=sfda_message,
                source_type="INVENTORY", source_id=receipt.id, target_action="INVENTORY_DETAIL",
                event_key=f"sfda-cleared:{activity.id}", reference=receipt.inventory_ref,
            )
        db.session.commit()
        db.session.refresh(receipt)
        return receipt
    except IntegrityError:
        db.session.rollback()
        raise InventoryValidationError("SFDA Clearance failed database validation. No changes were saved.") from None
    except InventoryValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        raise



def _normalize_issue_text(value, *, label: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise InventoryValidationError(f"{label} is required.")
    if len(text) > 2000:
        raise InventoryValidationError(f"{label} must be 2000 characters or fewer.")
    return text


def _lock_inventory_lot(
    receipt_id: int, *, refresh_existing: bool = False,
) -> tuple[InventoryReceipt, list[InventoryReceiptLocation]]:
    # Relocation opts into refreshing already-loaded ORM objects under the lock.
    # Other existing callers retain their original behavior.
    receipt = db.session.execute(
        select(InventoryReceipt).where(InventoryReceipt.id == int(receipt_id)).with_for_update(key_share=True)
        .execution_options(populate_existing=refresh_existing)
    ).scalar_one_or_none()
    if receipt is None:
        raise InventoryValidationError("Inventory receipt was not found.")
    allocations = list(db.session.execute(
        select(InventoryReceiptLocation)
        .where(InventoryReceiptLocation.receipt_id == receipt.id)
        .order_by(InventoryReceiptLocation.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=refresh_existing)
    ).scalars())
    return receipt, allocations


def _physical_on_hand_for_locked_lot(receipt: InventoryReceipt, allocations: list[InventoryReceiptLocation]) -> int:
    if not allocations:
        return 0
    balances = inventory_location_balance_subquery("inventory_issue_current_balances")
    ids = [int(row.id) for row in allocations]
    return sum(
        int(row.remaining_qty or 0)
        for row in db.session.execute(
            select(balances.c.remaining_qty).where(balances.c.allocation_id.in_(ids))
        )
    )


def _active_commitments_for_locked_lot(receipt: InventoryReceipt) -> tuple[int, int]:
    """Return current Booking allocation and Delivery Request hold totals for a locked lot.

    The receipt and every InventoryReceiptLocation row are locked before this is called.
    Canonical allocation/proposal writers lock the same location rows, so this final
    revalidation closes the race between opening the Flag modal and committing it.
    """
    balance = load_current_receipt_balances([int(receipt.id)]).get(int(receipt.id), {})
    return int(balance.get("booking_allocated_qty") or 0) + int(balance.get("direct_allocated_qty") or 0), int(balance.get("on_hold_qty") or 0)


def _raise_if_stock_has_active_commitments(receipt: InventoryReceipt) -> None:
    allocated_qty, on_hold_qty = _active_commitments_for_locked_lot(receipt)
    if allocated_qty <= 0 and on_hold_qty <= 0:
        return
    if allocated_qty > 0 and on_hold_qty > 0:
        raise InventoryValidationError(
            f"Cannot flag this stock. This Batch currently has {allocated_qty:,} pcs allocated and "
            f"{on_hold_qty:,} pcs on hold. Cancel or release these quantities before flagging this stock."
        )
    if allocated_qty > 0:
        raise InventoryValidationError(
            f"Cannot flag this stock. This Batch currently has {allocated_qty:,} pcs allocated. "
            "Cancel or release the active allocation before flagging this stock."
        )
    raise InventoryValidationError(
        f"Cannot flag this stock. This Batch currently has {on_hold_qty:,} pcs on hold. "
        "Cancel or release the active hold before flagging this stock."
    )


def flag_stock_issue(*, receipt_id: int, actor_id: int | None, reason) -> InventoryReceipt:
    issue_reason = _normalize_issue_text(reason, label="Issue Reason")
    try:
        receipt, allocations = _lock_inventory_lot(receipt_id)
        if receipt.stock_removed:
            raise InventoryValidationError("Stock-removed Inventory cannot be flagged.")
        if receipt.stock_issue_status == STOCK_ISSUE_ACTIVE:
            raise InventoryValidationError("This Inventory stock lot is already flagged as an issue.")
        on_hand = _physical_on_hand_for_locked_lot(receipt, allocations)
        if on_hand <= 0:
            raise InventoryValidationError("Only stock with physical On Hand quantity can be flagged.")
        _raise_if_stock_has_active_commitments(receipt)

        previous = receipt.stock_issue_status or STOCK_ISSUE_CLEAR
        receipt.stock_issue_status = STOCK_ISSUE_ACTIVE
        receipt.stock_issue_reason = issue_reason
        receipt.updated_by = actor_id
        receipt.updated_at = utcnow()
        activity = record_stock_activity(
            receipt=receipt,
            activity_type="STOCK_ISSUE_FLAGGED",
            reason=issue_reason,
            actor_id=actor_id,
            old_quantity=on_hand,
            new_quantity=on_hand,
            metadata={
                "inventory_receipt_id": int(receipt.id),
                "inventory_ref": receipt.inventory_ref,
                "item_id": int(receipt.item_id),
                "item_code": receipt.item.item_code if receipt.item else None,
                "batch": receipt.batch,
                "previous_stock_issue_status": previous,
                "new_stock_issue_status": STOCK_ISSUE_ACTIVE,
                "issue_reason": issue_reason,
                "affected_location_allocation_ids": [int(row.id) for row in allocations],
                "sfda_status": receipt.sfda_status,
            },
        )
        db.session.flush()
        add_audit_event(
            module="inventory",
            action="stock_issue_flagged",
            summary=f"Inventory {receipt.inventory_ref} / Batch {receipt.batch} was flagged as a stock issue.",
            entity_type="inventory_receipt",
            entity_id=receipt.id,
            reference=receipt.inventory_ref,
            metadata={
                "inventory_receipt_id": int(receipt.id),
                "item_id": int(receipt.item_id),
                "batch": receipt.batch,
                "previous_status": previous,
                "new_status": STOCK_ISSUE_ACTIVE,
                "issue_reason": issue_reason,
                "on_hand_qty": on_hand,
                "stock_activity_ref": activity.activity_ref,
            },
            actor_id=actor_id,
        )
        issue_message = f"{receipt.inventory_ref} / Batch {receipt.batch} has been flagged and removed from operational availability."
        for permission_key in ("inventory",):
            emit_permission_event(
                event_code="STOCK_ISSUE_FLAGGED", permission_key=permission_key, capability="view",
                exclude_user_ids=((actor_id,) if actor_id is not None else ()), message=issue_message,
                source_type="INVENTORY", source_id=receipt.id, target_action="INVENTORY_DETAIL",
                event_key=f"stock-issue-flagged:{activity.id}", reference=receipt.inventory_ref,
            )
        db.session.commit()
        db.session.refresh(receipt)
        return receipt
    except IntegrityError:
        db.session.rollback()
        raise InventoryValidationError("Stock Issue flag failed database validation. No changes were saved.") from None
    except InventoryValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        raise


def resolve_stock_issue(*, receipt_id: int, actor_id: int | None, resolution_remark) -> InventoryReceipt:
    remark = _normalize_issue_text(resolution_remark, label="Resolution Remark")
    try:
        receipt, allocations = _lock_inventory_lot(receipt_id)
        if receipt.stock_removed:
            raise InventoryValidationError("Stock-removed Inventory cannot resolve a stock issue.")
        if receipt.stock_issue_status != STOCK_ISSUE_ACTIVE:
            raise InventoryValidationError("Only an active stock issue can be resolved.")
        on_hand = _physical_on_hand_for_locked_lot(receipt, allocations)
        previous_reason = receipt.stock_issue_reason
        receipt.stock_issue_status = STOCK_ISSUE_RESOLVED
        # Keep the original issue reason on the lot for current/history context.
        receipt.updated_by = actor_id
        receipt.updated_at = utcnow()
        activity = record_stock_activity(
            receipt=receipt,
            activity_type="STOCK_ISSUE_RESOLVED",
            reason=remark,
            actor_id=actor_id,
            old_quantity=on_hand,
            new_quantity=on_hand,
            metadata={
                "inventory_receipt_id": int(receipt.id),
                "inventory_ref": receipt.inventory_ref,
                "item_id": int(receipt.item_id),
                "item_code": receipt.item.item_code if receipt.item else None,
                "batch": receipt.batch,
                "previous_stock_issue_status": STOCK_ISSUE_ACTIVE,
                "new_stock_issue_status": STOCK_ISSUE_RESOLVED,
                "issue_reason": previous_reason,
                "resolution_remark": remark,
                "affected_location_allocation_ids": [int(row.id) for row in allocations],
                "sfda_status": receipt.sfda_status,
            },
        )
        db.session.flush()
        add_audit_event(
            module="inventory",
            action="stock_issue_resolved",
            summary=f"Inventory {receipt.inventory_ref} / Batch {receipt.batch} stock issue was resolved.",
            entity_type="inventory_receipt",
            entity_id=receipt.id,
            reference=receipt.inventory_ref,
            metadata={
                "inventory_receipt_id": int(receipt.id),
                "item_id": int(receipt.item_id),
                "batch": receipt.batch,
                "previous_status": STOCK_ISSUE_ACTIVE,
                "new_status": STOCK_ISSUE_RESOLVED,
                "issue_reason": previous_reason,
                "resolution_remark": remark,
                "on_hand_qty": on_hand,
                "stock_activity_ref": activity.activity_ref,
                "sfda_status": receipt.sfda_status,
            },
            actor_id=actor_id,
        )
        resolved_message = f"The stock issue for {receipt.inventory_ref} / Batch {receipt.batch} has been resolved."
        for permission_key in ("inventory",):
            emit_permission_event(
                event_code="STOCK_ISSUE_RESOLVED", permission_key=permission_key, capability="view",
                exclude_user_ids=((actor_id,) if actor_id is not None else ()), message=resolved_message,
                source_type="INVENTORY", source_id=receipt.id, target_action="INVENTORY_DETAIL",
                event_key=f"stock-issue-resolved:{activity.id}", reference=receipt.inventory_ref,
            )
        db.session.commit()
        db.session.refresh(receipt)
        return receipt
    except IntegrityError:
        db.session.rollback()
        raise InventoryValidationError("Stock Issue resolution failed database validation. No changes were saved.") from None
    except InventoryValidationError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        raise

def _current_allocation_snapshot(receipt: InventoryReceipt) -> dict[int, dict]:
    return {
        allocation.location_id: {
            "location_id": allocation.location_id,
            "location": location_display_name(allocation.location),
            "quantity": int(allocation.quantity),
        }
        for allocation in receipt.allocations
    }


def update_receipt(
    receipt: InventoryReceipt,
    *,
    actor_id: int | None,
    item_id=None,
    allocations: Iterable[dict] | None = None,
    batch,
    received_qty=None,
    mfg_date,
    exp_date,
    edit_reason=None,
) -> InventoryReceipt:
    """Metadata-only Inventory correction.

    Transfer Out/Return rows keep exact BIGINT source lineage, so posted movements
    never need to be rewritten when Batch/MFG/EXP metadata is corrected. Quantity,
    Item and storage allocation changes are explicitly blocked at this boundary.
    """
    if receipt.inventory_reset_run_id is not None:
        raise InventoryValidationError("This historical receipt was closed by an administrator Inventory Reset and cannot be edited or reposted.")
    if receipt.stock_removal is not None:
        raise InventoryValidationError("Stock-removed Inventory receipts cannot be edited.")

    # Backend protection: Item, Received Qty and storage allocations are read-only.
    if item_id not in (None, ""):
        try:
            submitted_item_id = int(item_id)
        except (TypeError, ValueError):
            raise InventoryValidationError("Item is read-only in Inventory Edit.") from None
        if submitted_item_id != int(receipt.item_id):
            raise InventoryValidationError("Item cannot be changed from Inventory Edit. Only Batch, MFG Date and EXP Date are editable.")

    if received_qty not in (None, ""):
        try:
            submitted_qty = _parse_integer_quantity(received_qty, "Received Quantity")
        except InventoryValidationError:
            raise InventoryValidationError("Received Quantity is read-only and cannot be changed from Inventory Edit.") from None
        if submitted_qty != int(receipt.received_qty):
            raise InventoryValidationError("Received Quantity is read-only and cannot be changed from Inventory Edit.")

    if allocations is not None:
        # Accept an unchanged legacy payload only; reject any attempt to mutate source
        # Location IDs or historical allocated quantities through this endpoint.
        raw = list(allocations or [])
        current = {(int(row.location_id), int(row.quantity)) for row in receipt.allocations}
        submitted: set[tuple[int, int]] = set()
        try:
            for row in raw:
                submitted.add((int(row.get("location_id")), _parse_nonnegative_integer_quantity(row.get("quantity"), "Location Quantity")))
        except (TypeError, ValueError, InventoryValidationError):
            raise InventoryValidationError("Storage Locations and quantities are read-only in Inventory Edit.") from None
        if submitted != current:
            raise InventoryValidationError("Storage Locations and quantities are read-only in Inventory Edit.")

    # Reuse the existing canonical Batch/date validation with the immutable receipt Qty.
    values = normalize_receipt_values(
        batch=batch,
        received_qty=int(receipt.received_qty),
        mfg_date=mfg_date,
        exp_date=exp_date,
        _existing=receipt,
    )
    metadata_values = {key: values[key] for key in ("batch", "mfg_date", "exp_date")}
    changes: dict[str, dict] = {}
    for key, value in metadata_values.items():
        old = getattr(receipt, key)
        if old != value:
            changes[key] = {"old": old, "new": value}

    if not changes:
        raise InventoryValidationError("No changes to save.")
    try:
        reason = normalize_reason(edit_reason, label="Reason for Edit")
    except ChangeReasonError as exc:
        raise InventoryValidationError(str(exc)) from None

    old_batch = receipt.batch
    old_mfg = receipt.mfg_date
    old_exp = receipt.exp_date
    try:
        receipt.batch = metadata_values["batch"]
        receipt.mfg_date = metadata_values["mfg_date"]
        receipt.exp_date = metadata_values["exp_date"]
        receipt.updated_by = actor_id
        receipt.updated_at = utcnow()

        safe_changes = _json_safe(changes)
        _stock_activity(
            receipt=receipt,
            activity_type="UPDATED",
            reason=reason,
            actor_id=actor_id,
            old_quantity=int(receipt.received_qty),
            new_quantity=int(receipt.received_qty),
            metadata={
                "inventory_ref": receipt.inventory_ref,
                "item_id": int(receipt.item_id),
                "item_code": receipt.item.item_code,
                "item_name": receipt.item.item_name,
                "old_batch": old_batch,
                "new_batch": receipt.batch,
                "old_mfg_date": old_mfg,
                "new_mfg_date": receipt.mfg_date,
                "old_exp_date": old_exp,
                "new_exp_date": receipt.exp_date,
                "changes": safe_changes,
                "changed_fields": list(changes),
                "metadata_only": True,
            },
        )
        add_audit_event(
            module="inventory",
            action="inventory_metadata_corrected",
            summary=f"Inventory receipt {receipt.inventory_ref} Batch/MFG/EXP metadata was corrected.",
            entity_type="inventory_receipt",
            entity_id=receipt.id,
            reference=receipt.inventory_ref,
            metadata={
                "item_id": int(receipt.item_id),
                "item_code": receipt.item.item_code,
                "old_batch": old_batch,
                "new_batch": receipt.batch,
                "old_mfg_date": _json_safe(old_mfg),
                "new_mfg_date": _json_safe(receipt.mfg_date),
                "old_exp_date": _json_safe(old_exp),
                "new_exp_date": _json_safe(receipt.exp_date),
                "changes": safe_changes,
                "edit_reason": reason,
                "quantity_changed": False,
            },
            actor_id=actor_id,
        )
        db.session.commit()
        return receipt
    except IntegrityError:
        db.session.rollback()
        raise InventoryValidationError("Inventory metadata conflicts with an existing database rule. No values were changed.") from None
    except Exception:
        db.session.rollback()
        raise


def remove_stock(*, receipt_id: int, actor_id: int | None, removal_reason, commit: bool = True, admin_removal_run_id: int | None = None) -> InventoryStockRemoval:
    """Internal step of the separate audited Admin item-removal transaction."""
    if not admin_removal_run_id or commit:
        raise InventoryValidationError("Submit a Stock Adjustment for approval.")
    try:
        try:
            reason = normalize_reason(removal_reason, label="Reason for Removal")
        except ChangeReasonError as exc:
            raise InventoryValidationError(str(exc)) from None

        receipt = db.session.execute(
            select(InventoryReceipt)
            .where(InventoryReceipt.id == receipt_id)
            .with_for_update()
        ).scalar_one_or_none()
        if receipt is None:
            raise InventoryValidationError("Inventory receipt was not found.")

        existing = db.session.execute(
            select(InventoryStockRemoval.id)
            .where(InventoryStockRemoval.inventory_receipt_id == receipt.id)
            .limit(1)
        ).scalar_one_or_none()
        if existing is not None:
            raise InventoryValidationError("Stock has already been removed for this Inventory receipt.")

        # Serialize against Transfer Out, which locks these exact source rows.
        allocations = list(db.session.execute(
            select(InventoryReceiptLocation)
            .where(InventoryReceiptLocation.receipt_id == receipt.id)
            .order_by(InventoryReceiptLocation.id)
            .with_for_update()
        ).scalars())
        allocation_ids = [row.id for row in allocations]
        current_balances = inventory_location_balance_subquery("inventory_remove_current_balances")
        current_by_source = {
            int(row.allocation_id): {
                "transferred_out_qty": int(row.transferred_out_qty or 0),
                "returned_qty": int(row.returned_qty or 0),
                "remaining_qty": int(row.remaining_qty or 0),
                "allocated_qty": int(row.allocated_qty or 0),
                "warehouse_held_qty": int(row.warehouse_held_qty or 0),
                "set_aside_qty": int(row.set_aside_qty or 0),
                "available_qty": int(row.available_qty or 0),
            }
            for row in db.session.execute(
                select(
                    current_balances.c.allocation_id,
                    current_balances.c.transferred_out_qty,
                    current_balances.c.returned_qty,
                    current_balances.c.remaining_qty,
                    current_balances.c.allocated_qty,
                    current_balances.c.warehouse_held_qty, current_balances.c.set_aside_qty,
                    current_balances.c.available_qty,
                ).where(current_balances.c.allocation_id.in_(allocation_ids))
            )
        } if allocation_ids else {}
        if any(row["set_aside_qty"] for row in current_by_source.values()):
            raise InventoryValidationError("Resolve remaining damage or samples before removing stock.")
        if any(current_by_source.get(row.id, {}).get("warehouse_held_qty", 0) > 0 for row in allocations):
            raise InventoryValidationError("This Inventory receipt has active Warehouse Holdings. Release or consume them before removing stock.")
        if any(current_by_source.get(row.id, {}).get("allocated_qty", 0) > 0 for row in allocations):
            raise InventoryValidationError("This Inventory receipt has active Operations Batch Allocation stock. Release or consume the allocation before removing stock.")
        remaining_by_source = {
            row.id: current_by_source.get(row.id, {}).get("remaining_qty", 0)
            for row in allocations
        }
        quantity_removed = sum(remaining_by_source.values())
        if quantity_removed <= 0:
            raise InventoryValidationError("There is no remaining stock to remove.")

        removal = InventoryStockRemoval(
            removal_ref=next_serial_reference("SRM", pad=6),
            inventory_receipt_id=receipt.id,
            quantity_removed=quantity_removed,
            reason=reason,
            removed_by=actor_id,
            removed_at=utcnow(),
        )
        db.session.add(removal)
        db.session.flush()
        allocation_snapshot = [
            {
                "inventory_allocation_id": row.id,
                "location_id": row.location_id,
                "location": location_display_name(row.location),
                "quantity": remaining_by_source[row.id],
                "original_allocated": int(row.quantity),
                "transferred_out": current_by_source.get(row.id, {}).get("transferred_out_qty", 0),
                "returned": current_by_source.get(row.id, {}).get("returned_qty", 0),
            }
            for row in allocations
            if remaining_by_source[row.id] > 0
        ]
        if admin_removal_run_id is not None:
            for position in allocation_snapshot:
                activity = _stock_activity(
                    receipt=receipt, activity_type="ADMIN_ITEM_REMOVAL", reason=reason,
                    actor_id=actor_id, old_quantity=position["quantity"], new_quantity=0,
                    quantity_out=position["quantity"], from_location_id=position["location_id"],
                    metadata={"removal_ref": removal.removal_ref, "inventory_ref": receipt.inventory_ref,
                        "item_id": receipt.item_id, "item_code": receipt.item.item_code,
                        "item_name": receipt.item.item_name, "batch": receipt.batch,
                        "mfg": receipt.mfg_date, "exp": receipt.exp_date,
                        "admin_removal_run_id": admin_removal_run_id, **position},
                )
                activity.admin_removal_run_id = admin_removal_run_id
                activity.removed_inventory_allocation_id = position["inventory_allocation_id"]
        else:
            _stock_activity(
                receipt=receipt,
                activity_type="REMOVED",
                reason=reason,
                actor_id=actor_id,
                old_quantity=quantity_removed,
                new_quantity=0,
                metadata={
                    "inventory_ref": receipt.inventory_ref,
                    "item_id": receipt.item_id,
                    "item_code": receipt.item.item_code if receipt.item else None,
                    "item_name": receipt.item.item_name if receipt.item else None,
                    "batch": receipt.batch,
                    "removal_ref": removal.removal_ref,
                    "quantity_removed": quantity_removed,
                    "allocations": allocation_snapshot,
                    "password_verified": True,
                },
            )
        add_audit_event(
            module="inventory",
            action="inventory_stock_removed",
            summary=f"Remaining stock for Inventory {receipt.inventory_ref} was removed.",
            entity_type="inventory_stock_removal",
            entity_id=removal.id,
            reference=receipt.inventory_ref,
            metadata={
                "removal_ref": removal.removal_ref,
                "inventory_receipt_id": receipt.id,
                "quantity_removed": quantity_removed,
                "removal_reason": reason,
            },
            actor_id=actor_id,
        )
        db.session.flush()
        if commit:
            db.session.commit()
        return removal
    except IntegrityError:
        if not commit:
            raise
        db.session.rollback()
        raise InventoryValidationError("Stock has already been removed for this Inventory receipt.") from None
    except Exception:
        if commit:
            db.session.rollback()
        raise


def _location_display(location: Location) -> str:
    return format_location_display(location.warehouse_code, location.rack, location.level, location_kind=location.location_kind, aisle_name=location.aisle_name)


def _rack_from_location_display(value: str) -> str:
    parts = [part.strip() for part in str(value or "").split(" - ")]
    return parts[1].upper() if len(parts) >= 2 and parts[1] else ""


def _item_candidates_for_import(raw: list[dict]) -> list[Item]:
    codes = {row.get("item_code", "") for row in raw if row.get("item_code")}
    nupcos = {row.get("nupco_code", "") for row in raw if row.get("nupco_code")}
    names = {row.get("item_name", "") for row in raw if row.get("item_name")}
    for row in raw:
        mode = row.get("select_item_by")
        selected = row.get("select_item", "")
        if mode == "Item Code" and selected:
            codes.add(selected)
        elif mode in ("NUPCO Code","NUPCO Trade Code") and selected:
            nupcos.add(selected)
        elif mode == "Item Name" and selected:
            names.add(selected)
    conditions = []
    if codes:
        conditions.extend((Item.item_code.in_(codes),
                           Item.id.in_(select(ItemFlavour.item_id).where(ItemFlavour.code.in_(codes)))))
    if nupcos:
        conditions.append(Item.nupco_code.in_(nupcos) | Item.nupco_shared_code.in_(nupcos))
    if names:
        conditions.extend((Item.item_name.in_(names),
                           Item.flavours.any((Item.item_name + ' — ' + ItemFlavour.name).in_(names))))
    if not conditions:
        return []
    stmt = _stock_item_scope(select(Item).where(or_(*conditions))).options(joinedload(Item.flavours))
    return list(db.session.execute(stmt).unique().scalars())


def _stock_item_scope(stmt):
    from flask import has_request_context
    from flask_login import current_user
    from ...core.delivery_cost_access import item_cost_visibility_predicate
    if has_request_context() and current_user.is_authenticated:
        return stmt.where(item_cost_visibility_predicate(current_user))
    return stmt


def _expired_import_dates(mfg, exp):
    if mfg >= exp:
        raise InventoryValidationError("MFG Date must be earlier than EXP Date.")
    if exp >= business_today():
        raise InventoryValidationError("EXP Date must be before today in Saudi Arabia. Today and future dates cannot be imported as expired.")


def _repeat_errors(rows):
    """Compare exact physical positions, including old cleared receipts, in one read."""
    lot, pos = InventoryReceipt, InventoryReceiptLocation
    keys = {r.excel_row: (int(r.matched_item), r.batch.strip().casefold(),
                          r.mfg_date, r.exp_date, r.matched_flavour or "", int(r.matched_location))
            for r in rows if r.valid and r.matched_item and r.matched_location}
    if not keys:
        return {}
    result = db.session.execute(select(lot.item_id, lot.batch, lot.mfg_date, lot.exp_date,
        lot.flavour_id, pos.location_id, lot.inventory_ref).join(pos, pos.receipt_id == lot.id).where(
        lot.item_id.in_({k[0] for k in keys.values()}),
        lot.exp_date.in_({date.fromisoformat(k[3]) for k in keys.values()}),
        pos.location_id.in_({k[-1] for k in keys.values()})))
    saved = {(i, b.strip().casefold(), m.isoformat(), e.isoformat(), str(flavour or ""), loc): ref
             for i, b, m, e, flavour, loc, ref in result if b and m and e}
    seen, errors = {}, {}
    for number, key in keys.items():
        if key in saved:
            errors[number] = f"Possible repeat of receipt {saved[key]}. This item, batch, dates and location are already recorded."
        elif key in seen:
            errors[number] = f"Duplicate stock position from Excel row {seen[key]}."
        else:
            seen[key] = number
    return errors


def validate_import_file(path: Path, *, expired=False) -> ImportPreview:
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        first = next(rows_iter, None)
        headers = [_text(v) for v in (first or [])]
        two_codes = len(headers) >= 4 and headers[3] == 'NUPCO Trade Code'
        if two_codes:
            headers[3] = 'NUPCO Code'
        new_format = [quantity_header_key(h) for h in headers[:len(REQUIRED_HEADERS)]] == [quantity_header_key(h) for h in REQUIRED_HEADERS]
        previous_dynamic_format = [quantity_header_key(h) for h in headers[:len(PREVIOUS_DYNAMIC_HEADERS)]] == [quantity_header_key(h) for h in PREVIOUS_DYNAMIC_HEADERS]
        legacy_dynamic_format = [quantity_header_key(h) for h in headers[:len(LEGACY_DYNAMIC_HEADERS)]] == [quantity_header_key(h) for h in LEGACY_DYNAMIC_HEADERS]
        legacy_format = [quantity_header_key(h) for h in headers[:len(LEGACY_REQUIRED_HEADERS)]] == [quantity_header_key(h) for h in LEGACY_REQUIRED_HEADERS]
        if not new_format and not previous_dynamic_format and not legacy_dynamic_format and not legacy_format:
            raise InventoryValidationError(
                "Excel headers do not match the current Inventory template. Please download the latest Inventory template. "
                "Expected: " + ", ".join(REQUIRED_HEADERS)
            )

        raw: list[dict] = []
        for excel_row, row in enumerate(rows_iter, start=2):
            if new_format or previous_dynamic_format or legacy_dynamic_format:
                if legacy_dynamic_format:
                    values = list(row[:12]) + [None] * max(0, 12 - len(row))
                    dynamic = values[1:12]
                    old_qty = dynamic[6]
                    # Previous format: remove the duplicate generic QTY from the logical row.
                    dynamic = dynamic[:6] + dynamic[7:]
                elif previous_dynamic_format:
                    values = list(row[:11]) + [None] * max(0, 11 - len(row))
                    old_qty = values[6]
                    dynamic = values[:6] + values[7:]
                else:
                    dynamic = list(row[:10]) + [None] * max(0, 10 - len(row))
                    old_qty = None
                if all(_text(v) == "" for v in dynamic[:10]):
                    continue
                raw.append({
                    "excel_row": excel_row,
                    "format": "dynamic",
                    "inventory_group": "",
                    "select_item_by": _text(dynamic[0]),
                    "select_item": _text(dynamic[1]),
                    "item_code": _text(dynamic[2]),
                    "nupco_code": _text(dynamic[3]),
                    "item_name": _text(dynamic[4]),
                    "batch": _text(dynamic[5]),
                    "legacy_received_qty_raw": old_qty,
                    "mfg_date_raw": dynamic[6],
                    "exp_date_raw": dynamic[7],
                    "location": _text(dynamic[8]),
                    "main_location": "",
                    "rack": _rack_from_location_display(_text(dynamic[8])),
                    "location_qty_raw": dynamic[9],
                })
            else:
                values = list(row[:9]) + [None] * max(0, 9 - len(row))
                if all(_text(v) == "" for v in values[:9]):
                    continue
                raw.append({
                    "excel_row": excel_row,
                    "format": "legacy",
                    # The legacy Inventory Group value is compatibility input only and is not business logic.
                    "inventory_group": "",
                    "select_item_by": "Item Code",
                    "select_item": _text(values[1]),
                    "item_code": _text(values[1]),
                    "nupco_code": "",
                    "item_name": "",
                    "batch": _text(values[2]),
                    "legacy_received_qty_raw": values[3],
                    "mfg_date_raw": values[4],
                    "exp_date_raw": values[5],
                    "main_location": _text(values[6]),
                    "rack": _text(values[7]).upper(),
                    "location": "",
                    "location_qty_raw": values[8],
                })
    finally:
        wb.close()

    item_rows = _item_candidates_for_import(raw)
    options = {item.id:item.flavours for item in item_rows}
    items_by_code = {item.item_code: (item,None) for item in item_rows}
    items_by_nupco = {}
    for product in item_rows:
        for code in {product.nupco_code,product.nupco_shared_code} - {None,''}:
            items_by_nupco.setdefault(code,[]).append(product)
    items_by_name = defaultdict(list)
    for item in item_rows:
        items_by_name[item.item_name.casefold()].append((item,None))
        for child in options.get(item.id, ()):
            if child.is_active:
                items_by_code[child.code] = (item, child)
                items_by_name[flavours.stock_name(item,child).casefold()].append((item, child))

    racks = {row["rack"] for row in raw if row.get("rack")}
    root_locations = {
        row.get("location", "").strip()
        for row in raw
        if row.get("format") == "dynamic" and row.get("location") and " - " not in row.get("location", "")
    }
    location_conditions = []
    if racks:
        location_conditions.append(Location.rack.in_(racks))
    if root_locations:
        location_conditions.append(Location.main_location.in_(root_locations))
    location_rows = list(db.session.execute(select(Location).options(joinedload(Location.warehouse))
        .where(or_(*location_conditions))).scalars()) if location_conditions else []
    locations_by_rack: dict[str, list[Location]] = defaultdict(list)
    locations_by_display: dict[str, list[Location]] = defaultdict(list)
    for location in location_rows:
        locations_by_rack[str(location.rack or "").strip().upper()].append(location)
        locations_by_display[_location_display(location).casefold()].append(location)

    normalized_rows: list[ImportRow] = []
    for entry in raw:
        errors: list[str] = []

        item: Item | None = None
        child = None
        if entry["format"] == "dynamic":
            mode = entry["select_item_by"]
            selected = entry["select_item"]
            if mode not in ITEM_SELECTOR_MODES:
                errors.append("Select Item By must be Item Code, NUPCO Code, NUPCO Trade Code or Item Name.")
            if not selected:
                errors.append("Select Item is required.")
            elif mode == "Item Code":
                item, child = items_by_code.get(selected,(None,None))
            elif mode in ("NUPCO Code","NUPCO Trade Code"):
                shared = two_codes and mode == "NUPCO Code"
                matches=[p for p in items_by_nupco.get(selected,[])
                         if selected == (p.nupco_shared_code if shared else p.nupco_code)]
                if len(matches)>1:
                    errors.append("NUPCO Code matches multiple items. Choose Item Code or use the unique Trade Code.")
                elif matches:
                    item=matches[0]
            elif mode == "Item Name":
                matches = items_by_name.get(selected.casefold(), [])
                if len(matches) == 1:
                    item, child = matches[0]
                elif len(matches) > 1:
                    errors.append(f'Item Name "{selected}" matches multiple Item Master records. Select by Item Code or NUPCO Code.')
            if selected and item is None and not any("matches multiple" in message for message in errors):
                errors.append(f'Selected Item "{selected}" does not exist in Item Master.')
        else:
            item, child = items_by_code.get(entry["item_code"],(None,None))
            if not entry["item_code"]:
                errors.append("Item Code is required.")
            elif item is None:
                errors.append(f"Item Code {entry['item_code']} does not exist.")

        if item is not None:
            if not item.is_active:
                errors.append(f"Item {item.item_code} is Inactive.")
            if not child and options.get(item.id):
                errors.append("Choose a specific flavour using its Item Code or full Item Name.")
            if entry["format"] == "dynamic":
                mismatches = []
                if entry["item_code"] and entry["item_code"] != flavours.stock_code(item,child):
                    mismatches.append(f"Item Code: {entry['item_code']}")
                if entry["nupco_code"] and entry["nupco_code"] != item.nupco_code:
                    mismatches.append(f"NUPCO: {entry['nupco_code']}")
                if entry["item_name"] and entry["item_name"].casefold() != flavours.stock_name(item,child).casefold():
                    mismatches.append(f"Item Name: {entry['item_name']}")
                if mismatches:
                    errors.append(
                        "Item identifiers do not match the same Item Master record. " + "; ".join(mismatches) + "."
                    )
            item_code = flavours.stock_code(item,child)
            nupco_code = item.nupco_code or ""
            item_name = flavours.stock_name(item,child)
        else:
            item_code = entry["item_code"]
            nupco_code = entry["nupco_code"]
            item_name = entry["item_name"]

        if not entry["batch"]:
            errors.append("Batch is required.")
        if len(entry["batch"]) > 128:
            errors.append("Batch is too long.")

        legacy_qty_text = ""
        if entry.get("legacy_received_qty_raw") not in (None, ""):
            try:
                legacy_qty_text = str(_parse_qty(entry.get("legacy_received_qty_raw")))
            except InventoryValidationError as exc:
                errors.append(f"Legacy QUANTITY: {exc}")
                legacy_qty_text = _text(entry.get("legacy_received_qty_raw"))
        try:
            mfg = _parse_date(entry["mfg_date_raw"], "MFG Date")
            mfg_text = mfg.isoformat()
        except InventoryValidationError as exc:
            errors.append(str(exc)); mfg_text = _text(entry["mfg_date_raw"]); mfg = None
        try:
            exp = _parse_date(entry["exp_date_raw"], "EXP Date")
            exp_text = exp.isoformat()
        except InventoryValidationError as exc:
            errors.append(str(exc)); exp_text = _text(entry["exp_date_raw"]); exp = None
        if mfg and exp:
            try:
                if expired:
                    _expired_import_dates(mfg, exp)
                else:
                    _validate_business_dates(mfg, exp)
            except InventoryValidationError as exc:
                errors.append(str(exc))

        location: Location | None = None
        location_label = entry.get("location", "")
        if entry["format"] == "dynamic":
            if not location_label:
                errors.append("Location is required.")
            else:
                matches = locations_by_display.get(location_label.casefold(), [])
                if len(matches) == 1:
                    location = matches[0]
                elif len(matches) > 1:
                    errors.append(f'Location "{location_label}" is ambiguous in Location Master.')
                else:
                    errors.append(f'Location "{location_label}" does not exist or has changed in Location Master.')
        else:
            if not entry["main_location"]:
                errors.append("Main Location is required.")
            if not entry["rack"]:
                errors.append("Rack is required.")
            else:
                rack_matches = locations_by_rack.get(entry["rack"], [])
                main_matches = [loc for loc in rack_matches if loc.main_location.casefold() == entry["main_location"].casefold()]
                if len(main_matches) == 1:
                    location = main_matches[0]
                elif len(main_matches) > 1:
                    errors.append(f"Rack {entry['rack']} is ambiguous under Main Location {entry['main_location']}.")
                elif not rack_matches:
                    errors.append(f"Rack {entry['rack']} does not exist.")
                else:
                    errors.append(f"Rack {entry['rack']} does not belong to Main Location {entry['main_location']}.")

        if location is not None:
            location_label = _location_display(location)
            if not location.is_active:
                errors.append(f'Location "{location_label}" is no longer active.')
            if expired and (not location.warehouse or not location.warehouse.is_active):
                errors.append(f'Location "{location_label}" needs a current warehouse.')
            if expired and location.location_kind == LOCATION_KIND_AISLE:
                from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisle_locations import require_eligible_aisle
                try:
                    require_eligible_aisle(location, InventoryValidationError)
                except InventoryValidationError as exc:
                    errors.append(str(exc))
            if str(location.rack or "").strip() and not str(location.level or "").strip():
                errors.append(f'Location "{location_label}" has no Level assigned and cannot receive new stock.')
            main_location = location.main_location
            rack = location.rack
        else:
            main_location = entry["main_location"]
            rack = entry["rack"]

        try:
            location_qty = _parse_integer_quantity(entry["location_qty_raw"], "Location Quantity")
            location_qty_text = str(location_qty)
        except InventoryValidationError as exc:
            errors.append(str(exc)); location_qty_text = _text(entry["location_qty_raw"]); location_qty = None

        normalized_rows.append(ImportRow(
            excel_row=entry["excel_row"], inventory_group=entry["inventory_group"], item_code=item_code,
            select_item_by=entry["select_item_by"], select_item=entry["select_item"],
            nupco_code=nupco_code, item_name=item_name,
            batch=entry["batch"], received_qty="", mfg_date=mfg_text, exp_date=exp_text,
            main_location=main_location, rack=rack, location=location_label, location_qty=location_qty_text,
            matched_item=str(item.id) if item else "",
            matched_flavour=str(child.id) if child else "",
            matched_location=str(location.id) if location else "",
            legacy_received_qty=legacy_qty_text,
            errors=tuple(dict.fromkeys(errors)),
        ))

    # Inventory Group is no longer user-entered. Derive one canonical receipt
    # from contiguous rows that share Item + Batch + MFG + EXP. received_qty is
    # derived from the exact Location Qty children, eliminating duplicate Qty input.
    previous_identity = None
    internal_group_no = 0
    for index, row in enumerate(normalized_rows):
        identity = (row.matched_item, row.matched_flavour or "base", row.item_code, row.batch, row.mfg_date, row.exp_date)
        if identity != previous_identity or not all(identity):
            internal_group_no += 1
        normalized_rows[index] = replace(row, inventory_group=f"R{internal_group_no}")
        previous_identity = identity

    grouped_indexes: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(normalized_rows):
        grouped_indexes[row.inventory_group or f"__row_{row.excel_row}"].append(index)

    for group_name, indexes in grouped_indexes.items():
        group_rows = [normalized_rows[i] for i in indexes]
        group_errors: list[str] = []
        if len({row.item_code for row in group_rows}) > 1:
            group_errors.append("Rows for one Inventory receipt must use the same Item.")
        if len({row.batch for row in group_rows}) > 1:
            group_errors.append("Rows for one Inventory receipt must use the same Batch.")
        if len({row.mfg_date for row in group_rows}) > 1:
            group_errors.append("Rows for one Inventory receipt must use the same MFG Date.")
        if len({row.exp_date for row in group_rows}) > 1:
            group_errors.append("Rows for one Inventory receipt must use the same EXP Date.")
        locations_in_group = [(row.location or f"{row.main_location}|{row.rack}").casefold() for row in group_rows if row.location or row.rack]
        if len(locations_in_group) != len(set(locations_in_group)):
            group_errors.append("The same Location cannot be selected twice in one Inventory receipt.")

        derived_total = 0
        location_qty_valid = True
        for row in group_rows:
            try:
                derived_total += _parse_integer_quantity(row.location_qty, "Location Quantity")
            except InventoryValidationError:
                location_qty_valid = False
        derived_total_text = str(derived_total) if location_qty_valid and derived_total > 0 else ""

        legacy_values = {row.legacy_received_qty for row in group_rows if str(row.legacy_received_qty or "").strip()}
        if legacy_values:
            if len(legacy_values) != 1:
                group_errors.append("Old template QUANTITY values conflict within this Item/Batch. Please download the latest Inventory template.")
            elif location_qty_valid:
                try:
                    legacy_total = _parse_qty(next(iter(legacy_values)))
                    if legacy_total != derived_total:
                        group_errors.append(
                            f"Old template QUANTITY ({legacy_total:,}) does not equal Location Quantity total ({derived_total:,}). "
                            "Please download the latest Inventory template."
                        )
                except InventoryValidationError:
                    pass

        for index in indexes:
            row = normalized_rows[index]
            normalized_rows[index] = replace(
                row,
                received_qty=derived_total_text,
                errors=tuple(dict.fromkeys((*row.errors, *group_errors))),
            )

    if expired:
        repeats = _repeat_errors(normalized_rows)
        for index, row in enumerate(normalized_rows):
            errors = list(row.errors)
            if row.excel_row in repeats:
                errors.append(repeats[row.excel_row])
            if row.received_qty and int(row.received_qty) > 9223372036854775807:
                errors.append("Receipt total exceeds the maximum quantity.")
            normalized_rows[index] = replace(row, errors=tuple(
                f"Excel row {row.excel_row} — {message}" for message in errors))
    return ImportPreview(tuple(normalized_rows))


def import_valid_rows(rows: Iterable[dict], *, actor_id: int | None, expired_token=None) -> list[InventoryReceipt]:
    rows = list(rows)
    if not rows:
        raise InventoryValidationError("There are no valid Inventory receipts to import.")

    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        group = str(row.get("inventory_group") or "").strip()
        if not group:
            group = f"__row_{len(grouped) + 1}"
        grouped[group].append(row)

    item_codes = {str(rows_for_group[0].get("item_code") or "").strip() for rows_for_group in grouped.values()}
    keys = {int(g[0]["matched_item"]) for g in grouped.values() if g[0].get("matched_item")}
    item_query = _stock_item_scope(select(Item).where(Item.id.in_(keys) | Item.item_code.in_(item_codes)))
    item_query = item_query.order_by(Item.id).with_for_update().execution_options(populate_existing=True)
    if expired_token:
        # A committed claim survives a lost response or subsequent stock correction.
        # Lock the affected masters in a consistent order across different previews.
        from hashlib import sha256
        from sqlalchemy import text
        claim = db.session.scalar(text("""
            INSERT INTO hc_expired_imports (token_hash, actor_id, posted_at)
            VALUES (:token, :actor, clock_timestamp()) ON CONFLICT (token_hash) DO NOTHING RETURNING id
        """), {"token": sha256(expired_token.encode()).hexdigest(), "actor": actor_id})
        if not claim:
            raise InventoryValidationError("This expired upload has already been posted. No quantities were added.")
    by_id = {i.id:i for i in db.session.scalars(item_query)}
    items_by_code = {item.item_code: item for item in by_id.values()}
    options = flavours.choices_for(by_id,active_only=False)

    location_labels = {str(row.get("location") or "").strip() for row in rows if str(row.get("location") or "").strip()}
    racks = {_rack_from_location_display(label) for label in location_labels}
    racks.update(str(row.get("rack") or "").strip().upper() for row in rows if str(row.get("rack") or "").strip())
    racks.discard("")
    root_locations = {label for label in location_labels if " - " not in label}
    location_conditions = []
    if racks:
        location_conditions.append(Location.rack.in_(racks))
    if root_locations:
        location_conditions.append(Location.main_location.in_(root_locations))
    location_query = select(Location).where(or_(*location_conditions)) if location_conditions else None
    if location_query is not None:
        location_query = (location_query.options(joinedload(Location.warehouse))
                          .order_by(Location.id).with_for_update(of=Location).execution_options(populate_existing=True))
    if expired_token:
        if location_query is None:
            raise InventoryValidationError("Missing upload locations.")
        repeats = _repeat_errors(ImportRow(**row) for row in rows)
        if repeats:
            number = next(iter(repeats))
            raise InventoryValidationError(f"Excel row {number} — {repeats[number]}")
    location_rows = list(db.session.scalars(location_query)) if location_query is not None else []
    locked_locations = {loc.id: loc for loc in location_rows}
    locations_by_display: dict[str, list[Location]] = defaultdict(list)
    locations_by_rack: dict[str, list[Location]] = defaultdict(list)
    for location in location_rows:
        locations_by_display[_location_display(location).casefold()].append(location)
        locations_by_rack[str(location.rack or "").strip().upper()].append(location)

    normalized_groups: list[tuple[dict, Item, list[NormalizedAllocation], str]] = []
    for group, group_rows in grouped.items():
        first = group_rows[0]
        shared = ("matched_item","matched_flavour","item_code", "batch", "received_qty", "mfg_date", "exp_date")
        for field in shared:
            if any(str(row.get(field) or "").strip() != str(first.get(field) or "").strip() for row in group_rows[1:]):
                raise InventoryValidationError(f"Inventory receipt {group} has inconsistent {field.replace('_', ' ').title()} values.")

        item_code = str(first.get("item_code") or "").strip()
        item = by_id.get(int(first["matched_item"])) if first.get("matched_item") else items_by_code.get(item_code)
        if item is None or not item.is_active:
            raise InventoryValidationError(f"Item Code {item_code} is no longer available for receipt.")
        try:
            child = flavours.resolve_choice(options.get(item.id, ()), first.get("matched_flavour"))
        except ValueError as exc:
            raise InventoryValidationError(f"Excel row {first['excel_row']} — {exc}") from None
        if item_code != flavours.stock_code(item,child):
            raise InventoryValidationError(f"Excel row {first['excel_row']} — Item Code changed. Preview again.")
        expected_nupco = str(first.get("nupco_code") or "").strip()
        expected_name = str(first.get("item_name") or "").strip()
        if expected_nupco and expected_nupco != item.nupco_code:
            raise InventoryValidationError(f"Inventory receipt {group}: Item identifiers no longer match the same Item Master record.")
        if expected_name and expected_name.casefold() != flavours.stock_name(item,child).casefold():
            raise InventoryValidationError(f"Inventory receipt {group}: Item identifiers no longer match the same Item Master record.")

        if expired_token:
            try:
                values = _expired_values(
                    batch=first["batch"], received_qty=first["received_qty"],
                    mfg_date=first["mfg_date"], exp_date=first["exp_date"], _import=True)
            except InventoryValidationError as exc:
                raise InventoryValidationError(f"Excel row {first['excel_row']} — {exc}") from None
        else:
            values = normalize_receipt_values(
                batch=first.get("batch"), received_qty=first.get("received_qty"),
                mfg_date=first.get("mfg_date"), exp_date=first.get("exp_date"),
            )
        allocation_payload: list[dict] = []
        seen_location_ids: set[int] = set()
        for row in group_rows:
            location_label = str(row.get("location") or "").strip()
            location: Location | None = None
            if location_label:
                matches = locations_by_display.get(location_label.casefold(), [])
                if len(matches) != 1:
                    raise InventoryValidationError(f'Location "{location_label}" is no longer available for receipt.')
                location = matches[0]
            else:
                rack = str(row.get("rack") or "").strip().upper()
                main_location = str(row.get("main_location") or "").strip()
                matches = [loc for loc in locations_by_rack.get(rack, []) if loc.main_location.casefold() == main_location.casefold()]
                if len(matches) != 1:
                    raise InventoryValidationError(f"Rack {rack} is no longer available for receipt.")
                location = matches[0]
            if not location.is_active:
                raise InventoryValidationError(f'Location "{_location_display(location)}" is no longer active.')
            if str(location.rack or "").strip() and not str(location.level or "").strip():
                raise InventoryValidationError(f'Location "{_location_display(location)}" is no longer valid for a new allocation.')
            if row.get("matched_location") and str(location.id) != row["matched_location"]:
                raise InventoryValidationError(f"Excel row {row['excel_row']} — location changed. Preview again.")
            if expired_token and (str(item.id) != row.get("matched_item")
                                  or str(location.id) != row.get("matched_location")
                                  or not location.warehouse or not location.warehouse.is_active):
                raise InventoryValidationError(f"Excel row {row['excel_row']} — item or location changed. Preview again.")
            if location.id in seen_location_ids:
                raise InventoryValidationError(f"Inventory receipt {group} contains duplicate Location {_location_display(location)}.")
            seen_location_ids.add(location.id)
            allocation_payload.append({"location_id": location.id, "quantity": row.get("location_qty")})

        try:
            normalized_allocations = normalize_allocations(allocation_payload, received_qty=values["received_qty"],
                                                        _locked_locations=locked_locations)
        except InventoryValidationError as exc:
            if expired_token:
                raise InventoryValidationError(f"Excel row {first['excel_row']} — {exc}") from None
            raise
        values["flavour_id"] = child.id if child else None
        normalized_groups.append((values, item, normalized_allocations, group))

    refs = reserve_serial_references("INT", len(normalized_groups), pad=6)
    created: list[InventoryReceipt] = []
    try:
        for (values, item, allocations, group), inventory_ref in zip(normalized_groups, refs, strict=True):
            receipt = InventoryReceipt(
                inventory_ref=inventory_ref,
                item_id=item.id,
                created_by=actor_id,
                updated_by=actor_id,
                **values,
            )
            db.session.add(receipt)
            db.session.flush()
            for allocation in allocations:
                db.session.add(InventoryReceiptLocation(
                    receipt_id=receipt.id,
                    location_id=allocation.location.id,
                    quantity=allocation.quantity,
                ))
            db.session.flush()
            if expired_token:
                record_stock_activity(receipt=receipt, activity_type="RECEIVED",
                    reason="Expired stock imported from Excel", actor_id=actor_id,
                    old_quantity=0, new_quantity=receipt.received_qty,
                    quantity_in=receipt.received_qty,
                    metadata={"expired_import_id": claim, "source_type": "DIRECT",
                              "allocations": _allocation_metadata(allocations)})
            add_audit_event(
                module="inventory",
                action="inventory_receipt_imported",
                summary=f"Inventory receipt {receipt.inventory_ref} was imported from Excel receipt block {group}.",
                entity_type="inventory_receipt",
                entity_id=receipt.id,
                reference=receipt.inventory_ref,
                metadata={
                    "import_receipt_block": group, "flavour_id":receipt.flavour_id,
                    **({"expired_import_id": claim, "excel_rows": [r["excel_row"] for r in grouped[group]]}
                       if expired_token else {}),
                    "item_id": item.id,
                    "item_code": item.item_code,
                    "batch": receipt.batch,
                    "mfg_date": receipt.mfg_date.isoformat(),
                    "exp_date": receipt.exp_date.isoformat(),
                    "source_type": "DIRECT",
                    "received_qty": int(receipt.received_qty),
                    "allocations": _allocation_metadata(allocations),
                },
                actor_id=actor_id,
            )
            created.append(receipt)
        db.session.commit()
        return created
    except IntegrityError:
        db.session.rollback()
        raise InventoryValidationError("Inventory import failed because database validation changed after preview. No rows were imported.") from None
    except Exception:
        db.session.rollback()
        raise
