"""Read-only Item Analysis procurement projection (canonical BIGINT lineage).

Each source is aggregated before it is joined. The actual supplier response is
shown intact; physical progress remains bounded by Ordered - effective Cancelled.
Do NOT subtract cancellations from a response that is already net. This projection
never changes Procurement, Shipment, receiving or Inventory business records.
"""
from __future__ import annotations

from sqlalchemy import case, exists, func, literal, or_, select
from SIERRA_HEALTHCARE.app.modules.procurement.models import (
    APPROVED_CANCELLATION_ACTIONS, PO_STATUS_CANCELLED, PO_STATUS_DRAFT,
    PO_STATUS_SUPPLIER_NOT_CONFIRMED, PO_STATUS_EMAIL_FAILED, PO_STATUS_WAITING_SUPPLIER_REVIEW, PurchaseOrder, PurchaseOrderLine,
    PurchaseOrderCancellationAction,
    PurchaseOrderDispatch, PurchaseOrderDispatchLine, SupplierResponse, SupplierResponseLine,
)
from SIERRA_HEALTHCARE.app.modules.shipments.models import (
    Shipment, ShipmentLine, ShipmentLineBatch, WarehouseReceipt,
    SHIPMENT_DISPATCHED, SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED,
    SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE,
)

CYCLE_COLUMNS = (
    ("ORDERED", "Effective Ordered Quantity", "ordered_qty"),
    ("SUPPLIER_CONFIRMED", "Supplier Confirmed Quantity — Total", "supplier_confirmed_qty"),
    ("SUPPLIER_ADDITIONAL", "Additional Confirmed Quantity", "additional_confirmed_qty"),
    ("READY_TO_SHIP", "Ready to Ship Quantity", "ready_to_ship_qty"),
    ("TOTAL_DISPATCHED", "Total Dispatched Quantity — Cumulative", "total_dispatched_qty"),
    ("DISPATCHED", "Dispatched — Current Stage", "dispatched_qty"),
    ("IN_TRANSIT", "In Transit Quantity", "in_transit_qty"),
    ("IN_PORT", "Arrived at Port Quantity", "in_port_qty"),
    ("CLEARED", "Cleared / Ready for Receiving Quantity", "cleared_qty"),
    ("RECEIVED", "Received Good Quantity", "received_qty"),
    ("REMAINING_TO_DISPATCH", "Remaining to Dispatch Quantity", "remaining_to_dispatch_qty"),
    ("SUPPLIER_SHORTFALL", "Supplier Shortfall Quantity", "supplier_shortfall_qty"),
    # Retain previously supported URLs without silently changing their meaning.
    ("ORDERED_NOT_DISPATCHED", "Ordered Not Dispatched (Order Basis)", "ordered_not_dispatched_qty"),
    ("RECEIVED_DAMAGE", "Received Damaged Quantity", "received_damage_qty"),
    ("RECEIVED_MISSING", "Receipt Missing Quantity", "received_missing_qty"),
)
COLUMN_BY_KEY = {key: (label, column) for key, label, column in CYCLE_COLUMNS}
CYCLE_SORT_KEYS = frozenset(COLUMN_BY_KEY)
REVIEW_COLUMNS = ("excess_dispatch_qty", "unclassified_dispatch_qty", "legacy_confirmed_qty", "receipt_overage_qty")
CYCLE_SCOPE_NOTE = (
    "Procurement / shipment metrics cover matching PO lines across all warehouses: "
    "POs and shipments have no destination-warehouse FK. Warehouse and stock filters "
    "scope physical stock / matching Items, not the destination of a PO. Received "
    "means confirmed Good Quantity; damage and missing quantities are separate. "
    "Ready to Ship means valid staged units not yet dispatched; it is not warehouse stock or extra supply to add to ordered/confirmed totals. "
    "Cumulative dispatched overlaps current stages and is not an additional stage. "
    "Shortfall is shown after a supplier response. Ambiguous legacy receipts without a line/batch FK are not assigned to multi-line shipments."
)


def parse_cycle_columns(value: str) -> tuple[str, ...]:
    """Whitelist and canonical order are shared by screen and Excel."""
    raw = [v.strip().upper() for v in str(value or "").split(",") if v.strip()]
    retired = {"PRODUCT_READY", "READY_FOR_DISPATCH"}
    if len(raw) > len(CYCLE_COLUMNS) + len(retired) or any(v not in COLUMN_BY_KEY and v not in retired for v in raw):
        raise ValueError("Invalid Procurement / Shipment column selection.")
    chosen = set(raw) - retired
    return tuple(key for key, _, _ in CYCLE_COLUMNS if key in chosen)


