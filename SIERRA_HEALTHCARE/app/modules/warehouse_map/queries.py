from __future__ import annotations

from ..items.models import ItemFlavour as F
from sqlalchemy import case, exists, func, or_, select

from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery, inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_PHYSICAL, LOCATION_KIND_AISLE, LOCATION_KIND_HOLDING
from SIERRA_HEALTHCARE.app.modules.locations.selection import approved_aisle_clause
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder


def _escape_ilike(value: str) -> str:
    return str(value or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def current_stock_by_location_subquery(name: str = "warehouse_map_current_stock", location_ids=None, *, physical_occupancy=True):
    """Aggregate canonical CURRENT Inventory remaining quantity by exact location_id.

    The quantity formula remains centralized in operational_location_balance_subquery.
    This wrapper only excludes receipts already removed by the existing Inventory
    removal workflow and aggregates positive current stock by operational Location.
    """
    ids = [int(value) for value in (location_ids or [])]
    allocation_ids=select(InventoryReceiptLocation.id).where(InventoryReceiptLocation.location_id.in_(ids)) if ids else None
    balances = (inventory_location_balance_subquery if physical_occupancy else operational_location_balance_subquery)(f"{name}_balances",allocation_ids=allocation_ids,include_reservations=False)
    removed = exists(
        select(1)
        .select_from(InventoryStockRemoval)
        .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
    )
    stmt = (
        select(
            balances.c.location_id.label("location_id"),
            func.sum(balances.c.remaining_qty).label("remaining_qty"),
            # Use the same physical balances and expiry boundary as the details
            # panel. No per-shelf lookups or reservation deductions are needed.
            func.sum(case(
                (InventoryReceipt.exp_date < business_today(), balances.c.remaining_qty),
                else_=0,
            )).label("expired_qty"),
        )
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .where(~removed, balances.c.remaining_qty > 0)
    )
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


def direct_location_stock_statement(location_ids, *, physical_occupancy=True):
    """Return one canonical remaining-stock aggregate per relevant exact Location ID."""
    ids = [int(value) for value in (location_ids or [])]
    if not ids:
        return select(
            Location.id.label("location_id"), Location.id.label("remaining_qty"),
            Location.id.label("expired_qty"),
        ).where(False)
    stock = current_stock_by_location_subquery("warehouse_map_direct_layout_stock", ids, physical_occupancy=physical_occupancy)
    return select(stock.c.location_id, stock.c.remaining_qty, stock.c.expired_qty)


def stock_details_statement(location_id: int, search_text: str | None = None, *, physical=True):
    allocation_ids=select(InventoryReceiptLocation.id).where(InventoryReceiptLocation.location_id==int(location_id))
    balances = (inventory_location_balance_subquery if physical else operational_location_balance_subquery)("warehouse_map_location_detail_balance",allocation_ids=allocation_ids)
    removed = exists(
        select(1)
        .select_from(InventoryStockRemoval)
        .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
    )
    stmt = (
        select(
            balances.c.allocation_id.label("inventory_allocation_id"),
            InventoryReceipt.id.label("inventory_receipt_id"),
            Item.item_name.label("parent_name"), Item.item_code.label("parent_code"), F.name.label("flavour"),
            InventoryReceipt.display_reference.label("inventory_ref"),
            func.coalesce(Item.stock_uom, InventoryReceipt.stock_uom, "H87").label("stock_unit"),
            Item.id.label("item_id"),
            func.coalesce(F.code,Item.item_code).label('item_code'),
            Item.nupco_code,
            (Item.item_name+func.coalesce(' — '+F.name,'')).label('item_name'),
            Item.product_image_path,
            InventoryReceipt.batch,
            balances.c.remaining_qty.label("remaining_qty"),
            balances.c.booking_allocated_qty.label("booking_allocated_qty"),
            balances.c.on_hold_qty.label("on_hold_qty"),
            balances.c.warehouse_held_qty.label("warehouse_held_qty"), balances.c.damage_qty, balances.c.sample_qty,
            balances.c.direct_allocated_qty.label("direct_allocated_qty"),
            balances.c.available_qty.label("available_qty"),
            case((InventoryReceipt.exp_date < business_today(), balances.c.remaining_qty), else_=0).label("expired_qty"),
            case((InventoryReceipt.exp_date < business_today(), 0), else_=balances.c.remaining_qty).label("current_stock_qty"),
            InventoryReceipt.sfda_status,
            InventoryReceipt.stock_issue_status,
            InventoryReceipt.mfg_date,
            InventoryReceipt.exp_date,
            PurchaseOrder.po_ref,
        )
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id).outerjoin(F,F.id==InventoryReceipt.flavour_id)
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
                F.code.ilike(pattern), F.name.ilike(pattern), Item.item_code.ilike(pattern, escape="\\"),
                (Item.nupco_code.ilike(pattern, escape="\\") | Item.nupco_shared_code.ilike(pattern, escape="\\")),
                Item.item_name.ilike(pattern, escape="\\"),
                InventoryReceipt.batch.ilike(pattern, escape="\\"),
            ), 1),
            else_=2,
        )
        stmt = stmt.order_by(preview_rank.asc())
    return stmt.order_by(Item.item_code.asc(), InventoryReceipt.exp_date.asc(), InventoryReceipt.batch.asc(), InventoryReceipt.id.asc())


