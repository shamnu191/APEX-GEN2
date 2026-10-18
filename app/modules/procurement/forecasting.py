"""Read-only APEX procurement forecast using canonical BIGINT lineage.

Every supply unit occurs in exactly one *current* bucket. This is an
independent reporting query layer, not a second inventory/PO ledger.
"""
from __future__ import annotations

from sqlalchemy import case, exists, func, literal, or_, select, false

from app.modules.items.models import Item
from app.modules.item_types.models import ItemType
from app.modules.suppliers.models import Supplier
from app.modules.procurement.models import (
    APPROVED_CANCELLATION_ACTIONS, PO_STATUS_CANCELLED, PO_STATUS_DRAFT,
    PO_STATUS_SUPPLIER_NOT_CONFIRMED, PurchaseOrder, PurchaseOrderLine,
    PurchaseOrderCancellationAction, SupplierResponseLine,
)
from app.modules.shipments.models import (
    Shipment, ShipmentLine, ShipmentLineBatch, WarehouseReceipt,
    SHIPMENT_DISPATCHED, SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED,
    SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_RECEIVED_WAREHOUSE,
)
from app.modules.inventory.item_analysis import _stock_by_item_subquery, _operations_by_item_subquery

BUCKETS = ("ordered", "dispatched", "in_transit", "in_port", "cleared")
SORTS = frozenset(("ITEM_NAME", "REQUIREMENT", "AVAILABLE", "INBOUND", "SHORTFALL"))
FORECAST_FILTERS = frozenset(("", "CURRENT_SHORTAGE", "COVERED_AVAILABLE", "COVERED_INBOUND", "STILL_SHORT", "SURPLUS"))


def _effective_po_lines(*, supplier_id=None):
    """One row per canonical PO line, after supplier response and approved cancels.

    Draft/fully cancelled/explicitly refused orders are excluded. The supplier
    approval, if recorded, supersedes the originally ordered quantity.
    """
    canceled = (
        select(
            PurchaseOrderCancellationAction.purchase_order_line_id.label("po_line_id"),
            func.coalesce(func.sum(PurchaseOrderCancellationAction.approved_cancel_qty), 0).label("cancelled"),
        )
        .where(PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
               PurchaseOrderCancellationAction.purchase_order_line_id.is_not(None))
        .group_by(PurchaseOrderCancellationAction.purchase_order_line_id)
        .subquery("forecast_cancel_by_line")
    )
    base = case(
        (SupplierResponseLine.id.is_not(None), SupplierResponseLine.approved_qty),
        else_=PurchaseOrderLine.ordered_qty,
    )
    stmt = (
        select(
            PurchaseOrderLine.id.label("po_line_id"), PurchaseOrderLine.item_id.label("item_id"),
            PurchaseOrder.id.label("po_id"), PurchaseOrder.po_ref.label("po_ref"),
            PurchaseOrder.supplier_id.label("supplier_id"), Supplier.name.label("supplier_name"),
            func.greatest(0, base - func.coalesce(canceled.c.cancelled, 0)).label("effective_qty"),
            case((SupplierResponseLine.id.is_not(None),
                  func.greatest(0, SupplierResponseLine.approved_qty - func.coalesce(canceled.c.cancelled, 0))),
                 else_=0).label("supplier_confirmed_qty"),
        )
        .select_from(PurchaseOrderLine)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .outerjoin(SupplierResponseLine, SupplierResponseLine.purchase_order_line_id == PurchaseOrderLine.id)
        .outerjoin(canceled, canceled.c.po_line_id == PurchaseOrderLine.id)
        .where(PurchaseOrder.status.notin_((PO_STATUS_DRAFT, PO_STATUS_CANCELLED, PO_STATUS_SUPPLIER_NOT_CONFIRMED)))
    )
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == int(supplier_id))
    return stmt.subquery("forecast_po_line")


def _received_by_shipment_line():
    """Accounted physical receipts; damage/missing do not re-enter future supply.

    Receipt records may identify a shipment line directly or through its
    canonical shipment-line batch ID. Never match on batch display text.
    """
    line_id = func.coalesce(WarehouseReceipt.shipment_line_id, ShipmentLineBatch.shipment_line_id)
    return (
        select(line_id.label("shipment_line_id"),
               func.coalesce(func.sum(WarehouseReceipt.received_qty), 0).label("accounted_qty"),
               func.coalesce(func.sum(WarehouseReceipt.accepted_qty), 0).label("good_qty"))
        .select_from(WarehouseReceipt)
        .outerjoin(ShipmentLineBatch, ShipmentLineBatch.id == WarehouseReceipt.shipment_line_batch_id)
        .where(line_id.is_not(None))
        .group_by(line_id)
        .subquery("forecast_received_by_line")
    )


