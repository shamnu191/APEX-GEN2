from __future__ import annotations

from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import joinedload

from app.core.models import User
from app.modules.inventory.models import InventoryReceipt, StockActivity
from app.modules.items.models import Item
from app.modules.locations.models import Location
from app.modules.locations.display import location_display_name
from app.modules.procurement.models import PurchaseOrder

PHYSICAL_ACTIVITY_TYPES = ("RECEIVED", "TRANSFER_OUT", "TRANSFER_RETURN", "REMOVED", "RELOCATION")


def _location_label(location) -> str:
    return location_display_name(location)


def _metadata_locations(metadata: dict) -> str:
    labels: list[str] = []
    for row in metadata.get("allocations") or []:
        label = str(row.get("location") or "").strip()
        if label and label not in labels:
            labels.append(label)
    return ", ".join(labels)


def movement_type_label(activity: StockActivity) -> str:
    metadata = activity.activity_metadata or {}
    key = str(activity.activity_type or "").upper()
    if key == "RECEIVED":
        if metadata.get("direct_receipt_ref"):
            return "DIRECT INVENTORY ENTRY"
        return "WAREHOUSE RECEIPT / STOCK PLACEMENT"
    if key == "TRANSFER_OUT":
        return "REPLACEMENT TRANSFER OUT" if bool(metadata.get("replacement_mode")) else "TRANSFER OUT"
    if key == "TRANSFER_RETURN":
        replacement = bool(getattr(activity.transfer_out, "replacement_mode", False))
        return "REPLACEMENT TRANSFER RETURN" if replacement else "TRANSFER RETURN"
    if key == "REMOVED":
        return "STOCK REMOVAL"
    if key == "RELOCATION":
        return "RELOCATION"
    if key == "UPDATED":
        return "CORRECTION"
    return key.replace("_", " ")


def movement_reference(activity: StockActivity) -> str:
    if str(activity.source_reference or "").strip():
        return str(activity.source_reference).strip()
    metadata = activity.activity_metadata or {}
    for key in (
        "return_ref", "transfer_ref", "direct_receipt_ref", "inbound_receipt_ref",
        "warehouse_receipt_ref", "damage_report_ref", "removal_ref",
    ):
        value = str(metadata.get(key) or "").strip()
        if value:
            return value
    if activity.transfer_return is not None:
        return activity.transfer_return.return_ref
    if activity.transfer_out is not None:
        return activity.transfer_out.transfer_ref
    if activity.warehouse_receipt is not None:
        return activity.warehouse_receipt.receipt_ref
    return activity.activity_ref


def movement_from_to(activity: StockActivity) -> tuple[str, str]:
    metadata = activity.activity_metadata or {}
    key = str(activity.activity_type or "").upper()
    from_location = _location_label(activity.from_location)
    to_location = _location_label(activity.to_location)
    if key == "RECEIVED":
        source = "Direct Inventory Entry" if metadata.get("direct_receipt_ref") else "Warehouse Receipt / Pending Allocation"
        return source, to_location or _metadata_locations(metadata)
    if key == "TRANSFER_OUT":
        destination = str(metadata.get("destination_name") or metadata.get("destination_type") or "External Destination").strip()
        return from_location or str(metadata.get("location") or "").strip(), destination
    if key == "TRANSFER_RETURN":
        source = "Transfer Return"
        if activity.transfer_out is not None and activity.transfer_out.destination_label:
            source = activity.transfer_out.destination_label
        return source, to_location or str(metadata.get("location") or "").strip()
    if key == "REMOVED":
        return from_location or _metadata_locations(metadata), "Stock Removed"
    if key == "RELOCATION":
        return from_location, to_location
    if key == "UPDATED":
        locations = _metadata_locations(metadata)
        return locations or "Inventory", locations or "Inventory"
    return from_location, to_location


def directional_quantities(activity: StockActivity) -> tuple[int | None, int | None]:
    qty_in = int(activity.quantity_in) if activity.quantity_in else None
    qty_out = int(activity.quantity_out) if activity.quantity_out else None
    if qty_in or qty_out:
        return qty_in, qty_out
    metadata = activity.activity_metadata or {}
    old = int(activity.old_quantity) if activity.old_quantity is not None else None
    new = int(activity.new_quantity) if activity.new_quantity is not None else None
    key = str(activity.activity_type or "").upper()
    if key in {"RECEIVED", "TRANSFER_RETURN"}:
        value = int(metadata.get("quantity") or ((new - old) if old is not None and new is not None else (new or 0)) or 0)
        return (value or None), None
    if key in {"TRANSFER_OUT", "REMOVED"}:
        value = int(metadata.get("quantity") or metadata.get("quantity_removed") or ((old - new) if old is not None and new is not None else (old or 0)) or 0)
        return None, (value or None)
    if key == "UPDATED" and old is not None and new is not None:
        if new > old:
            return new - old, None
        if old > new:
            return None, old - new
    return None, None


