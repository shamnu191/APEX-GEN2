from __future__ import annotations

from .flavour_stock import match as flavour_match
from sqlalchemy import String, cast
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding as Holding
from SIERRA_HEALTHCARE.app.core.reference_presentation import linked_text, metadata_presentation, inventory_search
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import and_, case, exists, func, literal, or_, select
from sqlalchemy.orm import joinedload, with_expression

from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_receipt_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, StockActivity
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOutLine, TransferOutReturn, TransferOutReturnLine

PHYSICAL_ACTIVITY_TYPES = (
    "STOCK_ADJUSTMENT",
    "RAW_DISPATCH",
    "RECEIVED", "WAREHOUSE_RECEIPT", "ALLOCATION_PLACEMENT", "TRANSFER_OUT",
    "TRANSFER_RETURN", "REMOVED", "RELOCATION", "DAMAGE", "ADMIN_INVENTORY_RESET", "ADMIN_ITEM_REMOVAL", "EXPIRED_CLEARANCE",
)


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
    if activity.activity_type == "STOCK_ADJUSTMENT":
        return (activity.activity_metadata or {}).get("issue_kind") or "STOCK ADJUSTMENT"
    if activity.activity_type in ("RAW_DISPATCH", "RAW_RECEIPT"):
        return "RAW MATERIAL DISPATCH" if activity.activity_type == "RAW_DISPATCH" else "RAW MATERIAL RECEIPT"
    metadata = activity.activity_metadata or {}
    key = str(activity.activity_type or "").upper()
    if key == "RECEIVED":
        if metadata.get("direct_receipt_ref"):
            return "DIRECT INVENTORY ENTRY"
        return "WAREHOUSE RECEIPT / STOCK PLACEMENT"
    if key == "WAREHOUSE_RECEIPT":
        return "WAREHOUSE RECEIPT"
    if key == "ALLOCATION_PLACEMENT":
        return "ALLOCATION / PLACEMENT"
    if key == "DAMAGE":
        return "DAMAGE"
    if key == "TRANSFER_OUT":
        return "REPLACEMENT TRANSFER OUT" if bool(metadata.get("replacement_mode")) else "TRANSFER OUT"
    if key == "TRANSFER_RETURN":
        replacement = bool(getattr(activity.transfer_out, "replacement_mode", False))
        return "REPLACEMENT TRANSFER RETURN" if replacement else "TRANSFER RETURN"
    if key == "EXPIRED_CLEARANCE":
        return "Expired Stock Clearance"
    if key == "REMOVED":
        return "STOCK REMOVAL"
    if key == "ADMIN_ITEM_REMOVAL":
        return "ADMIN ITEM REMOVAL"
    if key == "RELOCATION":
        return {"CREATE": "WAREHOUSE HOLDING", "RECONCILE": "HOLDING RECONCILIATION",
                "RELEASE": "WAREHOUSE HOLDING RELEASE", "CANCEL": "WAREHOUSE HOLDING CANCELLATION"}.get(metadata.get("holding_action"), "RELOCATION")
    if key == "UPDATED":
        return "CORRECTION"
    return key.replace("_", " ")


def movement_reference(activity: StockActivity) -> str:
    if str(activity.source_reference or "").strip():
        return linked_text(activity, str(activity.source_reference).strip())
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
    if activity.activity_type == 'RAW_DISPATCH':
        return _location_label(activity.from_location), 'Sierra Life'
    if activity.activity_type == 'RAW_RECEIPT':
        return 'Sierra Healthcare', _location_label(activity.to_location)
    metadata = activity.activity_metadata or {}
    key = str(activity.activity_type or "").upper()
    from_location = _location_label(activity.from_location)
    to_location = _location_label(activity.to_location)
    if key == "ADMIN_INVENTORY_RESET":
        return from_location or metadata.get("location") or "Pending Allocation", "Administrative Inventory Reset"
    if key == "ADMIN_ITEM_REMOVAL":
        return from_location or metadata.get("location") or "Pending Allocation", "Admin Item Removal"
    if key == "RECEIVED":
        source = "Direct Inventory Entry" if metadata.get("direct_receipt_ref") else "Warehouse Receipt / Pending Allocation"
        return source, to_location or _metadata_locations(metadata)
    if key == "WAREHOUSE_RECEIPT":
        return "Warehouse Receipt", to_location or _metadata_locations(metadata)
    if key == "ALLOCATION_PLACEMENT":
        return from_location or "Warehouse - Unallocated", to_location
    if key == "DAMAGE":
        return from_location or _metadata_locations(metadata), "Damaged / Quarantine"
    if key == "TRANSFER_OUT":
        destination = str(metadata.get("destination_name") or metadata.get("destination_type") or "External Destination").strip()
        return from_location or str(metadata.get("location") or "").strip(), destination
    if key == "TRANSFER_RETURN":
        source = "Transfer Return"
        if activity.transfer_out is not None and activity.transfer_out.destination_label:
            source = activity.transfer_out.destination_label
        return source, to_location or str(metadata.get("location") or "").strip()
    if key == "EXPIRED_CLEARANCE":
        return from_location, "Expired Stock Cleared from Warehouse"
    if key == "STOCK_ADJUSTMENT":
        if metadata.get("issue_kind"):
            return from_location, "Destruction" if metadata["issue_kind"] == "DAMAGE" else "Samples"
        return from_location or "Approved increase", to_location or "Approved decrease"
    if key == "REMOVED":
        return from_location or _metadata_locations(metadata), "Stock Removed"
    if key == "RELOCATION":
        return from_location, to_location
    if key == "UPDATED":
        locations = _metadata_locations(metadata)
        return locations or "Inventory", locations or "Inventory"
    return from_location, to_location