def _shipments_by_line():
    """One row per active ShipmentLine with only unreceived physical quantity.

    In partially received terminal shipments, the unreceived remainder is
    still awaiting receiving and belongs to CLEARED, not RECEIVED.
    """
    received = _received_by_shipment_line()
    remaining = func.greatest(0, ShipmentLine.shipped_qty - func.coalesce(received.c.accounted_qty, 0))
    current_stage = case(
        (Shipment.status == SHIPMENT_DISPATCHED, literal("dispatched")),
        (Shipment.status == SHIPMENT_IN_TRANSIT, literal("in_transit")),
        (Shipment.status == SHIPMENT_ARRIVED, literal("in_port")),
        (Shipment.status.in_((SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE)), literal("cleared")),
        else_=literal("cleared"),
    )
    return (
        select(
            ShipmentLine.id.label("shipment_line_id"),
            ShipmentLine.purchase_order_line_id.label("po_line_id"),
            ShipmentLine.item_id.label("item_id"),
            Shipment.id.label("shipment_id"), Shipment.shipment_ref.label("shipment_ref"),
            ShipmentLine.shipped_qty.label("shipped_qty"), Shipment.status.label("shipment_status"),
            Shipment.dispatch_date.label("dispatch_date"), Shipment.expected_arrival_date.label("eta"),
            Shipment.actual_port_arrival_date.label("port_date"),
            Shipment.cleared_from_port_date.label("cleared_date"),
            func.coalesce(received.c.accounted_qty, 0).label("received_qty"),
            func.coalesce(received.c.good_qty, 0).label("good_qty"),
            remaining.label("inbound_qty"), current_stage.label("stage"),
        )
        .select_from(ShipmentLine)
        .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
        .outerjoin(received, received.c.shipment_line_id == ShipmentLine.id)
        .where(Shipment.is_active.is_(True))
        .subquery("forecast_shipments_current")
    )


def _pipeline_by_item(po_lines, shipped):
    # First aggregate Shipment rows to PO-line identity. Avoid PO * shipment *
    # receipt * stock cardinality multiplication.
    shipment_sum = (
        select(shipped.c.po_line_id,
               func.coalesce(func.sum(shipped.c.shipped_qty), 0).label("shipped_total"),
               *[func.coalesce(func.sum(case((shipped.c.stage == bucket, shipped.c.inbound_qty), else_=0)), 0).label(bucket)
                 for bucket in BUCKETS if bucket != "ordered"])
        .group_by(shipped.c.po_line_id)
        .subquery("forecast_shipments_by_po_line")
    )
    line_balance = (
        select(
            po_lines.c.item_id, po_lines.c.supplier_id, po_lines.c.supplier_name,
            func.greatest(po_lines.c.effective_qty - func.coalesce(shipment_sum.c.shipped_total, 0), 0).label("ordered"),
            *[func.coalesce(shipment_sum.c[bucket], 0).label(bucket) for bucket in BUCKETS if bucket != "ordered"],
        )
        .select_from(po_lines)
        .outerjoin(shipment_sum, shipment_sum.c.po_line_id == po_lines.c.po_line_id)
        .subquery("forecast_po_line_balance")
    )
    return (
        select(line_balance.c.item_id,
               func.count(func.distinct(line_balance.c.supplier_id)).label("supplier_count"),
               func.max(line_balance.c.supplier_name).label("active_supplier_name"),
               *[func.coalesce(func.sum(line_balance.c[b]), 0).label(b) for b in BUCKETS])
        .group_by(line_balance.c.item_id)
        .subquery("forecast_item_pipeline")
    )


