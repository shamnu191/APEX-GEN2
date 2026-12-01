"""Read-only, permission-scoped multi-metric Home analytics.

All quantities come from canonical SQL aggregates. Snapshot balances are never
projected backwards into invented time series. Event volumes use their recorded
business dates and are kept separate from physical stock balances.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_aggregates import effective_doe_qty_subquery
from sqlalchemy import DateTime, and_, case, cast, exists, func, select, union_all

from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import (
    InboundReceipt, InboundReceiptBatch, InboundReceiptLine, InventoryReceipt, InventoryStockRemoval, StockActivity,
)
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
from SIERRA_HEALTHCARE.app.modules.procurement.forecasting import _effective_po_lines, _shipments_by_line
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderShortfall
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, ShipmentLine, ShipmentLineBatch, WarehouseReceipt

from .metric_registry import DOMAINS, METRICS, options, validate_selection
from .mnc_analytics import expiry_bounds


TITLES = {
    "inventory_analytics": "Inventory Analytics", "procurement_analytics": "Procurement Analytics",
    "shipment_analytics": "Shipment Analytics", "warehouse_analytics": "Warehouse Analytics",
    "operations_analytics": "Operations Analytics", "invoice_analytics": "Invoice Analytics",
}
SLOTS = ("primary", "secondary", "tertiary", "quaternary", "quinary")


def _slot(index):
    return SLOTS[index] if index < len(SLOTS) else f"series_{index}"


def _item_filters(stmt, spec, *, supplier_column=None):
    if spec.get("item_id"):
        stmt = stmt.where(Item.id == int(spec["item_id"]))
    if spec.get("item_type_id"):
        stmt = stmt.where(Item.item_type_id == int(spec["item_type_id"]))
    if spec.get("supplier_id"):
        supplier_column = Item.supplier_id if supplier_column is None else supplier_column
        stmt = stmt.where(supplier_column == int(spec["supplier_id"]))
    return stmt


def _date_filters(stmt, column, spec, *, date_column=False):
    from .customization import _range_bounds
    start, end = _range_bounds(spec)
    if date_column:
        if start is not None:
            stmt = stmt.where(column >= start)
        if end is not None:
            stmt = stmt.where(column <= end)
    else:
        # Range predicates retain timestamp indexes and honor Riyadh midnight.
        if start is not None:
            stmt = stmt.where(column >= datetime.combine(start, time.min, ZoneInfo("Asia/Riyadh")))
        if end is not None:
            stmt = stmt.where(column < datetime.combine(end + timedelta(days=1), time.min, ZoneInfo("Asia/Riyadh")))
    return stmt


def _period(spec, column, *, date_column=False):
    from .customization import _range_bounds
    start, end = _range_bounds(spec)
    days = (end - start).days
    unit = {"DAY": "day", "WEEK": "week", "MONTH": "month"}.get(
        str((spec.get("config") or {}).get("grouping") or "AUTO").upper(),
        "day" if days <= 31 else ("week" if days <= 120 else "month"),
    )
    if unit == "day" and days > 120:
        unit = "week" if days <= 366 else "month"
    if unit == "week" and days > 730:
        unit = "month"
    source = cast(column, DateTime) if date_column else func.timezone("Asia/Riyadh", column)
    return func.date_trunc(unit, source).label("period"), unit


def _scope(stmt, user, spec, *, invoice=False):
    predicate = operations_line_scope_predicate(user)
    if predicate is not None:
        stmt = stmt.where(predicate)
    if spec.get("sales_rep_user_id"):
        column = InvoiceLine.sales_rep_user_id if invoice else OperationsOrderLine.salesman_user_id
        stmt = stmt.where(column == int(spec["sales_rep_user_id"]))
    return _item_filters(stmt, spec)


def _sum(expression):
    return func.coalesce(func.sum(expression), 0)


def _stock_values(spec):
    balances = operational_location_balance_subquery("advanced_stock_balance")
    qty = balances.c.remaining_qty
    today = business_today()
    near_start, near_end, near_label = expiry_bounds(spec)
    near_start = max(today, near_start or today)
    # Expired and near-expiry are disjoint even with a custom past-date window.
    near = and_(InventoryReceipt.exp_date >= near_start, InventoryReceipt.exp_date <= near_end)
    unallocated = Location.location_kind == "UNALLOCATED"
    columns = {
        "on_hand": qty, "available": balances.c.available_qty,
        "booked": balances.c.booking_allocated_qty, "on_hold": balances.c.on_hold_qty,
        "warehouse_held": balances.c.warehouse_held_qty,
        "near_expiry": case((near, qty), else_=0),
        "expired": case((InventoryReceipt.exp_date < today, qty), else_=0),
        "sfda_pending": case((InventoryReceipt.sfda_status == "PENDING", qty), else_=0),
        "sfda_cleared": case((InventoryReceipt.sfda_status == "CLEARED", qty), else_=0),
        "flagged": case((InventoryReceipt.stock_issue_status == "ACTIVE", qty), else_=0),
        "unallocated": case((unallocated, qty), else_=0),
        "pending_allocation": case((unallocated, qty), else_=0),
        "physically_placed": case((unallocated, 0), else_=qty),
    }
    removed = exists(select(InventoryStockRemoval.id).where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id))
    stmt = (select(*[_sum(value).label(key) for key, value in columns.items()])
            .select_from(balances).join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
            .join(Item, Item.id == InventoryReceipt.item_id).join(Location, Location.id == balances.c.location_id)
            .where(~removed, qty > 0))
    if spec.get("warehouse_id"):
        stmt = stmt.where(Location.warehouse_id == int(spec["warehouse_id"]))
    cfg = spec.get("config") or {}
    if cfg.get("sfda_status"):
        stmt = stmt.where(InventoryReceipt.sfda_status == cfg["sfda_status"])
    if cfg.get("flag_status"):
        stmt = stmt.where(InventoryReceipt.stock_issue_status == cfg["flag_status"])
    row = db.session.execute(_item_filters(stmt, spec)).mappings().one()
    notes = "Current non-expired operational stock only. Expired stock and its actual physical locations are shown in Inventory → Expired Stock. Reservations do not remove physical stock. "
    notes += f"Near expiry uses {near_label}, excluding already expired stock. "
    notes += "Available follows Inventory's SFDA and active stock-flag eligibility rules."
    return dict(row), notes


def _procurement_values(spec):
    po = _effective_po_lines(supplier_id=spec.get("supplier_id"))
    shipments = _shipments_by_line()
    dispatched = (select(shipments.c.po_line_id, _sum(shipments.c.shipped_qty).label("qty"))
                  .group_by(shipments.c.po_line_id).subquery("advanced_dispatched"))
    # Shortfalls include refused orders: those correctly have no effective
    # incoming supply, but their open supplier exception must remain visible.
    shortfall = (select(_sum(PurchaseOrderShortfall.shortfall_qty))
                 .select_from(PurchaseOrderShortfall)
                 .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderShortfall.purchase_order_id)
                 .join(Item, Item.id == PurchaseOrderShortfall.item_id)
                 .where(PurchaseOrderShortfall.status == "OPEN"))
    shortfall = _date_filters(_item_filters(shortfall, spec, supplier_column=PurchaseOrder.supplier_id),
                              PurchaseOrder.created_at, spec).correlate(None).scalar_subquery()
    remaining = func.greatest(po.c.effective_qty - func.coalesce(dispatched.c.qty, 0), 0)
    stmt = (select(_sum(po.c.effective_qty).label("effective_ordered"),
                   _sum(po.c.supplier_confirmed_qty).label("supplier_confirmed"),
                   shortfall.label("supplier_shortfall"),
                   _sum(remaining).label("ordered_not_dispatched"),
                   _sum(func.coalesce(dispatched.c.qty, 0)).label("dispatched_total"),
                   _sum(remaining).label("remaining_po"))
            .select_from(po).join(Item, Item.id == po.c.item_id).join(PurchaseOrder, PurchaseOrder.id == po.c.po_id)
            .outerjoin(dispatched, dispatched.c.po_line_id == po.c.po_line_id))
    stmt = _item_filters(stmt, spec, supplier_column=po.c.supplier_id)
    stmt = _date_filters(stmt, PurchaseOrder.created_at, spec)
    return dict(db.session.execute(stmt).mappings().one()), (
        "Current totals for Purchase Orders created in the selected period. Supplier approvals and approved cancellations "
        "determine effective quantities. Supplier shortfall shows OPEN exceptions. Remaining PO and Ordered Not Dispatched "
        "both mean effective quantity still awaiting dispatch; they must not be added together."
    )


def _direct_pending_qty(spec):
    """Direct good receipts not yet assigned to any Inventory position.

    Located unallocated stock is already in the physical balance. Subtract
    allocated batches once, regardless of their subsequent transfers/holds.
    """
    allocated = (select(InboundReceiptBatch.inbound_receipt_line_id.label("line_id"),
                        _sum(InboundReceiptBatch.quantity).label("qty"))
                 .where(InboundReceiptBatch.inventory_receipt_id.is_not(None))
                 .group_by(InboundReceiptBatch.inbound_receipt_line_id).subquery("advanced_direct_allocated"))
    stmt = (select(_sum(func.greatest(InboundReceiptLine.good_qty - func.coalesce(allocated.c.qty, 0), 0)))
            .select_from(InboundReceiptLine).join(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
            .join(Item, Item.id == InboundReceiptLine.item_id)
            .outerjoin(allocated, allocated.c.line_id == InboundReceiptLine.id)
            .where(InboundReceipt.source_type == "DIRECT"))
    return db.session.execute(_item_filters(stmt, spec)).scalar_one()


def _shipment_values(spec):
    shipped = _shipments_by_line()
    columns = {key: case((shipped.c.stage == key, shipped.c.inbound_qty), else_=0)
               for key in ("dispatched", "in_transit", "in_port", "cleared")}
    columns["received_good_current"] = shipped.c.good_qty
    stmt = (select(*[_sum(value).label(key) for key, value in columns.items()])
            .select_from(shipped).join(Item, Item.id == shipped.c.item_id)
            .join(Shipment, Shipment.id == shipped.c.shipment_id)
            .join(PurchaseOrder, PurchaseOrder.id == Shipment.purchase_order_id))
    stmt = _date_filters(_item_filters(stmt, spec, supplier_column=PurchaseOrder.supplier_id),
                         shipped.c.dispatch_date, spec, date_column=True)
    return dict(db.session.execute(stmt).mappings().one()), (
        "Current stages for active shipments dispatched in the selected period. Each unreceived unit is counted once. "
        "Cleared includes ready for receiving and unreceived terminal-shipment remainders. Received Good excludes damage "
        "and missing quantities; historical lifecycle milestones are not counted again."
    )


def _receipt_events():
    """One event per canonical purchasing receipt or direct inbound line.

    Purchase receipts are never joined to multiple current stock positions.
    Legacy normalized and header-level shipment FKs supply item identity.
    """
    item_id = func.coalesce(ShipmentLine.item_id, InventoryReceipt.item_id, Shipment.item_id)
    purchase = (select(WarehouseReceipt.id.label("source_id"), WarehouseReceipt.created_at.label("event_at"),
                       item_id.label("item_id"), WarehouseReceipt.accepted_qty.label("received_good"),
                       func.greatest(WarehouseReceipt.received_qty - WarehouseReceipt.accepted_qty -
                                     func.coalesce(WarehouseReceipt.missing_qty, 0), 0).label("damaged"))
                .select_from(WarehouseReceipt)
                .outerjoin(ShipmentLineBatch, ShipmentLineBatch.id == WarehouseReceipt.shipment_line_batch_id)
                .outerjoin(ShipmentLine, ShipmentLine.id == func.coalesce(WarehouseReceipt.shipment_line_id, ShipmentLineBatch.shipment_line_id))
                .outerjoin(InventoryReceipt, InventoryReceipt.id == WarehouseReceipt.inventory_receipt_id)
                .join(Shipment, Shipment.id == WarehouseReceipt.shipment_id))
    direct = (select(InboundReceiptLine.id.label("source_id"), InboundReceiptLine.created_at.label("event_at"),
                     InboundReceiptLine.item_id, InboundReceiptLine.good_qty.label("received_good"),
                     InboundReceiptLine.damage_qty.label("damaged"))
              .join(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
              .where(InboundReceipt.source_type == "DIRECT", InboundReceiptLine.warehouse_receipt_id.is_(None)))
    return union_all(purchase, direct).subquery("advanced_receipt_events")


def _warehouse_metric(spec, key, *, trend=False):
    if key in {"received_good", "damaged"}:
        if spec.get("warehouse_id"):
            raise ValueError("Received Good and Damaged history cannot be reliably filtered by warehouse: legacy and damage-only receipts have no receiving-warehouse FK. Clear the warehouse filter or select physical balance/transfer metrics.")
        events = _receipt_events()
        column, value = events.c.event_at, events.c[key]
        base = select().select_from(events).join(Item, Item.id == events.c.item_id)
    else:
        column = StockActivity.created_at
        value = StockActivity.quantity_out if key == "transfer_out" else StockActivity.quantity_in
        base = (select().select_from(StockActivity).join(Item, Item.id == StockActivity.item_id)
                .where(StockActivity.activity_type == ("TRANSFER_OUT" if key == "transfer_out" else "TRANSFER_RETURN")))
        if spec.get("warehouse_id"):
            loc = StockActivity.from_location_id if key == "transfer_out" else StockActivity.to_location_id
            base = base.where(loc.in_(select(Location.id).where(Location.warehouse_id == int(spec["warehouse_id"]))))
    base = _date_filters(_item_filters(base, spec), column, spec)
    if trend:
        period, unit = _period(spec, column)
        stmt = base.add_columns(period, _sum(value).label("value")).group_by(period).order_by(period)
        return list(db.session.execute(stmt)), unit
    return db.session.execute(base.add_columns(_sum(value))).scalar_one()


def _operation_event(user, spec, key, *, trend=False):
    if key == "effective_invoiced":
        return _invoice_metric(user, spec, key, trend=trend)
    if key == "operations_qty":
        column, value = OperationsOrderLine.created_at, OperationsOrderLine.quantity
        stmt = (select().select_from(OperationsOrderLine).join(Item, Item.id == OperationsOrderLine.item_id)
                .where(OperationsOrderLine.is_active.is_(True)))
    else:
        column, value = OperationsBooking.delivered_at, OperationsBooking.actual_fulfillment_qty
        # Actual physical fulfilled Item can differ from the ordered Item.
        identity = func.coalesce(OperationsBooking.replacement_item_id, OperationsBooking.item_id)
        stmt = (select().select_from(OperationsBooking)
                .join(OperationsOrderLine, OperationsOrderLine.id == OperationsBooking.operations_entry_id)
                .join(Item, Item.id == identity)
                .where(OperationsBooking.status.in_(("DELIVERED", "RETURNED")), OperationsBooking.delivered_at.is_not(None)))
    stmt = _date_filters(_scope(stmt, user, spec), column, spec)
    if trend:
        period, unit = _period(spec, column)
        return list(db.session.execute(stmt.add_columns(period, _sum(value).label("value")).group_by(period).order_by(period))), unit
    return db.session.execute(stmt.add_columns(_sum(value))).scalar_one()


def _operations_values(user, spec, selected):
    # Reuse exactly Sales Orders's preaggregated commitments. Apply Riyadh
    # date cohort before aggregation rather than the older naive-date helper.
    from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import active_booked_qty_subquery, active_on_hold_qty_subquery
    inv = effective_invoiced_qty_subquery("advanced_ops_invoice")
    booked = active_booked_qty_subquery("advanced_ops_booked")
    held = active_on_hold_qty_subquery("advanced_ops_hold")
    doe = effective_doe_qty_subquery("advanced_ops_doe")
    columns = {"operations_qty": func.coalesce(OperationsOrderLine.quantity, 0),
               "effective_invoiced": func.coalesce(inv.c.invoiced_qty, 0),
               "booked": func.coalesce(booked.c.booked_qty, 0),
               "on_hold": func.coalesce(held.c.on_hold_qty, 0)}
    from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate
    columns["remaining_requirement"] = case((open_po_predicate(), columns["operations_qty"] - columns["effective_invoiced"] - columns["booked"] - columns["on_hold"] - func.coalesce(doe.c.doe_qty, 0)), else_=0)
    stmt = (select(*[_sum(value).label(key) for key, value in columns.items()]).select_from(OperationsOrderLine)
            .join(Item, Item.id == OperationsOrderLine.item_id)
            .outerjoin(inv, inv.c.operations_order_line_id == OperationsOrderLine.id)
            .outerjoin(booked, booked.c.operations_order_line_id == OperationsOrderLine.id)
            .outerjoin(held, held.c.operations_order_line_id == OperationsOrderLine.id).outerjoin(doe, doe.c.operations_order_line_id == OperationsOrderLine.id)
            .where(OperationsOrderLine.is_active.is_(True)))
    stmt = _date_filters(_scope(stmt, user, spec), OperationsOrderLine.created_at, spec)
    values = dict(db.session.execute(stmt).mappings().one())
    if "fulfilled" in selected:
        values["fulfilled"] = _operation_event(user, spec, "fulfilled")
    return values, ("Current commitments for active Operations lines created in the selected period. Remaining = Operations Quantity "
                    "− effective invoiced − active booked − active Operations hold − effective DOE; negative discrepancies are preserved. "
                    "Fulfilled is a separate physical delivery-event volume, by actual delivered date and actual fulfilled Item.")


def _invoice_metric(user, spec, key, *, trend=False):
    if key == "effective_invoiced":
        # Quantity-only openings have no invoice issue date, paid status or money.
        # Group their canonical effective balance by the real PO-line creation
        # cohort, rather than fabricating a historical invoice event/date.
        from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
        inv = effective_invoiced_qty_subquery("advanced_canonical_effective_qty")
        column = OperationsOrderLine.created_at
        stmt = (select().select_from(OperationsOrderLine)
                .join(Item, Item.id == OperationsOrderLine.item_id)
                .outerjoin(inv, inv.c.operations_order_line_id == OperationsOrderLine.id)
                .where(OperationsOrderLine.is_active.is_(True)))
        stmt = _date_filters(_scope(stmt, user, spec), column, spec)
        aggregate = _sum(func.coalesce(inv.c.invoiced_qty, 0))
        if trend:
            period, unit = _period(spec, column)
            return list(db.session.execute(stmt.add_columns(period, aggregate.label("value"))
                                           .group_by(period).order_by(period))), unit
        return db.session.execute(stmt.add_columns(aggregate)).scalar_one()
    active = Invoice.status == "ACTIVE"
    predicates = {
        "issued_count": active, "cancelled_count": Invoice.status == "CANCELLED",
        "paid_count": and_(active, Invoice.paid.is_(True)),
        "unpaid_count": and_(active, Invoice.paid.is_(False)),
        "effective_invoiced": active, "invoice_value": active, "paid_value": and_(active, Invoice.paid.is_(True)),
        "unpaid_value": and_(active, Invoice.paid.is_(False)),
    }
    if key.endswith("count"):
        aggregate = func.count(func.distinct(Invoice.id))
    else:
        aggregate = _sum(InvoiceLine.effective_qty if key == "effective_invoiced" else InvoiceLine.effective_value)
    column, date_column = Invoice.created_at, False
    if trend and key == "cancelled_count":
        column = Invoice.cancelled_at
    elif trend and key in {"paid_count", "paid_value"}:
        column, date_column = Invoice.payment_date, True
    stmt = (select().select_from(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id)
            .join(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
            .join(Item, Item.id == InvoiceLine.item_id).where(predicates[key]))
    if key in {'invoice_value', 'paid_value', 'unpaid_value'}:
        # Existing financial charts are denominated in SAR; currencies cannot
        # be combined without an explicit, dated exchange-rate source.
        stmt = stmt.where(Invoice.currency == 'SAR')
    stmt = _date_filters(_scope(stmt, user, spec, invoice=True), column, spec, date_column=date_column)
    if trend:
        period, unit = _period(spec, column, date_column=date_column)
        return list(db.session.execute(stmt.where(column.is_not(None)).add_columns(period, aggregate.label("value"))
                                       .group_by(period).order_by(period))), unit
    return db.session.execute(stmt.add_columns(aggregate)).scalar_one()


def _trend(user, spec, key, selected):
    values = {}
    unit = "day"
    for metric in selected:
        if key == "warehouse_analytics":
            rows, unit = _warehouse_metric(spec, metric, trend=True)
        elif key == "operations_analytics":
            rows, unit = _operation_event(user, spec, metric, trend=True)
        else:
            rows, unit = _invoice_metric(user, spec, metric, trend=True)
        for row in rows:
            if row.period is not None:
                values.setdefault(row.period, {})[metric] = float(row.value or 0)
    points = []
    for period, row in sorted(values.items()):
        label = period.strftime("%b %Y" if unit == "month" else "%d %b %Y")
        points.append({"label": label, "period": period.isoformat(),
                       **{_slot(i): row.get(metric, 0) for i, metric in enumerate(selected)}})
    note = ("Grouped in Asia/Riyadh. Effective Invoiced Quantity is the current canonical quantity (unmatched historical opening plus active real invoices), "
            "grouped by actual PO-line creation cohort; it is NOT historical invoicing activity. Other series are recorded events: orders use creation date; "
            "cancellations use cancellation date; payments use payment date; fulfilments use actual delivery date. Opening quantities have no invented invoice dates.")
    if key == "warehouse_analytics":
        note = ("Recorded receipt and transfer event volumes in Asia/Riyadh; current balances are not reconstructed. "
                "Received Good and Damaged include purchasing receipts plus direct inbound receipts. Transfer volumes use "
                "central Movement History and do not count warehouse holding creation/cancellation as stock movements.")
    return points, note


def build_advanced_payload(user, spec, perms):
    """Return the shared chart/Excel payload, or None for a legacy widget key."""
    key = spec.get("widget_key") or spec.get("key")
    if key not in DOMAINS:
        return None
    from .customization import WIDGET_REGISTRY, widget_authorized
    definition = WIDGET_REGISTRY.get(key)
    if definition is None or not widget_authorized(user, definition, perms):
        raise ValueError("These analytics are not available under your current permissions.")
    cfg = spec.get("config") or {}
    chart = str(spec.get("chart_type") or "BAR").upper()
    selected = validate_selection(user, key, cfg.get("selected_metrics"), chart, perms)
    current_snapshot = key == "inventory_analytics" or (key == "warehouse_analytics" and selected and METRICS[selected[0]].family == "current")
    event_volume = chart in {"LINE", "MULTI_LINE"} or (key == "warehouse_analytics" and not current_snapshot)
    payload = {"kind": "chart", "title_override": TITLES[key], "chart_type": chart,
               "selected_metrics": selected, "metric_options": options(user, key, perms),
               "unit": METRICS[selected[0]].unit if selected else "Quantity", "detail_available": False,
               "snapshot": bool(current_snapshot),
               "measure_basis": "current_snapshot" if current_snapshot else ("event_volume" if event_volume else "current_cohort")}
    if not selected:
        return {**payload, "points": [], "series_labels": [], "series_keys": [], "series_colors": [],
                "subtitle": "Select parameters in Configure to display analytics.", "footnote": "No parameters selected."}
    if chart in {"LINE", "MULTI_LINE"}:
        points, note = _trend(user, spec, key, selected)
        return {**payload, "points": points, "series_labels": [METRICS[k].label for k in selected],
                "series_keys": selected, "series_colors": [METRICS[k].color for k in selected],
                "footnote": note, "subtitle": "Current effective quantities by PO-line cohort; other series use real events" if "effective_invoiced" in selected else "Recorded events in the selected period"}
    if key in {"inventory_analytics", "warehouse_analytics"} and METRICS[selected[0]].family == "current":
        values, note = _stock_values(spec)
        if key == "warehouse_analytics":
            if "pending_allocation" in selected and not spec.get("warehouse_id"):
                values["pending_allocation"] += _direct_pending_qty(spec)
            note = ("Current physical position balances, independent of the movement date range. Pending Physical Allocation "
                    "includes Unallocated stock plus unplaced direct receipts when all warehouses are selected. Holds do not "
                    "reduce either quantity. Direct receipts with no warehouse identity are excluded from a specific warehouse "
                    "filter. Legacy purchase receipts without positions are not resurrected as pending allocation.")
    elif key == "warehouse_analytics":
        values = {metric: _warehouse_metric(spec, metric) for metric in selected}
        note = ("Recorded event volumes for the selected period, including purchasing and direct inbound receipts. "
                "Transfer volumes use central Movement History. Warehouse holding reservations are not physical movements.")
    elif key == "procurement_analytics":
        values, note = _procurement_values(spec)
    elif key == "shipment_analytics":
        values, note = _shipment_values(spec)
    elif key == "operations_analytics":
        values, note = _operations_values(user, spec, selected)
    else:
        values = {metric: _invoice_metric(user, spec, metric) for metric in selected}
        note = ("Current invoice states for invoices created in the selected period. Issued means ACTIVE, excluding cancellations. "
                "Counts use distinct invoices with authorized matching lines; quantity and SAR values sum only those lines. "
                "Paid/unpaid totals exclude cancelled invoices. Effective Invoiced Quantity uses the shared Sales Orders calculation, "
                "including unmatched openings, for active PO lines created in the selected period. This quantity-only cohort "
                "does not create invoice dates, counts, payment statuses or financial values.")
    points = [{"label": METRICS[k].label, "primary": float(values.get(k, 0) or 0),
               "metric_key": k, "color": METRICS[k].color} for k in selected]
    if chart in {"DONUT", "PIE", "STACKED_BAR", "PERCENT_STACKED_BAR"} and any(p["primary"] < 0 for p in points):
        raise ValueError("Negative requirement discrepancies cannot form a composition. Use a Bar chart to show the actual values.")
    if chart in {"STACKED_BAR", "PERCENT_STACKED_BAR"}:
        return {**payload, "points": [{"label": "Selected categories",
                 **{_slot(i): float(values.get(k, 0) or 0) for i, k in enumerate(selected)}}],
                "series_labels": [METRICS[k].label for k in selected], "series_keys": selected,
                "series_colors": [METRICS[k].color for k in selected], "footnote": note,
                "subtitle": "Selected non-overlapping categories"}
    if chart in {"DONUT", "PIE"}:
        note += " Percentages use only the selected non-overlapping categories, not an implied overall stock total."
    return {**payload, "points": points, "series_labels": [payload["unit"]], "series_keys": ["value"],
            "series_colors": [METRICS[selected[0]].color], "footnote": note,
            "subtitle": "Current balances" if key == "inventory_analytics" else "Selected analytics parameters"}