def _confirmed_po_lines(*, supplier_id=None,item_ids=None):
    line_ids=select(PurchaseOrderLine.id).where(PurchaseOrderLine.item_id.in_(item_ids)) if item_ids is not None else None
    cancelled = (select(PurchaseOrderCancellationAction.purchase_order_line_id.label("line_id"),
                        func.sum(PurchaseOrderCancellationAction.approved_cancel_qty).label("qty"))
        .where(PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
               PurchaseOrderCancellationAction.purchase_order_line_id.is_not(None),
               PurchaseOrderCancellationAction.purchase_order_line_id.in_(line_ids) if line_ids is not None else True)
        .group_by(PurchaseOrderCancellationAction.purchase_order_line_id).subquery("ia_effective_cancellations"))
    current = func.greatest(PurchaseOrderLine.ordered_qty - func.coalesce(cancelled.c.qty, 0), 0)
    # Same explicit legacy exception as Procurement po_line_progress(); a legacy
    # operational PO is not a new or repeated SupplierResponse snapshot.
    legacy = (SupplierResponse.id.is_(None)) & or_(
        exists(select(1).where(PurchaseOrderDispatch.purchase_order_id == PurchaseOrder.id)),
        (exists(select(1).where(PurchaseOrderCancellationAction.purchase_order_id == PurchaseOrder.id))
         & PurchaseOrder.status.notin_((PO_STATUS_DRAFT, PO_STATUS_EMAIL_FAILED, PO_STATUS_WAITING_SUPPLIER_REVIEW, PO_STATUS_CANCELLED))),
    )
    confirmed = case((SupplierResponseLine.response_recorded.is_(True),
                      func.greatest(SupplierResponseLine.approved_qty, 0)),
                     (legacy, current), else_=0)
    effective_confirmed = func.least(confirmed, current)
    stmt = (select(PurchaseOrderLine.id.label("po_line_id"), PurchaseOrderLine.item_id,
                   PurchaseOrderLine.procurement_route,
                   current.label("ordered_qty"), confirmed.label("supplier_confirmed_qty"),
                   effective_confirmed.label("effective_confirmed_qty"),
                   func.greatest(confirmed-current,0).label("additional_confirmed_qty"),
                   case((SupplierResponseLine.response_recorded.is_(True), func.greatest(current - confirmed, 0)), else_=0).label("supplier_shortfall_qty"),
                   case((legacy, confirmed), else_=0).label("legacy_confirmed_qty"))
        .select_from(PurchaseOrderLine)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
        .outerjoin(SupplierResponse, SupplierResponse.purchase_order_id == PurchaseOrder.id)
        .outerjoin(SupplierResponseLine, (SupplierResponseLine.supplier_response_id == SupplierResponse.id)
                   & (SupplierResponseLine.purchase_order_line_id == PurchaseOrderLine.id))
        .outerjoin(cancelled, cancelled.c.line_id == PurchaseOrderLine.id)
        .where(PurchaseOrder.status.notin_((PO_STATUS_DRAFT, PO_STATUS_CANCELLED, PO_STATUS_SUPPLIER_NOT_CONFIRMED))))
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == int(supplier_id))
    if item_ids is not None:
        stmt = stmt.where(PurchaseOrderLine.item_id.in_(item_ids))
    return stmt.subquery("ia_current_po_lines")


