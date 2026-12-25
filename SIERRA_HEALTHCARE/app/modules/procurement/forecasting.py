"""Read-only APEX procurement forecast using canonical BIGINT lineage.

Every supply unit occurs in exactly one *current* bucket. This is an
independent reporting query layer, not a second inventory/PO ledger.
"""
from __future__ import annotations

from sqlalchemy import and_, case, exists, func, literal, or_, select, false

from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.procurement.models import (
    APPROVED_CANCELLATION_ACTIONS, PO_STATUS_CANCELLED, PO_STATUS_DRAFT,
    PO_STATUS_SUPPLIER_NOT_CONFIRMED, PurchaseOrder, PurchaseOrderLine,
    PurchaseOrderCancellationAction, SupplierResponseLine,
)
from SIERRA_HEALTHCARE.app.modules.shipments.models import (
    Shipment, ShipmentLine, ShipmentLineBatch, WarehouseReceipt,
    SHIPMENT_DISPATCHED, SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED,
    SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_RECEIVED_WAREHOUSE,
)
from SIERRA_HEALTHCARE.app.modules.inventory.item_analysis import _stock_by_item_subquery, _operations_by_item_subquery

BUCKETS = ("ordered", "dispatched", "in_transit", "in_port", "cleared")
SORTS = frozenset(("ITEM_NAME", "REQUIREMENT", "AVAILABLE", "INBOUND", "SHORTFALL"))
FORECAST_FILTERS = frozenset(("", "CURRENT_SHORTAGE", "COVERED_AVAILABLE", "COVERED_INBOUND", "STILL_SHORT", "SURPLUS"))


