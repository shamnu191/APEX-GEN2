from __future__ import annotations

from sqlalchemy import case, exists, false, func, literal, or_, select

from SIERRA_LIFE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_LIFE.app.modules.inventory.models import InventoryReceipt, InventoryStockRemoval
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.item_types.models import ItemType
from SIERRA_LIFE.app.modules.locations.models import Location, LOCATION_KIND_UNALLOCATED
from SIERRA_LIFE.app.modules.warehouses.models import Warehouse
from SIERRA_LIFE.app.modules.suppliers.models import Supplier
from SIERRA_LIFE.app.modules.operations.models import OperationsOrderLine
from SIERRA_LIFE.app.modules.operations.closure import open_po_predicate
from SIERRA_LIFE.app.modules.operations.sales_scope import operations_line_scope_predicate
from SIERRA_LIFE.app.modules.operations.tracking_quantities import active_booked_qty_subquery, active_on_hold_qty_subquery
from SIERRA_LIFE.app.core.scoped_quantities import effective_invoiced_qty_subquery


SORT_KEYS = {
    "ITEM_CODE", "NUPCO", "ITEM_NAME", "INVENTORY_QTY", "AVAILABLE_QTY",
    "BOOKED_QTY", "ON_HOLD_QTY", "REMAINING_REQUIREMENT", "SHORTFALL", "SURPLUS",
}
SORT_DIRECTIONS = {"ASC", "DESC"}
STOCK_STATUS_KEYS = {"", "IN_STOCK", "ZERO_STOCK", "AVAILABLE", "UNALLOCATED"}
REQUIREMENT_STATUS_KEYS = {"", "HAS_REQUIREMENT", "NO_REQUIREMENT", "SHORTAGE", "FULLY_COVERED", "SURPLUS"}
ITEM_STATUS_KEYS = {"", "ACTIVE", "INACTIVE"}


def _stock_by_item_subquery(*, warehouse_id: int | None = None, name: str = "item_analysis_stock", item_ids=None):
    from .stock_display import stock_display
    balances = stock_display(f"{name}_balances", item_ids=item_ids)
    removed = exists(
        select(InventoryStockRemoval.id).where(
            InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id
        )
    )
    stmt = (
        select(
            InventoryReceipt.item_id.label("item_id"),
            func.coalesce(func.sum(balances.c.life_qty), 0).label("life_qty"),
            func.coalesce(func.sum(balances.c.remaining_qty), 0).label("inventory_qty"),
            func.coalesce(func.sum(balances.c.available_qty), 0).label("available_qty"),
            func.coalesce(func.sum(balances.c.held_stock_qty), 0).label("held_stock"),
            func.coalesce(
                func.sum(
                    case(
                        (Location.location_kind == LOCATION_KIND_UNALLOCATED, balances.c.remaining_qty),
                        else_=0,
                    )
                ),
                0,
            ).label("unallocated_qty"),
        )
        .select_from(InventoryReceipt)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .where(~removed, InventoryReceipt.item_id.in_(item_ids) if item_ids is not None else True)
    )
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
    return stmt.group_by(InventoryReceipt.item_id).subquery(name)