def directional_quantities(activity: StockActivity) -> tuple[int | None, int | None]:
    if activity.activity_type == "STOCK_ADJUSTMENT":
        return activity.quantity_in, activity.quantity_out
    qty_in = int(activity.quantity_in) if activity.quantity_in else None
    qty_out = int(activity.quantity_out) if activity.quantity_out else None
    if qty_in or qty_out:
        return qty_in, qty_out
    metadata = activity.activity_metadata or {}
    old = int(activity.old_quantity) if activity.old_quantity is not None else None
    new = int(activity.new_quantity) if activity.new_quantity is not None else None
    key = str(activity.activity_type or "").upper()
    if key == "RELOCATION":
        # One internal movement, not an external receipt or stock-out. The
        # existing company-ledger direction columns remain NULL (0071 CHECK).
        # Show the same physical quantity at From and To in the shared screen/
        # Excel projection, without adding another ledger row or stock change.
        value = metadata.get("quantity")
        if value is None and old is not None and old == new:
            value = old
        if isinstance(value, bool) or not str(value or "").isascii() or not str(value or "").isdigit():
            return None, None
        moved = int(value)
        return (moved, moved) if moved > 0 else (None, None)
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


def _current_state_expression(balances, transfer_qty, transfer_returned):
    on_hand = func.coalesce(balances.c.remaining_qty, 0)
    transferred = func.coalesce(balances.c.transferred_out_qty, 0)
    returned = func.coalesce(balances.c.returned_qty, 0)
    outstanding = func.greatest(transferred - returned, 0)
    exact_transfer_qty = func.coalesce(transfer_qty, 0)
    exact_returned = func.coalesce(transfer_returned, 0)
    is_transfer_lineage = and_(
        StockActivity.transfer_out_id.is_not(None),
        StockActivity.activity_type.in_(("TRANSFER_OUT", "TRANSFER_RETURN")),
    )
    return case(
        (balances.c.stock_removed.is_(True), literal("REMOVED")),
        (StockActivity.activity_type == "DAMAGE", literal("DAMAGED")),
        (and_(is_transfer_lineage, exact_transfer_qty > 0, exact_returned >= exact_transfer_qty), literal("RETURNED")),
        (and_(is_transfer_lineage, exact_returned > 0), literal("PARTIAL_OUT")),
        (is_transfer_lineage, literal("TRANSFERRED_OUT")),
        (and_(on_hand > 0, returned > 0, outstanding == 0), literal("RETURNED")),
        (and_(on_hand > 0, outstanding > 0), literal("PARTIAL_OUT")),
        (on_hand > 0, literal("IN_WAREHOUSE")),
        (outstanding > 0, literal("TRANSFERRED_OUT")),
        else_=literal("NO_CURRENT_STOCK"),
    )


def current_state_key(activity: StockActivity) -> str:
    on_hand = int(getattr(activity, "current_on_hand_qty", 0) or 0)
    transferred = int(getattr(activity, "current_transferred_out_qty", 0) or 0)
    returned = int(getattr(activity, "current_returned_qty", 0) or 0)
    removed = bool(getattr(activity, "current_stock_removed", False))
    exact_transfer_qty = int(getattr(activity, "current_transfer_qty", 0) or 0)
    exact_returned = int(getattr(activity, "current_transfer_returned_qty", 0) or 0)
    outstanding = max(0, transferred - returned)
    if removed:
        return "REMOVED"
    activity_key = str(activity.activity_type or "").upper()
    if activity_key == "DAMAGE":
        return "DAMAGED"
    if activity.transfer_out_id is not None and activity_key in {"TRANSFER_OUT", "TRANSFER_RETURN"}:
        if exact_transfer_qty > 0 and exact_returned >= exact_transfer_qty:
            return "RETURNED"
        if exact_returned > 0:
            return "PARTIAL_OUT"
        return "TRANSFERRED_OUT"
    if on_hand > 0 and returned > 0 and outstanding == 0:
        return "RETURNED"
    if on_hand > 0 and outstanding > 0:
        return "PARTIAL_OUT"
    if on_hand > 0:
        return "IN_WAREHOUSE"
    if outstanding > 0:
        return "TRANSFERRED_OUT"
    return "NO_CURRENT_STOCK"