def stock_search_statement(search_text: str, warehouse_id: int, *, limit: int | None = None, include_holding: bool = False):
    """Compact actual-location results, including an empty location-reference match.

    Scope the ledger to matching allocations in this warehouse before computing
    physical balances. The response contains one identity per location, never
    every item's batches or historical movements. Expired physical stock still
    occupies its location; this read does not authorize inventory transactions.
    """
    raw = str(search_text or "").strip()
    normalized = raw.upper()
    pattern = f"%{_escape_ilike(raw)}%"
    location_match = or_(
        Location.location_ref.ilike(pattern, escape="\\"),
        func.concat(Location.rack, "-", Location.level).ilike(pattern, escape="\\"),
        Location.aisle_name.ilike(pattern, escape="\\"),
        Location.holding_name.ilike(pattern, escape="\\"),
    )
    stock_match = or_(
        F.code.ilike(pattern), F.name.ilike(pattern), Item.item_code.ilike(pattern, escape="\\"),
        (Item.nupco_code.ilike(pattern, escape="\\") | Item.nupco_shared_code.ilike(pattern, escape="\\")),
        Item.item_name.ilike(pattern, escape="\\"),
        InventoryReceipt.batch.ilike(pattern, escape="\\"),
    )
    match_rank = case(
        (func.upper(func.btrim(Location.location_ref)) == normalized, -1),
        (func.upper(func.btrim(Item.item_code)) == normalized, 0),
        (func.upper(func.btrim(Item.nupco_code)) == normalized, 1),
        (func.upper(func.btrim(InventoryReceipt.batch)) == normalized, 2),
        (func.upper(func.btrim(Item.item_name)) == normalized, 3),
        else_=4,
    )

    allowed_kinds = (LOCATION_KIND_AISLE, LOCATION_KIND_HOLDING) if include_holding else (LOCATION_KIND_AISLE,)
    allocation_ids = (select(InventoryReceiptLocation.id)
        .join(Location, Location.id == InventoryReceiptLocation.location_id)
        .join(InventoryReceipt, InventoryReceipt.id == InventoryReceiptLocation.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id).outerjoin(F,F.id==InventoryReceipt.flavour_id)
        .where(Location.warehouse_id == int(warehouse_id), Location.is_active.is_(True),
               Location.location_kind != LOCATION_KIND_HOLDING if not include_holding else True,
               or_(location_match, stock_match)))
    balances = inventory_location_balance_subquery("warehouse_map_search_balance", allocation_ids=allocation_ids, include_reservations=False)
    matches = (select(balances.c.location_id,
                      func.sum(balances.c.remaining_qty).label("matching_qty"),
                      func.min(match_rank).label("match_rank"))
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id).outerjoin(F,F.id==InventoryReceipt.flavour_id)
        .join(Location, Location.id == balances.c.location_id)
        .where(balances.c.remaining_qty > 0)
        .group_by(balances.c.location_id).subquery("warehouse_location_matches"))
    statement = (
        select(
            Location.id.label("location_id"),
            Location.location_ref,
            Location.main_location,
            Location.rack,
            Location.level,
            Location.location_kind, Location.aisle_name, Location.holding_name,
            func.coalesce(matches.c.matching_qty, 0).label("matching_qty"),
            func.coalesce(matches.c.match_rank, -1).label("match_rank"),
        )
        .select_from(Location)
        .outerjoin(matches, matches.c.location_id == Location.id)
        .where(
            Location.is_active.is_(True),
            or_(
                (Location.location_kind == LOCATION_KIND_PHYSICAL) & Location.level.is_not(None) & (func.btrim(Location.level) != "") & (func.btrim(Location.rack) != ""),
                Location.location_kind.in_(allowed_kinds),
            ),
            Location.warehouse_id == int(warehouse_id),
            or_(location_match, matches.c.location_id.is_not(None)),
        )
        .order_by(
            func.coalesce(matches.c.match_rank, -1).asc(),
            Location.rack.asc(),
            Location.level.asc(),
            Location.id.asc(),
        )
    )
    return statement.limit(max(1, int(limit))) if limit is not None else statement


def warehouse_location_report_stock_statement(warehouse_id: int, *, include_holding: bool = False):
    """Current positive stock detail for the location report using canonical balances."""
    allocation_ids=select(InventoryReceiptLocation.id).join(Location,Location.id==InventoryReceiptLocation.location_id).where(Location.warehouse_id==int(warehouse_id))
    balances = inventory_location_balance_subquery("warehouse_location_report_balance",allocation_ids=allocation_ids)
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
            Location.location_ref,
            func.coalesce(F.code,Item.item_code).label('item_code'),
            Item.nupco_code,
            (Item.item_name+func.coalesce(' — '+F.name,'')).label('item_name'),
            InventoryReceipt.batch,
            balances.c.remaining_qty.label("current_qty"),
            balances.c.available_qty,
            balances.c.booking_allocated_qty,
            balances.c.on_hold_qty,
            balances.c.warehouse_held_qty, balances.c.damage_qty, balances.c.sample_qty,
            balances.c.direct_allocated_qty,
            case((InventoryReceipt.exp_date < business_today(), balances.c.remaining_qty), else_=0).label("expired_qty"),
            InventoryReceipt.mfg_date,
            InventoryReceipt.exp_date,
        )
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id).outerjoin(F,F.id==InventoryReceipt.flavour_id)
        .join(Location, Location.id == balances.c.location_id)
        .where(
            ~removed,
            balances.c.remaining_qty > 0,
            Location.is_active.is_(True),
            Location.warehouse_id == int(warehouse_id),
            Location.location_kind.in_((LOCATION_KIND_PHYSICAL, LOCATION_KIND_AISLE, LOCATION_KIND_HOLDING) if include_holding else (LOCATION_KIND_PHYSICAL, LOCATION_KIND_AISLE)),
        )
        .order_by(Location.rack.asc(), Location.level.asc(), Item.item_code.asc(), InventoryReceipt.exp_date.asc(), InventoryReceipt.batch.asc(), InventoryReceipt.id.asc())
    )
