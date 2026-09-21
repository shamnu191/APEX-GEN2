from sqlalchemy import case, exists, func, or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.modules.inventory.balances import inventory_location_balance_subquery, inventory_receipt_balance_subquery
from app.modules.inventory.models import (
    STOCK_ISSUE_ACTIVE, STOCK_ISSUE_CLEAR, STOCK_ISSUE_RESOLVED,
    InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval,
)
from app.modules.items.models import Item
from app.modules.locations.models import Location
from app.modules.procurement.models import PurchaseOrder
from app.modules.shipments.models import WarehouseReceipt


def _with_relations(stmt):
    return stmt.options(
        joinedload(InventoryReceipt.item),
        joinedload(InventoryReceipt.creator),
        selectinload(InventoryReceipt.allocations).joinedload(InventoryReceiptLocation.location),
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
            InventoryReceipt.batch.label("batch"),
            InventoryReceipt.mfg_date.label("mfg_date"),
            InventoryReceipt.exp_date.label("exp_date"),
            InventoryReceipt.sfda_status.label("sfda_status"),
            InventoryReceipt.stock_issue_status.label("stock_issue_status"),
            InventoryReceipt.stock_issue_reason.label("stock_issue_reason"),
            Location.id.label("location_id"),
            Location.main_location.label("main_location"),
            Location.rack.label("rack"),
            Location.level.label("level"),
            func.sum(balances.c.remaining_qty).label("location_qty"),
        )
        .select_from(InventoryReceipt)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == InventoryReceipt.purchase_order_id)
        .join(balances, balances.c.receipt_id == InventoryReceipt.id)
        .join(Location, Location.id == balances.c.location_id)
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
        InventoryReceipt.batch,
        InventoryReceipt.mfg_date,
        InventoryReceipt.exp_date,
        InventoryReceipt.sfda_status,
        InventoryReceipt.stock_issue_status,
        InventoryReceipt.stock_issue_reason,
        Location.id,
        Location.main_location,
        Location.rack,
        Location.level,
    ).subquery("stock_by_location")


def inventory_stock_report_statement(search: str = "", *, sfda_status: str = "", flag_status: str = "", warehouse_id: int | None = None):
    """One row per PO + Item + Batch + MFG + EXP with Locations aggregated last."""
    by_location = _stock_report_location_subquery(search, sfda_status=sfda_status, flag_status=flag_status, warehouse_id=warehouse_id)
    location_name = case(
        (by_location.c.rack.is_(None), by_location.c.main_location),
        else_=func.concat(by_location.c.main_location, " - ", by_location.c.rack, " - ", func.coalesce(by_location.c.level, "Not Assigned")),
    )
    location_text = func.concat(location_name, " (", func.to_char(by_location.c.location_qty, "FM999,999,999,999,999,990"), ")")
    return (
        select(
            by_location.c.purchase_order_id,
            by_location.c.po_ref,
            by_location.c.item_code,
            by_location.c.nupco_code,
            by_location.c.item_name,
            by_location.c.batch,
            by_location.c.mfg_date,
            by_location.c.exp_date,
            by_location.c.sfda_status,
            by_location.c.stock_issue_status,
            by_location.c.stock_issue_reason,
            func.sum(by_location.c.location_qty).label("total_quantity"),
            func.string_agg(location_text, "; ").label("locations"),
        )
        .group_by(
            by_location.c.purchase_order_id,
            by_location.c.po_ref,
            by_location.c.item_id,
            by_location.c.item_code,
            by_location.c.nupco_code,
            by_location.c.item_name,
            by_location.c.batch,
            by_location.c.mfg_date,
            by_location.c.exp_date,
            by_location.c.sfda_status,
            by_location.c.stock_issue_status,
            by_location.c.stock_issue_reason,
        )
        .order_by(
            by_location.c.po_ref.asc().nullsfirst(),
            by_location.c.item_code.asc(),
            by_location.c.batch.asc(),
            by_location.c.mfg_date.asc(),
            by_location.c.exp_date.asc(),
        )
    )


# Backward-compatible name retained for any internal import that still uses it.
def inventory_export_statement(search: str = ""):
    return inventory_stock_report_statement(search)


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
            or_(batch_qty < InboundReceiptLine.good_qty, unallocated_batch),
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