def _effective_po_lines(*, supplier_id=None):
    """One row per canonical PO line, after supplier response and approved cancels.

    Draft/fully cancelled/explicitly refused orders are excluded. Actual supplier
    confirmation is shown intact, while future physical supply stays bounded by
    the canonical uncancelled PO quantity.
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
    active_ordered = func.greatest(0, PurchaseOrderLine.ordered_qty - func.coalesce(canceled.c.cancelled, 0))
    confirmed = case((SupplierResponseLine.response_recorded.is_(True),
        func.greatest(0,SupplierResponseLine.approved_qty)),else_=0)
    effective_confirmed = func.least(confirmed,active_ordered)
    effective = case((SupplierResponseLine.response_recorded.is_(True),effective_confirmed),else_=active_ordered)
    stmt = (
        select(
            PurchaseOrderLine.id.label("po_line_id"), PurchaseOrderLine.item_id.label("item_id"),
            PurchaseOrder.id.label("po_id"), PurchaseOrder.po_ref.label("po_ref"),
            PurchaseOrder.supplier_id.label("supplier_id"), Supplier.name.label("supplier_name"),
            PurchaseOrderLine.procurement_route,
            effective.label("effective_qty"),
            confirmed.label("supplier_confirmed_qty"),
            effective_confirmed.label("effective_confirmed_qty"),
            func.greatest(confirmed-active_ordered,0).label("additional_confirmed_qty"),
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
            Shipment.dispatch_id.label("dispatch_id"),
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


def _pipeline_projection_by_po_line(po_lines, shipped):
    """Shared receipt/Dispatch offsets without changing a report's quantity basis.

    PO inputs require only po_line_id and procurement_route. Shipment inputs
    provide po_line_id, dispatch_id, shipped_qty, inbound_qty and stage, so a
    caller can retain its existing active-record and historical-receipt scope.
    Return line offsets and matching Shipment detail rows from one CTE graph.
    """
    from .receiving_balance import receipt_totals_by_po_line, commitment_projection_by_po_line
    received = receipt_totals_by_po_line(select(po_lines.c.po_line_id))
    # A Supplier rename can return a locally received line to the international
    # route. Match only its actual direct receipts against older canonical
    # Dispatch capacity; never charge them again against a newer Dispatch.
    affected_ids = select(po_lines.c.po_line_id).where(
        po_lines.c.procurement_route != "LOCAL_FACTORY",
        exists(select(WarehouseReceipt.id).where(
            WarehouseReceipt.purchase_order_line_id == po_lines.c.po_line_id,
            WarehouseReceipt.shipment_id.is_(None))),
    )
    commitments, capacity = commitment_projection_by_po_line(affected_ids)
    matched_local = func.greatest(
        commitments.c.direct_local_received - commitments.c.unpaired_local, 0)
    older_capacity = func.coalesce(func.sum(capacity.c.quantity).over(
        partition_by=capacity.c.line_id,
        order_by=(capacity.c.occurred_at, capacity.c.dispatch_id),
        rows=(None, -1)), 0)
    local_credit = (
        select(capacity.c.line_id, capacity.c.dispatch_id,
               func.least(capacity.c.quantity,
                   func.greatest(matched_local - older_capacity, 0)).label("quantity"))
        .join(commitments, commitments.c.line_id == capacity.c.line_id)
        .subquery("forecast_local_dispatch_credit")
    )
    # Explicit Shipment receipts have already been deducted by shipped.inbound_qty.
    # Apply only the remaining direct-local credit, preserving each Shipment's
    # recorded stage and leaving unrelated international lines unchanged.
    shipment_inbound = func.greatest(
        shipped.c.inbound_qty - func.coalesce(local_credit.c.quantity, 0), 0)
    local = po_lines.c.procurement_route == "LOCAL_FACTORY"
    shipment_rows = (
        select(*shipped.c,
               case((local, 0), else_=shipment_inbound).label("remaining_inbound_qty"))
        .select_from(shipped)
        .join(po_lines, po_lines.c.po_line_id == shipped.c.po_line_id)
        .outerjoin(local_credit, and_(local_credit.c.line_id == shipped.c.po_line_id,
                                     local_credit.c.dispatch_id == shipped.c.dispatch_id))
        .subquery("forecast_shipment_balance")
    )
    # First aggregate Shipment rows to PO-line identity. Avoid PO * shipment *
    # receipt * stock cardinality multiplication.
    shipment_sum = (
        select(shipment_rows.c.po_line_id,
               func.coalesce(func.sum(shipment_rows.c.shipped_qty), 0).label("shipped_total"),
               *[func.coalesce(func.sum(case((shipment_rows.c.stage == bucket, shipment_rows.c.remaining_inbound_qty), else_=0)), 0).label(bucket)
                 for bucket in BUCKETS if bucket != "ordered"])
        .group_by(shipment_rows.c.po_line_id)
        .subquery("forecast_shipments_by_po_line")
    )
    # A converted Sierra order may retain old Shipment history. Its current
    # local supply subtracts all actual receipts once and needs no import stage.
    # International orders keep their existing current Shipment buckets.
    offsets = (
        select(
            po_lines.c.po_line_id,
            func.coalesce(shipment_sum.c.shipped_total, 0).label("shipped_total"),
            func.coalesce(commitments.c.unpaired_local, 0).label("unpaired_local"),
            func.coalesce(received.c.received, 0).label("physical_received"),
            *[case((local,0),else_=func.coalesce(shipment_sum.c[bucket],0)).label(bucket) for bucket in BUCKETS if bucket != "ordered"],
        )
        .select_from(po_lines)
        .outerjoin(shipment_sum, shipment_sum.c.po_line_id == po_lines.c.po_line_id)
        .outerjoin(received, received.c.line_id == po_lines.c.po_line_id)
        .outerjoin(commitments, commitments.c.line_id == po_lines.c.po_line_id)
        .subquery("forecast_po_line_offsets")
    )
    return offsets, shipment_rows


def _pipeline_balance_by_po_line(po_lines, shipped):
    """Compatibility accessor for reports that need aggregate offsets only."""
    offsets, _ = _pipeline_projection_by_po_line(po_lines, shipped)
    return offsets


def _pipeline_by_item(po_lines, shipped):
    offsets = _pipeline_balance_by_po_line(po_lines, shipped)
    local = po_lines.c.procurement_route == "LOCAL_FACTORY"
    line_balance = (
        select(
            po_lines.c.item_id, po_lines.c.supplier_id, po_lines.c.supplier_name,
            case((local, func.greatest(po_lines.c.effective_qty - offsets.c.physical_received, 0)),
                 else_=func.greatest(po_lines.c.effective_qty - offsets.c.shipped_total
                                    - offsets.c.unpaired_local, 0)).label("ordered"),
            *[offsets.c[bucket] for bucket in BUCKETS if bucket != "ordered"],
        )
        .select_from(po_lines)
        .join(offsets, offsets.c.po_line_id == po_lines.c.po_line_id)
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
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern)))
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
