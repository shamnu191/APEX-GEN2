from sqlalchemy import case, exists, func, or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.modules.inventory.balances import inventory_location_balance_subquery, inventory_receipt_balance_subquery
from app.modules.inventory.models import (
    STOCK_ISSUE_ACTIVE, STOCK_ISSUE_CLEAR, STOCK_ISSUE_RESOLVED,
    InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval,
)
from app.modules.items.models import Item
from app.modules.item_types.models import ItemType
from app.modules.locations.models import Location, LOCATION_KIND_UNALLOCATED
from app.modules.warehouses.models import Warehouse
from app.modules.procurement.models import PurchaseOrder
from app.modules.suppliers.models import Supplier
from app.modules.shipments.models import WarehouseReceipt


def _with_relations(stmt):
    return stmt.options(
        joinedload(InventoryReceipt.item),
        joinedload(InventoryReceipt.creator),
        selectinload(InventoryReceipt.allocations).joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse),
        selectinload(InventoryReceipt.allocations).selectinload(InventoryReceiptLocation.transfer_out_lines),
        selectinload(InventoryReceipt.transfer_out_lines),
        joinedload(InventoryReceipt.stock_removal).joinedload(InventoryStockRemoval.actor),
        joinedload(InventoryReceipt.purchase_order),
        joinedload(InventoryReceipt.shipment),
        joinedload(InventoryReceipt.dispatch),
        joinedload(InventoryReceipt.warehouse_receipt).joinedload(WarehouseReceipt.damage_report),
    )


def _with_list_relations(stmt):
    return stmt.options(
        joinedload(InventoryReceipt.item),
        joinedload(InventoryReceipt.purchase_order),
    )


def _active_stock_predicate():
    """Backward-compatible current-stock predicate using the canonical aggregate."""
    balances = inventory_receipt_balance_subquery("inventory_active_receipt_balance_exists")
    return exists(
        select(1).where(
            balances.c.receipt_id == InventoryReceipt.id,
            balances.c.stock_removed.is_(False),
            balances.c.remaining_qty > 0,
        )
    )