def _operations_by_item_subquery(user, *, include_operations: bool = True, name: str = "item_analysis_operations", item_ids=None):
    if not include_operations:
        return (
            select(
                literal(-1).label("item_id"),
                literal(0).label("booked_qty"),
                literal(0).label("on_hold_qty"),
                literal(0).label("remaining_requirement"),
            )
            .where(false())
            .subquery(name)
        )
    line_ids = select(OperationsOrderLine.id).where(OperationsOrderLine.item_id.in_(item_ids)) if item_ids is not None else None
    invoiced = effective_invoiced_qty_subquery(f"{name}_invoice", line_ids=line_ids)
    booked = active_booked_qty_subquery(f"{name}_booking", line_ids=line_ids)
    held = active_on_hold_qty_subquery(f"{name}_hold", line_ids=line_ids)
    remaining = (
        func.coalesce(OperationsOrderLine.quantity, 0)
        - func.coalesce(invoiced.c.invoiced_qty, 0)
        - func.coalesce(booked.c.booked_qty, 0)
        - func.coalesce(held.c.on_hold_qty, 0)
    )
    stmt = (
        select(
            OperationsOrderLine.item_id.label("item_id"),
            func.coalesce(func.sum(booked.c.booked_qty), 0).label("booked_qty"),
            func.coalesce(func.sum(held.c.on_hold_qty), 0).label("on_hold_qty"),
            func.coalesce(func.sum(case((open_po_predicate(), remaining), else_=0)), 0).label("remaining_requirement"),
        )
        .select_from(OperationsOrderLine)
        .outerjoin(invoiced, invoiced.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(booked, booked.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(held, held.c.operations_order_line_id == OperationsOrderLine.id)
        .where(OperationsOrderLine.is_active.is_(True), OperationsOrderLine.item_id.is_not(None),
               OperationsOrderLine.item_id.in_(item_ids) if item_ids is not None else True)
    )
    scope = operations_line_scope_predicate(user)
    if scope is not None:
        stmt = stmt.where(scope)
    return stmt.group_by(OperationsOrderLine.item_id).subquery(name)


def _analysis_expressions(stock, operations):
    inventory_qty = func.coalesce(stock.c.inventory_qty, 0)
    available_qty = func.coalesce(stock.c.available_qty, 0)
    unallocated_qty = func.coalesce(stock.c.unallocated_qty, 0)
    booked_qty = func.coalesce(operations.c.booked_qty, 0)
    on_hold_qty = func.coalesce(operations.c.on_hold_qty, 0)
    requirement = func.coalesce(operations.c.remaining_requirement, 0)
    shortfall = func.greatest(requirement - available_qty, 0)
    surplus = func.greatest(available_qty - requirement, 0)
    coverage = case(
        (requirement > 0, (available_qty * literal(100.0)) / func.nullif(requirement, 0)),
        else_=None,
    )
    return {
        "held_stock": func.coalesce(stock.c.held_stock, 0),
        "inventory_qty": inventory_qty,
        "life_qty": func.coalesce(stock.c.life_qty, 0),
        "available_qty": available_qty,
        "unallocated_qty": unallocated_qty,
        "booked_qty": booked_qty,
        "on_hold_qty": on_hold_qty,
        "remaining_requirement": requirement,
        "shortfall": shortfall,
        "surplus": surplus,
        "coverage_pct": coverage,
    }


def item_analysis_statement(user, *, filters: dict, include_operations: bool = True, lifecycle_columns: tuple[str, ...] = (), item_ids=None):
    """Item-Master-driven view, retaining the caller's financial row scope."""
    from SIERRA_LIFE.app.core.delivery_cost_access import item_cost_visibility_predicate
    warehouse_id = filters.get("warehouse_id")
    stock = _stock_by_item_subquery(warehouse_id=warehouse_id, item_ids=item_ids)
    operations = _operations_by_item_subquery(user, include_operations=include_operations, item_ids=item_ids)
    x = _analysis_expressions(stock, operations)
    cycle = None
    cycle_column_lookup = {}
    if lifecycle_columns:
        from SIERRA_LIFE.app.modules.inventory.procurement_cycle import procurement_cycle_by_item, COLUMN_BY_KEY, REVIEW_COLUMNS
        cycle_column_lookup = {key: COLUMN_BY_KEY[key][1] for key in lifecycle_columns}
        cycle = procurement_cycle_by_item(supplier_id=filters.get("supplier_id"),
                                         include_ready="READY_TO_SHIP" in lifecycle_columns, item_ids=item_ids)

    stmt = (
        select(
            Item.id.label("item_id"),
            Item.item_code.label("item_code"),
            Item.nupco_code.label("nupco_code"),
            Item.item_name.label("item_name"),
            Supplier.name.label("supplier_name"),
            ItemType.name.label("item_type_name"),
            Item.is_active.label("is_active"),
            x["held_stock"].label("held_stock"),
            x["inventory_qty"].label("inventory_qty"),
            x["life_qty"].label("life_qty"),
            x["available_qty"].label("available_qty"),
            x["booked_qty"].label("booked_qty"),
            x["on_hold_qty"].label("on_hold_qty"),
            x["remaining_requirement"].label("remaining_requirement"),
            x["shortfall"].label("shortfall"),
            x["surplus"].label("surplus"),
            x["coverage_pct"].label("coverage_pct"),
            x["unallocated_qty"].label("unallocated_qty"),
            *([func.coalesce(cycle.c[cycle_column_lookup[key]], 0).label(cycle_column_lookup[key])
               for key in lifecycle_columns] if cycle is not None else []),
            *([func.coalesce(cycle.c[key], 0).label(key) for key in REVIEW_COLUMNS] if cycle is not None else []),
        )
        .select_from(Item)
        .outerjoin(Supplier, Supplier.id == Item.supplier_id)
        .outerjoin(ItemType, ItemType.id == Item.item_type_id)
        .outerjoin(stock, stock.c.item_id == Item.id)
        .outerjoin(operations, operations.c.item_id == Item.id)
        .where(item_cost_visibility_predicate(user), Item.id.in_(item_ids) if item_ids is not None else True)
    )
    if cycle is not None:
        stmt = stmt.outerjoin(cycle, cycle.c.item_id == Item.id)

    q = str(filters.get("search") or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            Item.item_code.ilike(pattern),
            Item.nupco_code.ilike(pattern),
            Item.item_name.ilike(pattern),
        ))
    if filters.get("supplier_id"):
        stmt = stmt.where(Item.supplier_id == int(filters["supplier_id"]))
    if filters.get("item_type_id"):
        stmt = stmt.where(Item.item_type_id == int(filters["item_type_id"]))

    item_status = str(filters.get("item_status") or "").upper()
    if item_status == "ACTIVE":
        stmt = stmt.where(Item.is_active.is_(True))
    elif item_status == "INACTIVE":
        stmt = stmt.where(Item.is_active.is_(False))

    stock_status = str(filters.get("stock_status") or "").upper()
    if stock_status == "IN_STOCK":
        stmt = stmt.where(x["life_qty"] > 0)
    elif stock_status == "ZERO_STOCK":
        stmt = stmt.where(x["life_qty"] == 0)
    elif stock_status == "AVAILABLE":
        stmt = stmt.where(x["life_qty"] > 0)
    elif stock_status == "UNALLOCATED":
        stmt = stmt.where(x["unallocated_qty"] > 0)

    requirement_status = str(filters.get("requirement_status") or "").upper()
    if requirement_status == "HAS_REQUIREMENT":
        stmt = stmt.where(x["remaining_requirement"] > 0)
    elif requirement_status == "NO_REQUIREMENT":
        stmt = stmt.where(x["remaining_requirement"] == 0)
    elif requirement_status == "SHORTAGE":
        stmt = stmt.where(x["shortfall"] > 0)
    elif requirement_status == "FULLY_COVERED":
        stmt = stmt.where(x["remaining_requirement"] > 0, x["available_qty"] >= x["remaining_requirement"])
    elif requirement_status == "SURPLUS":
        stmt = stmt.where(x["surplus"] > 0)

    sort_key = str(filters.get("sort") or "ITEM_NAME").upper()
    direction = str(filters.get("direction") or "ASC").upper()
    sort_map = {
        "ITEM_CODE": Item.item_code,
        "NUPCO": Item.nupco_code,
        "ITEM_NAME": Item.item_name,
        "INVENTORY_QTY": x["life_qty"],
        "AVAILABLE_QTY": x["life_qty"],
        "BOOKED_QTY": x["booked_qty"],
        "ON_HOLD_QTY": x["on_hold_qty"],
        "REMAINING_REQUIREMENT": x["remaining_requirement"],
        "SHORTFALL": x["shortfall"],
        "SURPLUS": x["surplus"],
    }
    if cycle is not None and sort_key in lifecycle_columns:
        sort_map[sort_key] = func.coalesce(cycle.c[cycle_column_lookup[sort_key]], 0)
    sort_expr = sort_map.get(sort_key, Item.item_name)
    ordered = sort_expr.desc() if direction == "DESC" else sort_expr.asc()
    return stmt.order_by(ordered, Item.id.asc())


def item_analysis_detail_statement(item_id: int, *, warehouse_id: int | None = None):
    from .stock_display import stock_display
    balances = stock_display("item_analysis_detail_balance", item_ids=[item_id])
    removed = exists(
        select(InventoryStockRemoval.id).where(
            InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id
        )
    )
    stmt = (
        select(
            func.min(balances.c.allocation_id).label("position_id"),
            InventoryReceipt.batch.label("batch"),
            InventoryReceipt.mfg_date.label("mfg_date"),
            InventoryReceipt.exp_date.label("exp_date"),
            Location.id.label("location_id"),
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.main_location.label("main_location"),
            Location.rack.label("rack"),
            Location.level.label("level"),
            Location.aisle_name.label("aisle_name"),
            Location.location_kind.label("location_kind"),
            func.coalesce(func.sum(balances.c.life_qty), 0).label("life_qty"),
            func.coalesce(func.sum(balances.c.remaining_qty), 0).label("on_hand_qty"),
            func.coalesce(func.sum(balances.c.available_qty), 0).label("available_qty"),
            func.coalesce(func.sum(balances.c.held_stock_qty), 0).label("held_stock"),
            func.coalesce(func.sum(balances.c.booking_allocated_qty), 0).label("booked_qty"),
            func.coalesce(func.sum(balances.c.on_hold_qty), 0).label("on_hold_qty"),
            InventoryReceipt.sfda_status.label("sfda_status"),
            InventoryReceipt.stock_issue_status.label("flag_status"),
        )
        .select_from(InventoryReceipt)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(
            InventoryReceipt.item_id == int(item_id),
            balances.c.remaining_qty > 0,
            ~removed,
        )
    )
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
    return stmt.group_by(
        InventoryReceipt.batch,
        InventoryReceipt.mfg_date,
        InventoryReceipt.exp_date,
        Location.id,
        Warehouse.warehouse_code,
        Location.main_location,
        Location.rack,
        Location.level,
        Location.aisle_name,
        Location.location_kind,
        InventoryReceipt.sfda_status,
        InventoryReceipt.stock_issue_status,
    ).order_by(
        InventoryReceipt.exp_date.asc().nullslast(),
        InventoryReceipt.batch.asc(),
        Warehouse.warehouse_code.asc().nullsfirst(),
        Location.rack.asc().nullsfirst(),
        Location.level.asc().nullsfirst(),
        Location.id.asc(),
    )


def item_analysis_detail_for_items_statement(item_ids_subquery, *, warehouse_id: int | None = None):
    """Streaming detail for all Items selected by the filtered Item Analysis population."""
    from .stock_display import stock_display
    balances = stock_display("item_analysis_export_detail_balance")
    removed = exists(
        select(InventoryStockRemoval.id).where(
            InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id
        )
    )
    stmt = (
        select(
            Item.item_code,
            Item.nupco_code,
            Item.item_name,
            InventoryReceipt.batch,
            InventoryReceipt.mfg_date,
            InventoryReceipt.exp_date,
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.rack,
            Location.level,
            Location.aisle_name,
            Location.location_kind,
            func.coalesce(func.sum(balances.c.life_qty), 0).label("life_qty"),
            func.coalesce(func.sum(balances.c.remaining_qty), 0).label("on_hand_qty"),
            func.coalesce(func.sum(balances.c.available_qty), 0).label("available_qty"),
            func.coalesce(func.sum(balances.c.booking_allocated_qty), 0).label("booked_qty"),
            func.coalesce(func.sum(balances.c.on_hold_qty), 0).label("on_hold_qty"),
            InventoryReceipt.sfda_status,
            InventoryReceipt.stock_issue_status.label("flag_status"),
        )
        .select_from(InventoryReceipt)
        .join(item_ids_subquery, item_ids_subquery.c.item_id == InventoryReceipt.item_id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(balances.c.remaining_qty > 0, ~removed)
    )
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
    return stmt.group_by(
        Item.id, Item.item_code, Item.nupco_code, Item.item_name,
        InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date,
        Warehouse.warehouse_code, Location.main_location, Location.rack, Location.level,
        Location.aisle_name, Location.location_kind, InventoryReceipt.sfda_status, InventoryReceipt.stock_issue_status,
    ).order_by(Item.item_name.asc(), Item.id.asc(), InventoryReceipt.exp_date.asc().nullslast(), InventoryReceipt.batch.asc())
