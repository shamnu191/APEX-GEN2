from __future__ import annotations

from sqlalchemy import case, exists, func, or_, select

from SIERRA_LIFE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_LIFE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval
from SIERRA_LIFE.app.modules.items.models import Item, MeasurementUnit
from SIERRA_LIFE.app.modules.locations.models import Location, LOCATION_KIND_PHYSICAL, LOCATION_KIND_AISLE
from SIERRA_LIFE.app.modules.locations.selection import approved_aisle_clause
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder


def _escape_ilike(value: str) -> str:
    return str(value or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def current_stock_by_location_subquery(name: str = "warehouse_map_current_stock", location_ids=None):
    """Aggregate canonical CURRENT Inventory remaining quantity by exact location_id.

    The quantity formula remains centralized in inventory_location_balance_subquery.
    This wrapper only excludes receipts already removed by the existing Inventory
    removal workflow and aggregates positive current stock by operational Location.
    """
    ids = [int(value) for value in (location_ids or [])]
    allocation_ids = select(InventoryReceiptLocation.id).where(InventoryReceiptLocation.location_id.in_(ids)) if ids else None
    balances = inventory_location_balance_subquery(f"{name}_balances", allocation_ids=allocation_ids, include_reservations=False)
    removed = exists(
        select(1)
        .select_from(InventoryStockRemoval)
        .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
    )
    stmt = (
        select(
            balances.c.location_id.label("location_id"),
            func.sum(balances.c.remaining_qty).label("remaining_qty"),
        )
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .where(~removed, balances.c.remaining_qty > 0)
    )
    ids = [int(value) for value in (location_ids or [])]
    if ids:
        stmt = stmt.where(balances.c.location_id.in_(ids))
    return stmt.group_by(balances.c.location_id).subquery(name)


def direct_location_statement(warehouse_id: int):
    """Return ACTIVE exact operational Locations for direct Rack + Level rendering."""
    return (
        select(
            Location.id.label("location_id"),
            Location.location_ref,
            Location.main_location,
            Location.rack,
            Location.level,
        )
        .select_from(Location)
        .where(
            Location.is_active.is_(True),
            Location.location_kind == LOCATION_KIND_PHYSICAL,
            Location.level.is_not(None),
            func.btrim(Location.level) != "",
            func.btrim(Location.rack) != "",
            Location.warehouse_id == int(warehouse_id),
        )
        .order_by(Location.rack.asc(), Location.level.asc(), Location.id.asc())
    )


def direct_location_stock_statement(location_ids):
    """Return one canonical remaining-stock aggregate per relevant exact Location ID."""
    ids = [int(value) for value in (location_ids or [])]
    if not ids:
        return select(Location.id.label("location_id"), Location.id.label("remaining_qty")).where(False)
    stock = current_stock_by_location_subquery("warehouse_map_direct_layout_stock", ids)
    return select(stock.c.location_id, stock.c.remaining_qty)


def stock_details_statement(location_id: int, search_text: str | None = None, *, physical=False):
    # Keep the map's lot availability and reservations identical to Inventory.
    from ..inventory.stock_display import stock_display
    receipts = select(InventoryReceiptLocation.receipt_id).where(InventoryReceiptLocation.location_id == int(location_id))
    balances = stock_display("warehouse_map_location_detail_balance", receipt_ids=receipts)
    removed = exists(
        select(1)
        .select_from(InventoryStockRemoval)
        .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
    )
    stmt = (
        select(
            balances.c.allocation_id.label("inventory_allocation_id"),
            InventoryReceipt.id.label("inventory_receipt_id"),
            InventoryReceipt.inventory_ref,
            balances.c.raw_lot_id,
            case((balances.c.raw_lot_id.is_not(None), func.coalesce(Item.uom_id,-1)),else_=0).label("unit_key"),
            case((balances.c.raw_lot_id.is_not(None), func.coalesce(MeasurementUnit.display_label, '—')),
                 else_='pcs').label("stock_uom"),
            Item.id.label("item_id"),
            Item.item_code,
            Item.nupco_code,
            Item.item_name,
            Item.product_image_path,
            InventoryReceipt.batch,
            balances.c.remaining_qty.label("remaining_qty"),
            balances.c.booking_allocated_qty.label("booking_allocated_qty"),
            balances.c.on_hold_qty.label("on_hold_qty"),
            balances.c.warehouse_held_qty.label("warehouse_held_qty"),
            balances.c.available_qty.label("available_qty"),
            InventoryReceipt.mfg_date,
            InventoryReceipt.exp_date,
            PurchaseOrder.po_ref,
        )
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .outerjoin(MeasurementUnit, MeasurementUnit.id == Item.uom_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InventoryReceipt.purchase_order_id)
        .where(
            balances.c.location_id == int(location_id),
            ~removed,
            balances.c.remaining_qty > 0,
        )
    )
    raw = str(search_text or "").strip()
    if raw:
        escaped = _escape_ilike(raw)
        pattern = f"%{escaped}%"
        exact = raw.upper()
        preview_rank = case(
            (func.upper(func.btrim(InventoryReceipt.batch)) == exact, 0),
            (func.upper(func.btrim(Item.item_code)) == exact, 0),
            (func.upper(func.btrim(Item.nupco_code)) == exact, 0),
            (func.upper(func.btrim(Item.item_name)) == exact, 0),
            (or_(
                Item.item_code.ilike(pattern, escape="\\"),
                Item.nupco_code.ilike(pattern, escape="\\"),
                Item.item_name.ilike(pattern, escape="\\"),
                InventoryReceipt.batch.ilike(pattern, escape="\\"),
            ), 1),
            else_=2,
        )
        stmt = stmt.order_by(preview_rank.asc())
    return stmt.order_by(Item.item_code.asc(), InventoryReceipt.exp_date.asc(), InventoryReceipt.batch.asc(), InventoryReceipt.id.asc())


def stock_search_statement(search_text: str, warehouse_id: int, *, limit: int = 101):
    """Find current stock or active locations, including empty shelves, in this warehouse."""
    raw = str(search_text or "").strip()
    normalized = raw.upper()
    pattern = f"%{_escape_ilike(raw)}%"
    allocation_ids = select(InventoryReceiptLocation.id).join(Location, Location.id == InventoryReceiptLocation.location_id).where(Location.warehouse_id == int(warehouse_id))
    balances = inventory_location_balance_subquery("warehouse_map_search_balance", allocation_ids=allocation_ids, include_reservations=False)
    removed = exists(
        select(1)
        .select_from(InventoryStockRemoval)
        .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
    )

    match_filter = or_(
        Item.item_code.ilike(pattern, escape="\\"),
        Item.nupco_code.ilike(pattern, escape="\\"),
        Item.item_name.ilike(pattern, escape="\\"),
        InventoryReceipt.batch.ilike(pattern, escape="\\"),
    )
    match_rank = case(
        (func.upper(func.btrim(Item.item_code)) == normalized, 0),
        (func.upper(func.btrim(Item.nupco_code)) == normalized, 1),
        (func.upper(func.btrim(InventoryReceipt.batch)) == normalized, 2),
        (func.upper(func.btrim(Item.item_name)) == normalized, 3),
        else_=4,
    )

    location_match = or_(
        Location.location_ref.ilike(pattern, escape="\\"),
        func.concat(Location.rack, "-", Location.level).ilike(pattern, escape="\\"),
        Location.aisle_name.ilike(pattern, escape="\\"),
    )
    matches = (select(balances.c.location_id, func.sum(balances.c.remaining_qty).label("matching_qty"),
                      func.min(match_rank).label("match_rank"))
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(Location, Location.id == balances.c.location_id)
        .where(~removed, balances.c.remaining_qty > 0, or_(match_filter, location_match))
        .group_by(balances.c.location_id).subquery("map_locations"))
    return (select(Location.id.label("location_id"), Location.location_ref, Location.main_location,
                   Location.rack, Location.level, Location.location_kind, Location.aisle_name,
                   func.coalesce(matches.c.matching_qty, 0).label("matching_qty"))
        .select_from(Location)
        .outerjoin(matches, matches.c.location_id == Location.id)
        .where(Location.warehouse_id == int(warehouse_id), Location.is_active.is_(True),
               or_((Location.location_kind == LOCATION_KIND_PHYSICAL) & (func.btrim(Location.level) != "") & (func.btrim(Location.rack) != ""),
                   Location.location_kind == LOCATION_KIND_AISLE),
               or_(location_match, matches.c.location_id.is_not(None)))
        .order_by(case((func.upper(func.btrim(Location.location_ref)) == normalized, -2),
                       (location_match, -1), else_=matches.c.match_rank),
                  Location.rack, Location.level, Location.id)
        .limit(max(1, int(limit))))



def warehouse_location_report_stock_statement(warehouse_id: int):
    """Current positive stock detail for the location report using canonical balances."""
    allocation_ids = select(InventoryReceiptLocation.id).join(Location, Location.id == InventoryReceiptLocation.location_id).where(Location.warehouse_id == int(warehouse_id))
    balances = inventory_location_balance_subquery("warehouse_location_report_balance", allocation_ids=allocation_ids, include_reservations=False)
    removed = exists(
        select(1)
        .select_from(InventoryStockRemoval)
        .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
    )
    return (
        select(
            Location.id.label("location_id"),
            Location.main_location,
            Location.rack,
            Location.level,
            Item.item_code,
            Item.item_name,
            InventoryReceipt.batch,
            balances.c.remaining_qty.label("current_qty"),
            InventoryReceipt.mfg_date,
            InventoryReceipt.exp_date,
        )
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(Location, Location.id == balances.c.location_id)
        .where(
            ~removed,
            balances.c.remaining_qty > 0,
            Location.is_active.is_(True),
            Location.warehouse_id == int(warehouse_id),
            or_(
                (Location.location_kind == LOCATION_KIND_PHYSICAL) & Location.level.is_not(None)
                & (func.btrim(Location.level) != "") & (func.btrim(Location.rack) != ""),
                approved_aisle_clause(),
            ),
        )
        .order_by(Location.rack.asc(), Location.level.asc(), Item.item_code.asc(), InventoryReceipt.exp_date.asc(), InventoryReceipt.batch.asc(), InventoryReceipt.id.asc())
    )