def inventory_list_statement(search: str = "", *, sfda_status: str = "", flag_status: str = "", warehouse_id: int | None = None):
    balances = inventory_receipt_balance_subquery("inventory_list_receipt_balance")
    location_balances = inventory_location_balance_subquery("inventory_list_location_balance")
    stmt = (
        select(InventoryReceipt)
        .join(InventoryReceipt.item)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InventoryReceipt.purchase_order_id)
        .outerjoin(WarehouseReceipt, WarehouseReceipt.id == InventoryReceipt.warehouse_receipt_id)
        .where(
            balances.c.stock_removed.is_(False),
            balances.c.remaining_qty > 0,
        )
    )
    sfda = (sfda_status or "").strip().upper()
    if sfda in {"CLEARED", "PENDING"}:
        stmt = stmt.where(InventoryReceipt.sfda_status == sfda)
    flag = (flag_status or "").strip().upper()
    if flag in {STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        stmt = stmt.where(InventoryReceipt.stock_issue_status == flag)
    if warehouse_id:
        warehouse_match = exists(
            select(1)
            .select_from(location_balances)
            .join(Location, Location.id == location_balances.c.location_id)
            .where(
                location_balances.c.receipt_id == InventoryReceipt.id,
                location_balances.c.remaining_qty > 0,
                Location.warehouse_id == int(warehouse_id),
            )
        )
        stmt = stmt.where(warehouse_match)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        location_match = exists(
            select(1)
            .select_from(location_balances)
            .join(Location, Location.id == location_balances.c.location_id)
            .where(
                location_balances.c.receipt_id == InventoryReceipt.id,
                location_balances.c.remaining_qty > 0,
                or_(Location.main_location.ilike(pattern), Location.rack.ilike(pattern), Location.level.ilike(pattern)),
            )
        )
        stmt = stmt.where(
            or_(
                InventoryReceipt.inventory_ref.ilike(pattern),
                InventoryReceipt.batch.ilike(pattern),
                Item.item_code.ilike(pattern),
                Item.item_name.ilike(pattern),
                PurchaseOrder.po_ref.ilike(pattern),
                WarehouseReceipt.receipt_ref.ilike(pattern),
                location_match,
            )
        )
    return _with_list_relations(stmt).order_by(InventoryReceipt.created_at.desc(), InventoryReceipt.id.desc())


def inventory_by_id_statement(receipt_id: int):
    return _with_relations(select(InventoryReceipt).where(InventoryReceipt.id == receipt_id).limit(1))


def _stock_report_location_subquery(search: str = "", *, sfda_status: str = "", flag_status: str = "", warehouse_id: int | None = None):
    """Aggregate CURRENT active stock by PO + Item/Batch/date/Location.

    Current quantity comes from the shared exact-allocation PostgreSQL balance
    aggregate, so list/view/Transfer Out/Excel reconcile without overwriting
    historical Warehouse Allocation rows.
    """
    q = (search or "").strip()
    balances = inventory_location_balance_subquery("inventory_report_location_balance")
    stmt = (
        select(
            InventoryReceipt.purchase_order_id.label("purchase_order_id"),
            PurchaseOrder.po_ref.label("po_ref"),
            Item.id.label("item_id"),
            Item.item_code.label("item_code"),
            Item.nupco_code.label("nupco_code"),
            Item.item_name.label("item_name"),
            Item.item_type.label("item_type"),
            Supplier.name.label("supplier_name"),
            InventoryReceipt.batch.label("batch"),
            InventoryReceipt.mfg_date.label("mfg_date"),
            InventoryReceipt.exp_date.label("exp_date"),
            InventoryReceipt.sfda_status.label("sfda_status"),
            InventoryReceipt.stock_issue_status.label("stock_issue_status"),
            InventoryReceipt.stock_issue_reason.label("stock_issue_reason"),
            Location.id.label("location_id"),
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.main_location.label("main_location"),
            Location.rack.label("rack"),
            Location.level.label("level"),
            Location.location_kind.label("location_kind"),
            func.sum(balances.c.remaining_qty).label("location_qty"),
            func.sum(balances.c.booking_allocated_qty).label("booking_allocated_qty"),
            func.sum(balances.c.on_hold_qty).label("on_hold_qty"),
            func.sum(balances.c.allocated_qty).label("allocated_qty"),
            func.sum(balances.c.available_qty).label("available_qty"),
        )
        .select_from(InventoryReceipt)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .outerjoin(Supplier, Supplier.id == Item.supplier_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InventoryReceipt.purchase_order_id)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(
            ~exists(
                select(1)
                .select_from(InventoryStockRemoval)
                .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
            ),
            balances.c.remaining_qty > 0,
        )
    )
    sfda = (sfda_status or "").strip().upper()
    if sfda in {"CLEARED", "PENDING"}:
        stmt = stmt.where(InventoryReceipt.sfda_status == sfda)
    flag = (flag_status or "").strip().upper()
    if flag in {STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        stmt = stmt.where(InventoryReceipt.stock_issue_status == flag)
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(
            or_(
                InventoryReceipt.inventory_ref.ilike(pattern),
                InventoryReceipt.batch.ilike(pattern),
                Item.item_code.ilike(pattern),
                Item.item_name.ilike(pattern),
                Item.nupco_code.ilike(pattern),
                PurchaseOrder.po_ref.ilike(pattern),
                Location.main_location.ilike(pattern),
                Warehouse.warehouse_code.ilike(pattern),
                Location.rack.ilike(pattern),
                Location.level.ilike(pattern),
            )
        )
    return stmt.group_by(
        InventoryReceipt.purchase_order_id,
        PurchaseOrder.po_ref,
        Item.id,
        Item.item_code,
        Item.nupco_code,
        Item.item_name,
        Item.item_type,
        Supplier.name,
        InventoryReceipt.batch,
        InventoryReceipt.mfg_date,
        InventoryReceipt.exp_date,
        InventoryReceipt.sfda_status,
        InventoryReceipt.stock_issue_status,
        InventoryReceipt.stock_issue_reason,
        Location.id,
        Warehouse.warehouse_code,
        Location.main_location,
        Location.rack,
        Location.level,
        Location.location_kind,
    ).subquery("stock_by_location")


def inventory_stock_report_statement(search: str = "", *, sfda_status: str = "", flag_status: str = "", warehouse_id: int | None = None):
    """Inventory Summary: one canonical PO + Item + Batch/date/status grouping, no Location columns."""
    by_location = _stock_report_location_subquery(
        search, sfda_status=sfda_status, flag_status=flag_status, warehouse_id=warehouse_id
    )
    return (
        select(
            by_location.c.purchase_order_id,
            by_location.c.po_ref,
            by_location.c.item_id,
            by_location.c.item_code,
            by_location.c.nupco_code,
            by_location.c.item_name,
            by_location.c.item_type,
            by_location.c.supplier_name,
            by_location.c.batch,
            by_location.c.mfg_date,
            by_location.c.exp_date,
            by_location.c.sfda_status,
            by_location.c.stock_issue_status,
            by_location.c.stock_issue_reason,
            func.sum(by_location.c.location_qty).label("total_quantity"),
            func.sum(by_location.c.booking_allocated_qty).label("booking_allocated_qty"),
            func.sum(by_location.c.on_hold_qty).label("on_hold_qty"),
            func.sum(by_location.c.allocated_qty).label("allocated_qty"),
            func.sum(by_location.c.available_qty).label("available_qty"),
        )
        .group_by(
            by_location.c.purchase_order_id, by_location.c.po_ref,
            by_location.c.item_id, by_location.c.item_code, by_location.c.nupco_code,
            by_location.c.item_name, by_location.c.item_type, by_location.c.supplier_name,
            by_location.c.batch, by_location.c.mfg_date, by_location.c.exp_date,
            by_location.c.sfda_status, by_location.c.stock_issue_status, by_location.c.stock_issue_reason,
        )
        .order_by(
            by_location.c.item_name.asc(),
            by_location.c.item_code.asc(),
            by_location.c.batch.asc(),
            by_location.c.po_ref.asc().nullsfirst(),
            by_location.c.purchase_order_id.asc().nullsfirst(),
            by_location.c.mfg_date.asc(),
            by_location.c.exp_date.asc(),
            by_location.c.sfda_status.asc(),
            by_location.c.stock_issue_status.asc(),
        )
    )


def inventory_stock_report_location_statement(search: str = "", *, sfda_status: str = "", flag_status: str = "", warehouse_id: int | None = None):
    """Inventory by Location: one exact physical Location row per canonical stock grouping."""
    by_location = _stock_report_location_subquery(
        search, sfda_status=sfda_status, flag_status=flag_status, warehouse_id=warehouse_id
    )
    return select(*by_location.c).order_by(
        by_location.c.item_name.asc(),
        by_location.c.item_code.asc(),
        by_location.c.batch.asc(),
        by_location.c.warehouse_code.asc(),
        by_location.c.rack.asc().nullsfirst(),
        by_location.c.level.asc().nullsfirst(),
        by_location.c.location_id.asc(),
        by_location.c.po_ref.asc().nullsfirst(),
        by_location.c.purchase_order_id.asc().nullsfirst(),
        by_location.c.mfg_date.asc(),
        by_location.c.exp_date.asc(),
        by_location.c.sfda_status.asc(),
        by_location.c.stock_issue_status.asc(),
    )


# Backward-compatible name retained for any internal import that still uses it.
def inventory_export_statement(search: str = ""):
    return inventory_stock_report_statement(search)



def _inventory_summary_conditions(
    balances,
    *,
    search: str = "",
    warehouse_id: int | None = None,
    supplier_id: int | None = None,
    item_type_id: int | None = None,
    batch: str = "",
    sfda_status: str = "",
    flag_status: str = "",
    location: str = "",
    expiry_operator: str = "",
    expiry_from=None,
    expiry_to=None,
):
    """Shared predicates for Inventory Summary and its on-demand detail."""
    conditions = [
        balances.c.remaining_qty > 0,
        ~exists(
            select(1)
            .select_from(InventoryStockRemoval)
            .where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
        ),
    ]
    if warehouse_id:
        conditions.append(Location.warehouse_id == int(warehouse_id))
    if supplier_id:
        conditions.append(Item.supplier_id == int(supplier_id))
    if item_type_id:
        conditions.append(Item.item_type_id == int(item_type_id))
    sfda = (sfda_status or "").strip().upper()
    if sfda in {"CLEARED", "PENDING"}:
        conditions.append(InventoryReceipt.sfda_status == sfda)
    flag = (flag_status or "").strip().upper()
    if flag in {STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        conditions.append(InventoryReceipt.stock_issue_status == flag)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        conditions.append(or_(
            Item.item_code.ilike(pattern),
            Item.nupco_code.ilike(pattern),
            Item.item_name.ilike(pattern),
            Supplier.name.ilike(pattern),
        ))
    batch_q = (batch or "").strip()
    if batch_q:
        conditions.append(InventoryReceipt.batch.ilike(f"%{batch_q}%"))
    location_q = (location or "").strip()
    if location_q:
        pattern = f"%{location_q}%"
        conditions.append(or_(
            Warehouse.warehouse_code.ilike(pattern),
            Location.main_location.ilike(pattern),
            Location.rack.ilike(pattern),
            Location.level.ilike(pattern),
        ))
    op = (expiry_operator or "").strip().upper()
    if op == "ON" and expiry_from is not None:
        conditions.append(InventoryReceipt.exp_date == expiry_from)
    elif op == "BEFORE" and expiry_from is not None:
        conditions.append(InventoryReceipt.exp_date < expiry_from)
    elif op == "AFTER" and expiry_from is not None:
        conditions.append(InventoryReceipt.exp_date > expiry_from)
    elif op == "BETWEEN" and expiry_from is not None and expiry_to is not None:
        conditions.extend((InventoryReceipt.exp_date >= expiry_from, InventoryReceipt.exp_date <= expiry_to))
    return conditions


def inventory_summary_statement(
    search: str = "",
    *,
    warehouse_id: int | None = None,
    supplier_id: int | None = None,
    item_type_id: int | None = None,
    batch: str = "",
    sfda_status: str = "",
    flag_status: str = "",
    location: str = "",
    expiry_operator: str = "",
    expiry_from=None,
    expiry_to=None,
):
    """One current-stock row per canonical Item for Inventory Summary."""
    balances = inventory_location_balance_subquery("inventory_summary_balance")
    conditions = _inventory_summary_conditions(
        balances, search=search, warehouse_id=warehouse_id, supplier_id=supplier_id,
        item_type_id=item_type_id, batch=batch, sfda_status=sfda_status, flag_status=flag_status,
        location=location, expiry_operator=expiry_operator, expiry_from=expiry_from, expiry_to=expiry_to,
    )
    return (
        select(
            Item.id.label("item_id"),
            Item.item_code.label("item_code"),
            Item.nupco_code.label("nupco_code"),
            Item.item_name.label("item_name"),
            Supplier.name.label("supplier_name"),
            ItemType.name.label("item_type_name"),
            func.coalesce(func.sum(balances.c.remaining_qty), 0).label("total_qty"),
            func.coalesce(func.sum(balances.c.available_qty), 0).label("available_qty"),
        )
        .select_from(InventoryReceipt)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(Supplier, Supplier.id == Item.supplier_id)
        .join(ItemType, ItemType.id == Item.item_type_id)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(*conditions)
        .group_by(Item.id, Item.item_code, Item.nupco_code, Item.item_name, Supplier.name, ItemType.name)
        .order_by(Item.item_name.asc(), Item.item_code.asc(), Item.id.asc())
    )


def inventory_summary_detail_statement(
    item_id: int,
    search: str = "",
    **filters,
):
    """Current Batch/Location detail for one Item; loaded only on Expand."""
    balances = inventory_location_balance_subquery("inventory_summary_detail_balance")
    conditions = _inventory_summary_conditions(balances, search=search, **filters)
    conditions.append(Item.id == int(item_id))
    return (
        select(
            InventoryReceipt.batch.label("batch"),
            InventoryReceipt.mfg_date.label("mfg_date"),
            InventoryReceipt.exp_date.label("exp_date"),
            Location.id.label("location_id"),
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.main_location.label("main_location"),
            Location.rack.label("rack"),
            Location.level.label("level"),
            Location.location_kind.label("location_kind"),
            func.coalesce(func.sum(balances.c.remaining_qty), 0).label("qty"),
            func.coalesce(func.sum(balances.c.available_qty), 0).label("available_qty"),
        )
        .select_from(InventoryReceipt)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(Supplier, Supplier.id == Item.supplier_id)
        .join(ItemType, ItemType.id == Item.item_type_id)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(*conditions)
        .group_by(
            InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date,
            Location.id, Warehouse.warehouse_code, Location.main_location, Location.rack,
            Location.level, Location.location_kind,
        )
        .order_by(
            InventoryReceipt.exp_date.asc(), InventoryReceipt.batch.asc(),
            Warehouse.warehouse_code.asc().nullsfirst(), Location.rack.asc().nullsfirst(),
            Location.level.asc().nullsfirst(), Location.id.asc(),
        )
    )


def direct_pending_batches_statement(search: str = ""):
    """Direct physical receipt batches still waiting for Location allocation."""
    from app.modules.inventory.models import INBOUND_SOURCE_DIRECT, InboundReceipt, InboundReceiptBatch, InboundReceiptLine
    from app.modules.shipments.models import ShipmentLine
    stmt = (
        select(InboundReceiptBatch)
        .join(InboundReceiptLine, InboundReceiptLine.id == InboundReceiptBatch.inbound_receipt_line_id)
        .join(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
        .join(Item, Item.id == InboundReceiptLine.item_id)
        .where(InboundReceipt.source_type == INBOUND_SOURCE_DIRECT, InboundReceiptBatch.inventory_receipt_id.is_(None))
        .options(
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.item),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.receipt),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.purchase_order),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.shipment),
        )
    )
    q=(search or "").strip()
    if q:
        pattern=f"%{q}%"
        stmt=stmt.where(or_(InboundReceipt.receipt_ref.ilike(pattern), InboundReceiptBatch.batch.ilike(pattern), Item.item_code.ilike(pattern), Item.item_name.ilike(pattern)))
    return stmt.order_by(InboundReceiptBatch.created_at.desc(), InboundReceiptBatch.id.desc())