def _current_shipments(*,po_line_ids=None):
    # Legacy receipt header without line/batch FK is assigned only when the
    # shipment has exactly ONE canonical line. Multi-line unknowns are not guessed.
    shipment_ids=select(ShipmentLine.shipment_id).where(ShipmentLine.purchase_order_line_id.in_(po_line_ids)) if po_line_ids is not None else None
    sole = (select(ShipmentLine.shipment_id, func.min(ShipmentLine.id).label("line_id"))
            .where(ShipmentLine.shipment_id.in_(shipment_ids) if shipment_ids is not None else True)
            .group_by(ShipmentLine.shipment_id).having(func.count(ShipmentLine.id) == 1).subquery("ia_sole_shipment_line"))
    receipt_line = func.coalesce(WarehouseReceipt.shipment_line_id, ShipmentLineBatch.shipment_line_id, sole.c.line_id)
    receipts = (select(receipt_line.label("shipment_line_id"),
                       func.sum(WarehouseReceipt.received_qty).label("accounted"),
                       func.sum(WarehouseReceipt.accepted_qty).label("good"),
                       func.sum(func.coalesce(WarehouseReceipt.missing_qty, 0)).label("missing"),
                       func.sum(WarehouseReceipt.received_qty - WarehouseReceipt.accepted_qty
                                - func.coalesce(WarehouseReceipt.missing_qty, 0)).label("damage"))
        .select_from(WarehouseReceipt)
        .outerjoin(ShipmentLineBatch, ShipmentLineBatch.id == WarehouseReceipt.shipment_line_batch_id)
        .outerjoin(sole, sole.c.shipment_id == WarehouseReceipt.shipment_id)
        .where(receipt_line.is_not(None),WarehouseReceipt.shipment_id.in_(shipment_ids) if shipment_ids is not None else True).group_by(receipt_line).subquery("ia_receipts_by_shipment_line"))
    remaining = func.greatest(ShipmentLine.shipped_qty - func.coalesce(receipts.c.accounted, 0), 0)
    stage = case((Shipment.status == SHIPMENT_DISPATCHED, "dispatched"),
                 (Shipment.status == SHIPMENT_IN_TRANSIT, "in_transit"),
                 (Shipment.status == SHIPMENT_ARRIVED, "in_port"),
                 (Shipment.status.in_((SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE)), "cleared"),
                 else_="unclassified")
    return (select(ShipmentLine.purchase_order_line_id.label("po_line_id"),
                   Shipment.dispatch_id.label("dispatch_id"),
                   ShipmentLine.shipped_qty.label("shipped"), remaining.label("inbound"), stage.label("stage"),
                   func.coalesce(receipts.c.good, 0).label("good"),
                   func.coalesce(receipts.c.damage, 0).label("damage"),
                   func.coalesce(receipts.c.missing, 0).label("missing"),
                   func.greatest(func.coalesce(receipts.c.accounted, 0) - ShipmentLine.shipped_qty, 0).label("receipt_overage_qty"))
        .select_from(ShipmentLine).join(Shipment, Shipment.id == ShipmentLine.shipment_id)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == Shipment.dispatch_id)
        .outerjoin(receipts, receipts.c.shipment_line_id == ShipmentLine.id)
        .where(Shipment.is_active.is_(True), PurchaseOrderDispatch.is_active.is_(True),
               ShipmentLine.purchase_order_line_id.in_(po_line_ids) if po_line_ids is not None else True).subquery("ia_current_shipments"))


