from __future__ import annotations

from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_aggregates import effective_doe_qty_subquery
from SIERRA_HEALTHCARE.app.core.reference_presentation import inventory_search
from . import product_scope as products
from sqlalchemy import String, cast, case, exists, false, func, literal, or_, select

from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryStockRemoval
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_UNALLOCATED
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import active_booked_qty_subquery, active_on_hold_qty_subquery
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery


SORT_KEYS = {
    "ITEM_CODE", "NUPCO", "ITEM_NAME", "INVENTORY_QTY", "AVAILABLE_QTY",
    "BOOKED_QTY", "ON_HOLD_QTY", "REMAINING_REQUIREMENT", "SHORTFALL", "SURPLUS",
}
SORT_DIRECTIONS = {"ASC", "DESC"}
STOCK_STATUS_KEYS = {"", "IN_STOCK", "ZERO_STOCK", "AVAILABLE", "UNALLOCATED"}
REQUIREMENT_STATUS_KEYS = {"", "HAS_REQUIREMENT", "NO_REQUIREMENT", "SHORTAGE", "FULLY_COVERED", "SURPLUS"}
ITEM_STATUS_KEYS = {"", "ACTIVE", "INACTIVE"}


def _stock_by_item_subquery(*, user=None, warehouse_id: int | None = None, name: str = "item_analysis_stock",item_ids=None):
    balances = operational_location_balance_subquery(f"{name}_balances",item_ids=item_ids)
    removed = exists(
        select(InventoryStockRemoval.id).where(
            InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id
        )
    )
    stmt = (
        select(
            InventoryReceipt.item_id.label("item_id"),
            func.coalesce(func.sum(balances.c.remaining_qty), 0).label("inventory_qty"),
            func.coalesce(func.sum(products.eligible_quantity(balances)), 0).label("available_qty"),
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
        .join(Item, Item.id == InventoryReceipt.item_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(~removed, products.warehouse_scope(user), InventoryReceipt.item_id.in_(item_ids) if item_ids is not None else True)
    )
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
    return stmt.group_by(InventoryReceipt.item_id).subquery(name)


def _operations_by_item_subquery(user, *, include_operations: bool = True, name: str = "item_analysis_operations",item_ids=None):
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
    line_ids=select(OperationsOrderLine.id).where(OperationsOrderLine.item_id.in_(item_ids)) if item_ids is not None else None
    invoiced = effective_invoiced_qty_subquery(f"{name}_invoice",line_ids=line_ids)
    booked = active_booked_qty_subquery(f"{name}_booking",line_ids=line_ids)
    held = active_on_hold_qty_subquery(f"{name}_hold",line_ids=line_ids)
    doe = effective_doe_qty_subquery(f"{name}_doe",line_ids=line_ids)
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import remaining_qty_expression
    remaining = remaining_qty_expression(invoiced=invoiced.c.invoiced_qty, historical_invoiced=invoiced.c.historical_invoiced_qty, booked=booked.c.booked_qty,
        held=held.c.on_hold_qty, doe=doe.c.doe_qty)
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
        .outerjoin(held, held.c.operations_order_line_id == OperationsOrderLine.id).outerjoin(doe, doe.c.operations_order_line_id == OperationsOrderLine.id)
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
        "inventory_qty": inventory_qty,
        "held_stock": func.coalesce(stock.c.held_stock, 0),
        "available_qty": available_qty,
        "unallocated_qty": unallocated_qty,
        "booked_qty": booked_qty,
        "on_hold_qty": on_hold_qty,
        "remaining_requirement": requirement,
        "shortfall": shortfall,
        "surplus": surplus,
        "coverage_pct": coverage,
    }


def selected_products(user, filters, links):
    """Filter master membership before paging, keeping products without stock."""
    eligible = (select(links.c.pool_id).select_from(links).join(Item,Item.id==links.c.item_id)
                .where(products.item_scope(user)))
    query = str(filters.get('search') or '').strip()
    if query:
        pattern = f'%{query}%'
        eligible = eligible.where(or_(
            Item.item_code.ilike(pattern), Item.nupco_code.ilike(pattern),
            Item.nupco_shared_code.ilike(pattern), Item.item_name.ilike(pattern),
            exists(select(InventoryReceipt.id).where(InventoryReceipt.item_id==Item.id,
                inventory_search(InventoryReceipt.inventory_ref,pattern)).correlate(Item))))
    if filters.get('supplier_id'):
        eligible = eligible.where(Item.supplier_id==int(filters['supplier_id']))
    if filters.get('item_type_id'):
        eligible = eligible.where(Item.item_type_id==int(filters['item_type_id']))
    if filters.get('item_status') in ('ACTIVE','INACTIVE'):
        eligible = eligible.where(Item.is_active.is_(filters['item_status']=='ACTIVE'))
    return eligible.correlate(None)


def item_analysis_statement(user, *, filters: dict, include_operations: bool = True, lifecycle_columns: tuple[str, ...] = (),item_ids=None):
    """Keep one authorized stock sum and one authorized PO sum per product."""
    warehouse_id = filters.get("warehouse_id")
    links = products.mapping(item_ids)
    codes = products.product_labels(links)
    scope_ids = select(links.c.item_id) if item_ids is not None else None
    physical = _stock_by_item_subquery(user=user,warehouse_id=warehouse_id,item_ids=scope_ids)
    stock = products.grouped(physical,links,'inventory_qty','available_qty','held_stock','unallocated_qty')
    demand = _operations_by_item_subquery(user,include_operations=include_operations,item_ids=scope_ids)
    operations = products.grouped(demand,links,'booked_qty','on_hold_qty','remaining_requirement')
    x = _analysis_expressions(stock, operations)
    from .booked_positions import booked_by_item
    if include_operations:
        physical_booked = products.grouped(booked_by_item(user,name='analysis_physical_booked',
            warehouse_id=warehouse_id,item_ids=scope_ids),links,'booked_qty')
    x['booked_qty'] = func.coalesce(physical_booked.c.booked_qty,0) if include_operations else literal(0)
    cycle = None
    cycle_column_lookup = {}
    if lifecycle_columns:
        from SIERRA_HEALTHCARE.app.modules.inventory.procurement_cycle import procurement_cycle_by_item, COLUMN_BY_KEY, REVIEW_COLUMNS
        cycle_column_lookup = {key: COLUMN_BY_KEY[key][1] for key in lifecycle_columns}
        cycle = procurement_cycle_by_item(supplier_id=filters.get("supplier_id"),
                                         include_ready="READY_TO_SHIP" in lifecycle_columns,item_ids=scope_ids)
        cycle = products.grouped(cycle,links,*cycle_column_lookup.values(),*REVIEW_COLUMNS)

    stmt = (
        select(
            Item.id.label("item_id"),
            codes.c.item_code, codes.c.nupco_code, codes.c.shared_code, Item.stock_uom,
            Item.item_name.label("item_name"),
            Supplier.name.label("supplier_name"),
            ItemType.name.label("item_type_name"),
            Item.is_active.label("is_active"),
            x["inventory_qty"].label("inventory_qty"),
            x["available_qty"].label("available_qty"),
            x["held_stock"].label("held_stock"),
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
        .select_from(Item).join(codes,codes.c.pool_id == Item.id)
        .outerjoin(Supplier, Supplier.id == Item.supplier_id)
        .outerjoin(ItemType, ItemType.id == Item.item_type_id)
        .outerjoin(stock, stock.c.item_id == Item.id)
        .outerjoin(operations, operations.c.item_id == Item.id)
        .where(Item.id.in_(selected_products(user,filters,links)))
    )
    if include_operations:
        stmt = stmt.outerjoin(physical_booked,physical_booked.c.item_id == Item.id)
    if cycle is not None:
        stmt = stmt.outerjoin(cycle, cycle.c.item_id == Item.id)

    stock_status = str(filters.get("stock_status") or "").upper()
    if stock_status == "IN_STOCK":
        stmt = stmt.where(x["inventory_qty"] > 0)
    elif stock_status == "ZERO_STOCK":
        stmt = stmt.where(x["inventory_qty"] == 0)
    elif stock_status == "AVAILABLE":
        stmt = stmt.where(x["available_qty"] > 0)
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
        "INVENTORY_QTY": x["inventory_qty"],
        "AVAILABLE_QTY": x["available_qty"],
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


def item_analysis_detail_statement(item_id: int, *, warehouse_id: int | None = None, include_operations=True):
    from .queries import _inventory_summary_position_commitments
    actor = products.viewer()
    if include_operations and actor is not None:
        booked, held = _inventory_summary_position_commitments(item_id,actor)
    else:
        booked = held = None
    scope = products.members([item_id])
    balances = operational_location_balance_subquery("item_analysis_detail_balance",item_ids=scope)
    removed = exists(
        select(InventoryStockRemoval.id).where(
            InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id
        )
    )
    stmt = (
        select(
            InventoryReceipt.batch.label("batch"), Item.item_code,
            Item.nupco_code, Item.nupco_shared_code, Item.stock_uom,
            InventoryReceipt.id.label('receipt_id'), InventoryReceipt.item_id,
            func.min(balances.c.allocation_id).label('position_id'),
            func.jsonb_agg(func.distinct(func.jsonb_build_object("id", cast(InventoryReceipt.id, String), "reference", InventoryReceipt.display_reference))).label("inventory_lots"),
            InventoryReceipt.mfg_date.label("mfg_date"),
            InventoryReceipt.exp_date.label("exp_date"),
            Location.id.label("location_id"),
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.main_location.label("main_location"),
            Location.rack.label("rack"),
            Location.level.label("level"),
            Location.aisle_name.label("aisle_name"),
            Location.location_kind.label("location_kind"),
            func.coalesce(func.sum(balances.c.remaining_qty), 0).label("on_hand_qty"),
            func.coalesce(func.sum(products.eligible_quantity(balances)), 0).label("available_qty"),
            func.coalesce(func.sum(balances.c.held_stock_qty), 0).label("held_stock"),
            (func.coalesce(func.sum(booked.c.booked_qty), 0) if booked is not None else literal(0)).label("booked_qty"),
            (func.coalesce(func.sum(held.c.on_hold_qty), 0) if held is not None else literal(0)).label("on_hold_qty"),
            InventoryReceipt.sfda_status.label("sfda_status"),
            InventoryReceipt.stock_issue_status.label("flag_status"),
        )
        .select_from(InventoryReceipt)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .join(Item,Item.id==InventoryReceipt.item_id)
        .where(
            InventoryReceipt.item_id.in_(scope), products.warehouse_scope(), products.item_scope(),
            balances.c.remaining_qty > 0,
            ~removed,
        )
    )
    if booked is not None:
        stmt = stmt.outerjoin(booked,booked.c.allocation_id==balances.c.allocation_id)
    if held is not None:
        stmt = stmt.outerjoin(held,held.c.allocation_id==balances.c.allocation_id)
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
    return stmt.group_by(
        Item.id, InventoryReceipt.id, balances.c.allocation_id,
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
        func.min(balances.c.allocation_id).asc(),
    )


def item_analysis_detail_for_items_statement(item_ids_subquery, *, warehouse_id: int | None = None, include_operations=True):
    """Streaming detail for all Items selected by the filtered Item Analysis population."""
    from .booked_positions import booked_by_source
    actor = products.viewer()
    booked = booked_by_source(actor) if include_operations and actor is not None else None
    held = None
    balances = operational_location_balance_subquery("item_analysis_export_detail_balance")
    removed = exists(
        select(InventoryStockRemoval.id).where(
            InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id
        )
    )
    stmt = (
        select(
            Item.item_code,
            Item.nupco_code, Item.nupco_shared_code, Item.stock_uom,
            Item.item_name,
            InventoryReceipt.batch,
            func.string_agg(func.distinct(InventoryReceipt.display_reference + " [Record #" + cast(InventoryReceipt.id, String) + "]"), "; ").label("inventory_references"),
            InventoryReceipt.mfg_date,
            InventoryReceipt.exp_date,
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.rack,
            Location.level,
            Location.aisle_name,
            Location.location_kind,
            func.coalesce(func.sum(balances.c.remaining_qty), 0).label("on_hand_qty"),
            func.coalesce(func.sum(products.eligible_quantity(balances)), 0).label("available_qty"),
            func.coalesce(func.sum(balances.c.held_stock_qty), 0).label("held_stock"),
            (func.coalesce(func.sum(booked.c.booked_qty), 0) if booked is not None else literal(0)).label("booked_qty"),
            (func.coalesce(func.sum(held.c.on_hold_qty), 0) if held is not None else literal(0)).label("on_hold_qty"),
            InventoryReceipt.sfda_status,
            InventoryReceipt.stock_issue_status.label("flag_status"),
        )
        .select_from(InventoryReceipt)
        .where(InventoryReceipt.item_id.in_(products.members(select(item_ids_subquery.c.item_id))),
               products.warehouse_scope(), products.item_scope())
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(balances.c.remaining_qty > 0, ~removed)
    )
    if booked is not None:
        stmt = stmt.outerjoin(booked,booked.c.allocation_id==balances.c.allocation_id)
    if held is not None:
        stmt = stmt.outerjoin(held,held.c.allocation_id==balances.c.allocation_id)
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
    return stmt.group_by(
        Item.id, Item.item_code, Item.nupco_code, Item.item_name, InventoryReceipt.id, Location.id,
        InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date,
        Warehouse.warehouse_code, Location.main_location, Location.rack, Location.level,
        Location.aisle_name, Location.location_kind, InventoryReceipt.sfda_status, InventoryReceipt.stock_issue_status,
    ).order_by(Item.item_name.asc(), Item.id.asc(), InventoryReceipt.exp_date.asc().nullslast(), InventoryReceipt.batch.asc(), InventoryReceipt.id, Location.id)