def pending_allocation_lines_statement(search: str = "", *, source_type: str = ""):
    """Central line-level queue for Good Qty still requiring Batch/Location allocation.

    Purchase physical receipts intentionally arrive here before any Batch exists.
    Direct receipts may already contain normalized Batches; both sources use the
    same allocation engine and fully allocated lines leave this query.
    """
    from app.modules.inventory.models import InboundReceipt, InboundReceiptBatch, InboundReceiptLine
    from app.modules.procurement.models import PurchaseOrder
    from app.modules.shipments.models import Shipment, ShipmentLine, WarehouseReceipt

    batch_qty = (
        select(func.coalesce(func.sum(InboundReceiptBatch.quantity), 0))
        .where(InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id)
        .correlate(InboundReceiptLine)
        .scalar_subquery()
    )
    unallocated_batch = exists(
        select(1).where(
            InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id,
            InboundReceiptBatch.inventory_receipt_id.is_(None),
        )
    )
    placement_balances = inventory_location_balance_subquery("pending_line_unallocated_balance")
    unallocated_current = exists(
        select(1)
        .select_from(InboundReceiptBatch)
        .join(placement_balances, placement_balances.c.receipt_id == InboundReceiptBatch.inventory_receipt_id)
        .join(Location, Location.id == placement_balances.c.location_id)
        .where(
            InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id,
            Location.location_kind == LOCATION_KIND_UNALLOCATED,
            placement_balances.c.remaining_qty > 0,
        )
    )
    batch_search = lambda pattern: exists(
        select(1).where(
            InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id,
            InboundReceiptBatch.batch.ilike(pattern),
        )
    )

    stmt = (
        select(InboundReceiptLine)
        .join(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
        .join(Item, Item.id == InboundReceiptLine.item_id)
        .outerjoin(ShipmentLine, ShipmentLine.id == InboundReceiptLine.shipment_line_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == ShipmentLine.purchase_order_id)
        .outerjoin(Shipment, Shipment.id == InboundReceipt.shipment_id)
        .where(
            InboundReceiptLine.good_qty > 0,
            or_(batch_qty < InboundReceiptLine.good_qty, unallocated_batch, unallocated_current),
            or_(InboundReceipt.source_type == "DIRECT", Shipment.status == "RECEIVED_IN_WAREHOUSE"),
        )
        .options(
            joinedload(InboundReceiptLine.item),
            joinedload(InboundReceiptLine.receipt),
            joinedload(InboundReceiptLine.warehouse_receipt),
            joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.purchase_order),
            joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.shipment),
            selectinload(InboundReceiptLine.batches).joinedload(InboundReceiptBatch.inventory_receipt),
        )
    )
    if source_type in {"PURCHASE", "DIRECT"}:
        stmt = stmt.where(InboundReceipt.source_type == source_type)
    q = (search or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            InboundReceipt.receipt_ref.ilike(pattern),
            Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern),
            PurchaseOrder.po_ref.ilike(pattern), Shipment.shipment_ref.ilike(pattern),
            batch_search(pattern),
        ))
    return stmt.order_by(InboundReceipt.created_at.desc(), InboundReceiptLine.id.desc())