def forecast_statement(user, *, filters, can_see_stock: bool, can_see_operations: bool):
    """One Item per row; every domain aggregated independently in PostgreSQL."""
    po_lines = _effective_po_lines(supplier_id=filters.get("supplier_id"))
    shipped = _shipments_by_line()
    pipeline = _pipeline_by_item(po_lines, shipped)
    stock = _stock_by_item_subquery(warehouse_id=filters.get("warehouse_id")) if can_see_stock else None
    operations = _operations_by_item_subquery(user) if can_see_operations else None
    available = func.coalesce(stock.c.available_qty, 0) if stock is not None else literal(0)
    requirement = func.coalesce(operations.c.remaining_requirement, 0) if operations is not None else literal(0)
    columns = {b: func.coalesce(pipeline.c[b], 0) for b in BUCKETS}
    inbound = sum(columns.values(), literal(0))
    projected = available + inbound
    shortfall = func.greatest(requirement - projected, 0)
    surplus = func.greatest(projected - requirement, 0)
    current_shortage = func.greatest(requirement - available, 0)
    supplier_name = case((pipeline.c.supplier_count > 1, literal("Multiple")),
                         (pipeline.c.supplier_count == 1, pipeline.c.active_supplier_name),
                         else_=Supplier.name)
    stmt = (
        select(
            Item.id.label("item_id"), Item.item_code.label("item_code"),
            Item.nupco_code.label("nupco_code"), Item.item_name.label("item_name"),
            supplier_name.label("supplier_name"), ItemType.name.label("item_type_name"),
            requirement.label("requirement"), available.label("available"),
            *[columns[b].label(b) for b in BUCKETS], inbound.label("inbound"),
            projected.label("projected"), shortfall.label("shortfall"),
            surplus.label("surplus"), current_shortage.label("current_shortage"),
        )
        .select_from(Item)
        .outerjoin(Supplier, Supplier.id == Item.supplier_id)
        .outerjoin(ItemType, ItemType.id == Item.item_type_id)
        .outerjoin(pipeline, pipeline.c.item_id == Item.id)
    )
    if stock is not None:
        stmt = stmt.outerjoin(stock, stock.c.item_id == Item.id)
    if operations is not None:
        stmt = stmt.outerjoin(operations, operations.c.item_id == Item.id)
    if filters.get("supplier_id"):
        supplier_id = int(filters["supplier_id"])
        stmt = stmt.where(or_(Item.supplier_id == supplier_id, exists(
            select(po_lines.c.po_line_id).where(po_lines.c.item_id == Item.id)
        )))
    if filters.get("item_type_id"):
        stmt = stmt.where(Item.item_type_id == int(filters["item_type_id"]))
    q = str(filters.get("search") or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), Item.nupco_code.ilike(pattern), Item.item_name.ilike(pattern)))
    forecast_status = filters.get("forecast_status") or ""
    if can_see_stock and can_see_operations:
        if forecast_status == "CURRENT_SHORTAGE": stmt = stmt.where(current_shortage > 0)
        elif forecast_status == "COVERED_AVAILABLE": stmt = stmt.where(requirement > 0, available >= requirement)
        elif forecast_status == "COVERED_INBOUND": stmt = stmt.where(requirement > available, projected >= requirement)
        elif forecast_status == "STILL_SHORT": stmt = stmt.where(shortfall > 0)
        elif forecast_status == "SURPLUS": stmt = stmt.where(surplus > 0)
    else:
        # Do not claim a zero-based forecast when underlying security scope is hidden.
        forecast_status = ""
    sort = filters.get("sort") or "ITEM_NAME"
    sort_expr = {"ITEM_NAME": Item.item_name, "REQUIREMENT": requirement,
                 "AVAILABLE": available, "INBOUND": inbound, "SHORTFALL": shortfall}.get(sort, Item.item_name)
    stmt = stmt.order_by(sort_expr.desc() if sort != "ITEM_NAME" else sort_expr.asc(), Item.id.asc())
    return stmt


def lifecycle_details_statement(*, item_ids=None, item_id=None, filters=None):
    """One query for full/filtered details, never one per displayed PO or Shipment."""
    filters = filters or {}
    po_lines = _effective_po_lines(supplier_id=filters.get("supplier_id"))
    shipped = _shipments_by_line()
    stmt = (
        select(po_lines.c.item_id, Item.item_code, Item.nupco_code, Item.item_name,
               po_lines.c.po_id, po_lines.c.po_ref,
               po_lines.c.po_line_id, po_lines.c.supplier_name, po_lines.c.effective_qty,
               shipped.c.shipment_id, shipped.c.shipment_ref, shipped.c.shipped_qty,
               shipped.c.shipment_status, shipped.c.dispatch_date, shipped.c.eta,
               shipped.c.port_date, shipped.c.cleared_date, shipped.c.received_qty,
               shipped.c.good_qty, shipped.c.inbound_qty, shipped.c.stage)
        .select_from(po_lines)
        .join(Item, Item.id == po_lines.c.item_id)
        .outerjoin(shipped, shipped.c.po_line_id == po_lines.c.po_line_id)
    )
    if item_id is not None:
        stmt = stmt.where(po_lines.c.item_id == int(item_id))
    if item_ids is not None:
        stmt = stmt.where(po_lines.c.item_id.in_(item_ids))
    return stmt.order_by(po_lines.c.item_id, po_lines.c.po_id, po_lines.c.po_line_id, shipped.c.shipment_id)


def forecast_totals_statement(statement):
    records = statement.order_by(None).subquery("forecast_totals_filtered")
    return select(func.count(records.c.item_id).label("item_count"),
                  *[func.coalesce(func.sum(records.c[k]), 0).label(k)
                    for k in ("requirement", "available", *BUCKETS, "inbound", "projected", "shortfall", "surplus")])