def current_state_label(key: str) -> str:
    return {
        "IN_WAREHOUSE": "IN WAREHOUSE",
        "TRANSFERRED_OUT": "TRANSFERRED OUT",
        "RETURNED": "RETURNED / IN WAREHOUSE",
        "PARTIAL_OUT": "IN WAREHOUSE / PARTIAL OUT",
        "DAMAGED": "DAMAGED",
        "REMOVED": "REMOVED",
        "NO_CURRENT_STOCK": "NO CURRENT STOCK",
    }.get(str(key or "").upper(), "NO CURRENT STOCK")


def current_state_badge_class(key: str) -> str:
    return {
        "IN_WAREHOUSE": "movement-state-warehouse",
        "TRANSFERRED_OUT": "movement-state-transferred",
        "RETURNED": "movement-state-returned",
        "PARTIAL_OUT": "movement-state-partial",
        "DAMAGED": "movement-state-damaged",
        "REMOVED": "movement-state-removed",
        "NO_CURRENT_STOCK": "movement-state-neutral",
    }.get(str(key or "").upper(), "movement-state-neutral")


def movement_row(activity: StockActivity) -> dict:
    receipt = activity.receipt
    item = activity.item
    qty_in, qty_out = directional_quantities(activity)
    from_label, to_label = movement_from_to(activity)
    metadata = activity.activity_metadata or {}
    state_key = current_state_key(activity)
    return {
        "id": int(activity.id),
        "activity_ref": activity.activity_ref,
        "date": activity.created_at,
        "po": activity.purchase_order.po_ref if activity.purchase_order else "",
        "inventory_id": int(receipt.id) if receipt is not None else None,
        "inventory_ref": receipt.display_reference if receipt is not None else (metadata.get("inbound_receipt_ref") or "Pending Allocation"),
        "item_id": int(activity.item_id),
        "item_code": receipt.stock_code if receipt and receipt.flavour_id else metadata.get("item_code") or item.item_code,
        "nupco": item.nupco_code or "",
        "item_name": receipt.stock_name if receipt and receipt.flavour_id else metadata.get("item_name") or item.item_name,
        "batch": metadata.get("batch") or (receipt.batch if receipt is not None else ""),
        "mfg": metadata.get("mfg") or (str(receipt.mfg_date) if receipt is not None else ""),
        "exp": metadata.get("exp") or (str(receipt.exp_date) if receipt is not None else ""),
        "from": from_label,
        "to": to_label,
        "movement_type": movement_type_label(activity),
        "current_state_key": state_key,
        "current_state": current_state_label(state_key),
        "current_state_class": current_state_badge_class(state_key),
        "qty_in": qty_in,
        "qty_out": qty_out,
        "move_qty": int(metadata.get("quantity") or 0) if str(activity.activity_type or "").upper() in {"RELOCATION", "ALLOCATION_PLACEMENT"} else None,
        "reference": movement_reference(activity),
        "done_by": activity.actor.username if activity.actor else "System / former user",
        "remark": linked_text(activity, activity.reason),
        "transfer_ref": activity.transfer_out.transfer_ref if activity.transfer_out else (metadata.get("transfer_ref") or ""),
        "return_ref": activity.transfer_return.return_ref if activity.transfer_return else (metadata.get("return_ref") or ""),
        "replacement_for_item": metadata.get("replacement_original_item_name") or "",
        "replacement_for_item_code": metadata.get("replacement_original_item_code") or "",
        "replacement_for_qty": metadata.get("replacement_original_qty") or None,
        "metadata": metadata_presentation(metadata),
    }