def pending_allocation_batches_statement(search: str = "", *, source_type: str = ""):
    """Central queue for unallocated Good batches from Purchase and Direct receipts."""
    from app.modules.inventory.models import InboundReceipt, InboundReceiptBatch, InboundReceiptLine
    from app.modules.procurement.models import PurchaseOrder
    from app.modules.shipments.models import Shipment, ShipmentLine
    stmt = (
        select(InboundReceiptBatch)
        .join(InboundReceiptLine, InboundReceiptLine.id == InboundReceiptBatch.inbound_receipt_line_id)
        .join(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
        .join(Item, Item.id == InboundReceiptLine.item_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InboundReceipt.purchase_order_id)
        .outerjoin(Shipment, Shipment.id == InboundReceipt.shipment_id)
        .where(
            InboundReceiptLine.good_qty > 0, InboundReceiptBatch.quantity > 0, InboundReceiptBatch.inventory_receipt_id.is_(None),
            or_(InboundReceipt.source_type == "DIRECT", Shipment.status == "RECEIVED_IN_WAREHOUSE"),
        )
        .options(
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.item),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.receipt),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.purchase_order),
            joinedload(InboundReceiptBatch.line).joinedload(InboundReceiptLine.shipment_line).joinedload(ShipmentLine.shipment),
        )
    )
    if source_type in {"PURCHASE", "DIRECT"}:
        stmt = stmt.where(InboundReceipt.source_type == source_type)
    q=(search or "").strip()
    if q:
        pattern=f"%{q}%"
        stmt=stmt.where(or_(
            InboundReceipt.receipt_ref.ilike(pattern), InboundReceiptBatch.batch.ilike(pattern),
            Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern),
            PurchaseOrder.po_ref.ilike(pattern), Shipment.shipment_ref.ilike(pattern),
        ))
    return stmt.order_by(InboundReceiptBatch.created_at.desc(), InboundReceiptBatch.id.desc())