def movement_row(activity: StockActivity) -> dict:
    receipt = activity.receipt
    item = activity.item
    qty_in, qty_out = directional_quantities(activity)
    from_label, to_label = movement_from_to(activity)
    metadata = activity.activity_metadata or {}
    return {
        "id": int(activity.id),
        "activity_ref": activity.activity_ref,
        "date": activity.created_at,
        "po": activity.purchase_order.po_ref if activity.purchase_order else "",
        "inventory_id": int(receipt.id),
        "inventory_ref": receipt.inventory_ref,
        "item_id": int(activity.item_id),
        "item_code": metadata.get("item_code") or item.item_code,
        "nupco": item.nupco_code or "",
        "item_name": metadata.get("item_name") or item.item_name,
        "batch": metadata.get("batch") or receipt.batch,
        "from": from_label,
        "to": to_label,
        "movement_type": movement_type_label(activity),
        "qty_in": qty_in,
        "qty_out": qty_out,
        "move_qty": int(metadata.get("quantity") or 0) if str(activity.activity_type or "").upper() == "RELOCATION" else None,
        "reference": movement_reference(activity),
        "done_by": activity.actor.username if activity.actor else "System / former user",
        "remark": activity.reason,
        "transfer_ref": activity.transfer_out.transfer_ref if activity.transfer_out else (metadata.get("transfer_ref") or ""),
        "return_ref": activity.transfer_return.return_ref if activity.transfer_return else (metadata.get("return_ref") or ""),
        "replacement_for_item": metadata.get("replacement_original_item_name") or "",
        "replacement_for_item_code": metadata.get("replacement_original_item_code") or "",
        "replacement_for_qty": metadata.get("replacement_original_qty") or None,
        "metadata": metadata,
    }


def movement_statement(*, filters: dict | None = None):
    filters = filters or {}
    stmt = (
        select(StockActivity)
        .join(InventoryReceipt, InventoryReceipt.id == StockActivity.inventory_receipt_id)
        .join(Item, Item.id == StockActivity.item_id)
        .outerjoin(User, User.id == StockActivity.performed_by)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == StockActivity.purchase_order_id)
        .where(or_(
            StockActivity.activity_type.in_(PHYSICAL_ACTIVITY_TYPES),
            and_(
                StockActivity.activity_type == "UPDATED",
                or_(StockActivity.quantity_in.is_not(None), StockActivity.quantity_out.is_not(None)),
            ),
        ))
        .options(
            joinedload(StockActivity.receipt).joinedload(InventoryReceipt.item),
            joinedload(StockActivity.item),
            joinedload(StockActivity.actor),
            joinedload(StockActivity.purchase_order),
            joinedload(StockActivity.warehouse_receipt),
            joinedload(StockActivity.from_location).joinedload(Location.warehouse),
            joinedload(StockActivity.to_location).joinedload(Location.warehouse),
            joinedload(StockActivity.transfer_out),
            joinedload(StockActivity.transfer_return),
        )
    )

    inventory_id = filters.get("inventory_id")
    if inventory_id:
        stmt = stmt.where(StockActivity.inventory_receipt_id == int(inventory_id))
    po = str(filters.get("po") or "").strip()
    if po:
        stmt = stmt.where(PurchaseOrder.po_ref.ilike(f"%{po}%"))
    item = str(filters.get("item") or "").strip()
    if item:
        pattern = f"%{item}%"
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern)))
    batch = str(filters.get("batch") or "").strip()
    if batch:
        stmt = stmt.where(InventoryReceipt.batch.ilike(f"%{batch}%"))
    movement_type = str(filters.get("movement_type") or "").strip().upper()
    if movement_type:
        stmt = stmt.where(StockActivity.activity_type == movement_type)
    reference = str(filters.get("reference") or "").strip()
    if reference:
        pattern = f"%{reference}%"
        stmt = stmt.where(or_(
            StockActivity.source_reference.ilike(pattern),
            StockActivity.activity_ref.ilike(pattern),
        ))
    user = str(filters.get("user") or "").strip()
    if user:
        stmt = stmt.where(User.username.ilike(f"%{user}%"))

    business_tz = ZoneInfo(current_app.config.get("APP_TIMEZONE", "Asia/Riyadh"))
    date_from = str(filters.get("date_from") or "").strip()
    date_to = str(filters.get("date_to") or "").strip()
    if date_from:
        start = datetime.combine(datetime.strptime(date_from, "%Y-%m-%d").date(), time.min, business_tz)
        stmt = stmt.where(StockActivity.created_at >= start.astimezone(timezone.utc))
    if date_to:
        end = datetime.combine(datetime.strptime(date_to, "%Y-%m-%d").date(), time.max, business_tz)
        stmt = stmt.where(StockActivity.created_at <= end.astimezone(timezone.utc))

    return stmt.order_by(StockActivity.created_at.desc(), StockActivity.id.desc())