def procurement_cycle_by_item(*, supplier_id=None, include_ready=True,item_ids=None):
    """One row per Item; no screen/export calculation fork or stock writes."""
    po = _confirmed_po_lines(supplier_id=supplier_id,item_ids=item_ids)
    po_line_ids=select(po.c.po_line_id) if item_ids is not None else None
    shipped = _current_shipments(po_line_ids=po_line_ids)
    from SIERRA_HEALTHCARE.app.modules.procurement.forecasting import _pipeline_balance_by_po_line
    # Keep this report's established receipt/legacy resolution and quantity
    # bases; reuse only the canonical future-supply overlap projection.
    pipeline_shipments=(select(shipped.c.po_line_id,shipped.c.dispatch_id,
        shipped.c.shipped.label("shipped_qty"),shipped.c.inbound.label("inbound_qty"),shipped.c.stage)
        .subquery("ia_pipeline_shipments"))
    future=_pipeline_balance_by_po_line(po,pipeline_shipments)
    ready = None
    if include_ready:
        from SIERRA_HEALTHCARE.app.modules.procurement.ready_queries import active_ready_by_po_line
        ready = active_ready_by_po_line(select(po.c.po_line_id))
    ready_qty = func.coalesce(ready.c.active_ready_qty, 0) if ready is not None else literal(0)
    stage_keys = ("dispatched", "in_transit", "in_port", "cleared")
    shipments = (select(shipped.c.po_line_id,
                        func.sum(shipped.c.shipped).label("shipment_qty"),
                        func.sum(shipped.c.good).label("received_qty"),
                        func.sum(shipped.c.damage).label("received_damage_qty"),
                        func.sum(shipped.c.missing).label("received_missing_qty"),
                        func.sum(shipped.c.receipt_overage_qty).label("receipt_overage_qty"),
                        func.sum(case((shipped.c.stage == "unclassified", shipped.c.inbound), else_=0)).label("unclassified_qty"),
                        *[func.sum(case((shipped.c.stage == stage, shipped.c.inbound), else_=0)).label(f"{stage}_qty") for stage in stage_keys])
                 .group_by(shipped.c.po_line_id).subquery("ia_shipments_by_po_line"))
    # Active Dispatch quantities are authoritative cumulative progress; do not
    # re-add milestones or count a deleted/voided dispatch.
    dispatches = (select(PurchaseOrderDispatchLine.purchase_order_line_id.label("po_line_id"),
                         func.sum(PurchaseOrderDispatchLine.dispatched_qty).label("qty"))
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .where(PurchaseOrderDispatch.is_active.is_(True),
               PurchaseOrderDispatchLine.purchase_order_line_id.in_(po_line_ids) if po_line_ids is not None else True)
        .group_by(PurchaseOrderDispatchLine.purchase_order_line_id).subquery("ia_active_dispatches"))
    cumulative = func.coalesce(dispatches.c.qty, 0)
    local_receipts = (select(WarehouseReceipt.purchase_order_line_id.label("po_line_id"),
        func.sum(WarehouseReceipt.accepted_qty).label("good"),
        func.sum(WarehouseReceipt.received_qty-WarehouseReceipt.accepted_qty-WarehouseReceipt.missing_qty).label("damage"),
        func.sum(WarehouseReceipt.missing_qty).label("missing"))
        .where(WarehouseReceipt.shipment_id.is_(None),WarehouseReceipt.purchase_order_line_id.is_not(None),
               WarehouseReceipt.purchase_order_line_id.in_(po_line_ids) if po_line_ids is not None else True)
        .group_by(WarehouseReceipt.purchase_order_line_id).subquery("ia_local_receipts"))
    international = po.c.procurement_route == "INTERNATIONAL"
    lines = (select(po.c.item_id, po.c.ordered_qty, po.c.supplier_confirmed_qty, po.c.supplier_shortfall_qty,
                    po.c.additional_confirmed_qty,
                    ready_qty.label("ready_to_ship_qty"),
                    po.c.legacy_confirmed_qty, cumulative.label("total_dispatched_qty"),
                    case((international,func.greatest(po.c.ordered_qty-cumulative-func.coalesce(future.c.unpaired_local,0),0)),else_=0).label("ordered_not_dispatched_qty"),
                    case((international,func.greatest(po.c.effective_confirmed_qty-cumulative-func.coalesce(future.c.unpaired_local,0),0)),else_=0).label("remaining_to_dispatch_qty"),
                    (func.coalesce(shipments.c.received_qty,0)+func.coalesce(local_receipts.c.good,0)).label("received_qty"),
                    (func.coalesce(shipments.c.received_damage_qty,0)+func.coalesce(local_receipts.c.damage,0)).label("received_damage_qty"),
                    (func.coalesce(shipments.c.received_missing_qty,0)+func.coalesce(local_receipts.c.missing,0)).label("received_missing_qty"),
                    func.greatest(cumulative - po.c.effective_confirmed_qty, 0).label("excess_dispatch_qty"),
                    (func.abs(cumulative - func.coalesce(shipments.c.shipment_qty, 0)) + func.coalesce(shipments.c.unclassified_qty, 0)).label("unclassified_dispatch_qty"),
                    func.coalesce(shipments.c.receipt_overage_qty,0).label("receipt_overage_qty"),
                    *[func.coalesce(future.c[stage],0).label(f"{stage}_qty") for stage in stage_keys])
        .select_from(po).outerjoin(dispatches, dispatches.c.po_line_id == po.c.po_line_id)
        .outerjoin(local_receipts,local_receipts.c.po_line_id == po.c.po_line_id)
        .outerjoin(future,future.c.po_line_id == po.c.po_line_id)
        .outerjoin(shipments, shipments.c.po_line_id == po.c.po_line_id))
    if ready is not None:
        lines = lines.outerjoin(ready, ready.c.line_id == po.c.po_line_id)
    lines = lines.subquery("ia_po_line_progress")
    totals = (select(lines.c.item_id, *[func.coalesce(func.sum(c), 0).label(c.key) for c in lines.c if c.key != "item_id"])
              .group_by(lines.c.item_id).subquery("ia_item_progress_totals"))
    return select(*totals.c).subquery("cycle_by_item")