def movement_statement(*, filters: dict | None = None,activity_ids=None,include_current=True):
    filters = filters or {}
    current=include_current or bool(filters.get('current_state'))
    receipt_ids=select(StockActivity.inventory_receipt_id).where(StockActivity.id.in_(activity_ids)) if activity_ids is not None else None
    balances = inventory_receipt_balance_subquery("movement_current_receipt_balance",receipt_ids=receipt_ids if current else [],include_reservations=False)
    transfer_qty = (
        select(func.coalesce(func.sum(TransferOutLine.quantity), 0))
        .where(TransferOutLine.transfer_out_id == StockActivity.transfer_out_id)
        .correlate(StockActivity)
        .scalar_subquery()
    )
    transfer_returned = (
        select(func.coalesce(func.sum(TransferOutReturnLine.return_qty), 0))
        .select_from(TransferOutReturnLine)
        .join(TransferOutReturn, TransferOutReturn.id == TransferOutReturnLine.return_id)
        .where(
            TransferOutReturn.transfer_out_id == StockActivity.transfer_out_id,
            TransferOutReturn.status == "Confirmed",
        )
        .correlate(StockActivity)
        .scalar_subquery()
    )
    state_expr = _current_state_expression(balances, transfer_qty, transfer_returned)
    stmt = (
        select(StockActivity)
        .outerjoin(InventoryReceipt, InventoryReceipt.id == StockActivity.inventory_receipt_id)
        .join(Item, Item.id == StockActivity.item_id)
        .outerjoin(User, User.id == StockActivity.performed_by)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == StockActivity.purchase_order_id)
        .outerjoin(balances, balances.c.receipt_id == StockActivity.inventory_receipt_id)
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
            with_expression(StockActivity.current_on_hand_qty, func.coalesce(balances.c.remaining_qty, 0)),
            with_expression(StockActivity.current_transferred_out_qty, func.coalesce(balances.c.transferred_out_qty, 0)),
            with_expression(StockActivity.current_returned_qty, func.coalesce(balances.c.returned_qty, 0)),
            with_expression(StockActivity.current_stock_removed, func.coalesce(balances.c.stock_removed, False)),
            with_expression(StockActivity.current_transfer_qty, transfer_qty),
            with_expression(StockActivity.current_transfer_returned_qty, transfer_returned),
        )
    )

    inventory_id = filters.get("inventory_id")
    if activity_ids is not None:
        stmt=stmt.where(StockActivity.id.in_(activity_ids))
    if inventory_id:
        stmt = stmt.where(StockActivity.inventory_receipt_id == int(inventory_id))
    po = str(filters.get("po") or "").strip()
    if po:
        stmt = stmt.where(PurchaseOrder.po_ref.ilike(f"%{po}%"))
    item = str(filters.get("item") or "").strip()
    if item:
        pattern = f"%{item}%"
        stmt = stmt.where(or_(flavour_match(pattern), Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))))
    supplier_id = filters.get("supplier_id")
    if supplier_id:
        stmt = stmt.where(Item.supplier_id == int(supplier_id))
    warehouse_id = filters.get("warehouse_id")
    if warehouse_id:
        warehouse_locations = select(Location.id).where(Location.warehouse_id == int(warehouse_id))
        current_receipt_in_warehouse = exists(
            select(InventoryReceiptLocation.id)
            .join(Location, Location.id == InventoryReceiptLocation.location_id)
            .where(
                InventoryReceiptLocation.receipt_id == StockActivity.inventory_receipt_id,
                Location.warehouse_id == int(warehouse_id),
            )
        )
        stmt = stmt.where(or_(
            StockActivity.from_location_id.in_(warehouse_locations),
            StockActivity.to_location_id.in_(warehouse_locations),
            current_receipt_in_warehouse,
        ))
    batch = str(filters.get("batch") or "").strip()
    if batch:
        stmt = stmt.where(InventoryReceipt.batch.ilike(f"%{batch}%"))
    movement_type = str(filters.get("movement_type") or "").strip().upper()
    if movement_type:
        issue = StockActivity.activity_metadata["issue_kind"].astext
        if movement_type in ("DAMAGE", "SAMPLES"):
            stmt = stmt.where(or_(StockActivity.activity_type == movement_type,
                and_(StockActivity.activity_type == "STOCK_ADJUSTMENT", issue == movement_type)))
        elif movement_type == "STOCK_ADJUSTMENT":
            stmt = stmt.where(StockActivity.activity_type == movement_type, issue.is_(None))
        else:
            stmt = stmt.where(StockActivity.activity_type == movement_type)
    current_state = str(filters.get("current_state") or "").strip().upper()
    if current_state:
        stmt = stmt.where(state_expr == current_state)
    reference = str(filters.get("reference") or "").strip()
    if reference:
        pattern = f"%{reference}%"
        stmt = stmt.where(or_(
            StockActivity.source_reference.ilike(pattern),
            inventory_search(InventoryReceipt.inventory_ref, pattern),
            select(Holding.id).where(
                cast(Holding.id,String)==StockActivity.activity_metadata["holding_id"].as_string(),
                Holding.display_reference.ilike(pattern)).correlate(StockActivity).exists(),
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
