from __future__ import annotations
from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate

"""Business-first APEX Home analytics.

This module is deliberately read-only.  It aggregates canonical PostgreSQL
business records and never owns/synchronizes ERP facts.  Expiry, requirement,
stock and commitment calculations are shared by Home, drill-down and Excel.
"""

import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal

from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_aggregates import effective_doe_qty_subquery
from sqlalchemy import and_, case, desc, exists, func, literal, or_, select
from sqlalchemy.orm import aliased

from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryStockRemoval, StockActivity
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine, OperationsBooking
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import active_booked_qty_subquery, active_on_hold_qty_subquery
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine, INVOICE_STATUS_ACTIVE, INVOICE_STATUS_CANCELLED
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, ShipmentLine, WarehouseReceipt, SHIPMENT_RECEIVED_WAREHOUSE
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder


EXPIRY_RANGE_KEYS = (
    "NEXT_30_DAYS", "NEXT_60_DAYS", "NEXT_90_DAYS", "NEXT_3_MONTHS",
    "NEXT_6_MONTHS", "NEXT_12_MONTHS", "EXPIRED", "CUSTOM",
)
STOCK_BASIS_KEYS = ("AVAILABLE", "ON_HAND")

MNC_ANALYTIC_KEYS = frozenset({
    "po_quantity_status", "top_due_pos", "due_by_supplier", "due_by_item",
    "invoice_business_summary", "item_requirement_vs_available",
    "high_requirement_low_stock", "high_stock_low_requirement",
    "top_delivered_items", "slow_moving_items", "no_movement_items",
    "shipment_eta_risk",
    "expiry_watch_summary", "expiry_exposure_items", "expiry_earliest_batches",
    "expiry_by_month", "expiry_vs_requirement", "expiry_utilization_risk",
    "expiry_no_requirement", "expiry_by_warehouse", "expiry_by_supplier",
    "expiry_by_item_type", "expired_stock",
})


def _add_months(value: date, months: int) -> date:
    month_index = value.month - 1 + int(months)
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def expiry_bounds(spec: dict) -> tuple[date | None, date | None, str]:
    cfg = spec.get("config") or {}
    key = str(cfg.get("expiry_range_key") or "NEXT_3_MONTHS").upper()
    today = business_today()
    labels = {
        "NEXT_30_DAYS": "Next 30 Days", "NEXT_60_DAYS": "Next 60 Days",
        "NEXT_90_DAYS": "Next 90 Days", "NEXT_3_MONTHS": "Next 3 Months",
        "NEXT_6_MONTHS": "Next 6 Months", "NEXT_12_MONTHS": "Next 12 Months",
        "EXPIRED": "Expired", "CUSTOM": "Custom Expiry Range",
    }
    if key == "EXPIRED":
        return None, today - timedelta(days=1), labels[key]
    if key == "CUSTOM":
        try:
            start = date.fromisoformat(str(cfg.get("expiry_from") or ""))
            end = date.fromisoformat(str(cfg.get("expiry_to") or ""))
            if start <= end:
                return start, end, f"{start.isoformat()} to {end.isoformat()}"
        except Exception:
            pass
        return today, _add_months(today, 3), labels["NEXT_3_MONTHS"]
    days = {"NEXT_30_DAYS": 30, "NEXT_60_DAYS": 60, "NEXT_90_DAYS": 90}.get(key)
    if days:
        return today, today + timedelta(days=days), labels[key]
    months = {"NEXT_3_MONTHS": 3, "NEXT_6_MONTHS": 6, "NEXT_12_MONTHS": 12}.get(key, 3)
    return today, _add_months(today, months), labels.get(key, "Next 3 Months")


SCHEDULE_RANGE_KEYS = ('ALL', 'NEXT_30_DAYS', 'NEXT_3_MONTHS', 'NEXT_6_MONTHS', 'NEXT_1_YEAR', 'NEXT_2_YEARS', 'CUSTOM')


def schedule_bounds(spec):
    cfg = spec.get('config') or {}
    key = str(cfg.get('schedule_range_key') or 'ALL').upper()
    today = business_today()
    if key == 'ALL':
        return None, None, 'All Schedule Dates (including unscheduled)'
    if key == 'CUSTOM':
        try:
            start = date.fromisoformat(str(cfg.get('schedule_from') or ''))
            end = date.fromisoformat(str(cfg.get('schedule_to') or ''))
            if start > end: raise ValueError
        except ValueError:
            raise ValueError('Choose valid From and To Schedule Dates.') from None
    elif key == 'NEXT_30_DAYS':
        start, end = today, today + timedelta(days=30)
    elif key in SCHEDULE_RANGE_KEYS:
        start, end = today, _add_months(today, {'NEXT_3_MONTHS':3,'NEXT_6_MONTHS':6,'NEXT_1_YEAR':12,'NEXT_2_YEARS':24}[key])
    else:
        raise ValueError('Invalid Requirement Schedule Date range.')
    return start, end, f'{start.isoformat()} to {end.isoformat()} (inclusive; Asia/Riyadh)'


def _schedule_requirement_filter(stmt, spec):
    start, end, _ = schedule_bounds(spec)
    if start is not None:
        stmt = stmt.where(OperationsOrderLine.schedule_date >= start)
    if end is not None:
        stmt = stmt.where(OperationsOrderLine.schedule_date <= end)
    return stmt


def _apply_item_filters(stmt, spec: dict, *, item_col=Item.id):
    ids = (spec.get("config") or {}).get("item_ids")
    if ids:
        stmt = stmt.where(item_col.in_([int(value) for value in ids]))
    elif spec.get("item_id"):
        stmt = stmt.where(item_col == int(spec["item_id"]))
    if spec.get("supplier_id"):
        stmt = stmt.where(Item.supplier_id == int(spec["supplier_id"]))
    if spec.get("item_type_id"):
        stmt = stmt.where(Item.item_type_id == int(spec["item_type_id"]))
    return stmt


def _sales_filter(stmt, spec: dict):
    if spec.get("sales_rep_user_id"):
        stmt = stmt.where(OperationsOrderLine.salesman_user_id == int(spec["sales_rep_user_id"]))
    return stmt


def operations_requirement_subquery(user, spec: dict, name: str = "mnc_requirement"):
    """Canonical open requirement by Item.

    Requirement = Operations Quantity - effective Invoice - active Booking - active Hold - effective DOE.
    The exact same normalized sources used by Sales Orders are reused here.
    """
    invoiced = effective_invoiced_qty_subquery(f"{name}_invoice")
    booked = active_booked_qty_subquery(f"{name}_booking")
    held = active_on_hold_qty_subquery(f"{name}_hold")
    doe = effective_doe_qty_subquery(f"{name}_doe")

    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import remaining_qty_expression
    from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate
    remaining = case((open_po_predicate(), remaining_qty_expression(invoiced=invoiced.c.invoiced_qty, historical_invoiced=invoiced.c.historical_invoiced_qty, booked=booked.c.booked_qty, held=held.c.on_hold_qty, doe=doe.c.doe_qty)), else_=0)
    stmt = (
        select(
            OperationsOrderLine.item_id.label("item_id"),
            func.sum(func.coalesce(OperationsOrderLine.quantity, 0)).label("ordered_qty"),
            func.sum(func.coalesce(invoiced.c.invoiced_qty, 0)).label("invoiced_qty"),
            func.sum(func.coalesce(booked.c.booked_qty, 0)).label("booked_qty"),
            func.sum(func.coalesce(held.c.on_hold_qty, 0)).label("on_hold_qty"),
            func.sum(func.coalesce(doe.c.doe_qty, 0)).label("doe_qty"),
            func.sum(case((open_po_predicate(), remaining), else_=0)).label("remaining_qty"),
        )
        .select_from(OperationsOrderLine)
        .join(Item, Item.id == OperationsOrderLine.item_id)
        .outerjoin(invoiced, invoiced.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(booked, booked.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(held, held.c.operations_order_line_id == OperationsOrderLine.id).outerjoin(doe, doe.c.operations_order_line_id == OperationsOrderLine.id)
        .where(OperationsOrderLine.is_active.is_(True), OperationsOrderLine.item_id.is_not(None))
    )
    predicate = operations_line_scope_predicate(user)
    if predicate is not None:
        stmt = stmt.where(predicate)
    stmt = _sales_filter(stmt, spec)
    stmt = _apply_item_filters(stmt, spec, item_col=OperationsOrderLine.item_id)
    if spec.get("widget_key") == "item_requirement_vs_available" or (spec.get("config") or {}).get("schedule_range_key"):
        stmt = _schedule_requirement_filter(stmt, spec)
    elif spec.get("date_range_key"):
        start, end = _date_bounds(spec)
        if start is not None:
            stmt = stmt.where(OperationsOrderLine.created_at >= start)
        if end is not None:
            stmt = stmt.where(OperationsOrderLine.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time()))
    return stmt.group_by(OperationsOrderLine.item_id).subquery(name)


def operations_commitment_totals(user, spec: dict) -> dict[str, float]:
    req = operations_requirement_subquery(user, spec, "mnc_commitment_totals")
    row = db.session.execute(select(
        func.coalesce(func.sum(req.c.ordered_qty), 0),
        func.coalesce(func.sum(req.c.invoiced_qty), 0),
        func.coalesce(func.sum(req.c.booked_qty), 0),
        func.coalesce(func.sum(req.c.on_hold_qty), 0),
        func.coalesce(func.sum(req.c.remaining_qty), 0),
        func.coalesce(func.sum(req.c.doe_qty), 0),
    )).one()
    return dict(zip(("ordered", "invoiced", "booked", "on_hold", "remaining", "doe"), (float(v or 0) for v in row)))


def current_stock_by_item_subquery(spec: dict, name: str = "mnc_stock_by_item"):
    balances = operational_location_balance_subquery(f"{name}_balances")
    removed = exists(select(InventoryStockRemoval.id).where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id))
    stmt = (
        select(
            InventoryReceipt.item_id.label("item_id"),
            func.sum(func.coalesce(balances.c.remaining_qty, 0)).label("on_hand_qty"),
            func.sum(func.coalesce(balances.c.allocated_qty, 0)).label("allocated_qty"),
            func.sum(func.coalesce(balances.c.on_hold_qty, 0)).label("stock_on_hold_qty"),
            func.sum(func.coalesce(balances.c.available_qty, 0)).label("available_qty"),
        )
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(Location, Location.id == balances.c.location_id)
        .where(~removed, balances.c.remaining_qty > 0)
    )
    if spec.get("warehouse_id"):
        stmt = stmt.where(Location.warehouse_id == int(spec["warehouse_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=InventoryReceipt.item_id)
    return stmt.group_by(InventoryReceipt.item_id).subquery(name)


def _item_requirement_statement(user, spec, mode='ALL', *, limit=True):
    from SIERRA_HEALTHCARE.app.modules.minimum_stock.models import MinimumStockLevel
    req = operations_requirement_subquery(user, spec, 'mnc_item_requirement')
    stock = current_stock_by_item_subquery(spec, 'mnc_item_available')
    requirement = func.coalesce(req.c.remaining_qty, 0)
    available = func.coalesce(stock.c.available_qty, 0)
    shortfall = func.greatest(requirement - available, 0)
    surplus = func.greatest(available - requirement, 0)
    target = spec.get('widget_key') == 'item_requirement_vs_available'
    stmt = select(Item.id, Item.item_code, Item.nupco_code, Item.item_name,
        requirement.label('requirement'), available.label('available'),
        MinimumStockLevel.quantity.label('minimum'), shortfall.label('shortfall'), surplus.label('surplus'))\
        .select_from(Item).outerjoin(req, req.c.item_id == Item.id).outerjoin(stock, stock.c.item_id == Item.id)\
        .outerjoin(MinimumStockLevel, MinimumStockLevel.item_id == Item.id).where(Item.is_active.is_(True))
    # Keep the other existing charts' population. The planning comparison includes
    # selected zero-stock items and configured targets even without transactions.
    if not target:
        stmt = stmt.where(or_(requirement != 0, available != 0))
    stmt = _apply_item_filters(stmt, spec)
    if mode == 'SHORTFALL': stmt = stmt.where(shortfall > 0).order_by(shortfall.desc(), Item.id)
    elif mode == 'SURPLUS': stmt = stmt.where(surplus > 0).order_by(surplus.desc(), Item.id)
    else: stmt = stmt.order_by(requirement.desc(), Item.id)
    return stmt.limit(int(spec.get('top_n') or 10)) if limit else stmt


def _item_requirement_stock_rows(user, spec, *, mode):
    return list(db.session.execute(_item_requirement_statement(user, spec, mode)))


def _period_points(rows, labels: tuple[str, ...]):
    values = [max(float(getattr(r, key) or 0) for key in labels) for r in rows]
    max_value = max(values, default=0.0)
    points = []
    for row in rows:
        p = {"label": str(getattr(row, "label"))}
        for idx, key in enumerate(labels):
            value = float(getattr(row, key) or 0)
            field = ("primary", "secondary", "tertiary", "quaternary", "quinary")[idx]
            p[field] = value
            p[f"{field}_height"] = 0 if max_value <= 0 else max(2, round(value / max_value * 100, 2))
        points.append(p)
    return points


def po_quantity_status_payload(user, spec: dict):
    totals = operations_commitment_totals(user, spec)
    ordered = totals["ordered"]
    chart_type = str(spec.get("chart_type") or "STACKED_BAR").upper()
    if chart_type in {"DONUT", "PIE"}:
        points = [
            {"label": "Invoiced", "primary": totals["invoiced"]},
            {"label": "Booked", "primary": totals["booked"]},
            {"label": "On Hold", "primary": totals["on_hold"]},
            {"label": "Due", "primary": totals["remaining"]},
            {"label": "DOE", "primary": totals["doe"]},
        ]
        maxv = max((p["primary"] for p in points), default=0)
        for p in points: p["height"] = 0 if maxv <= 0 else max(2, round(p["primary"] / maxv * 100, 2))
        series_labels = ["Quantity"]
    else:
        maxv = max(totals["invoiced"], totals["booked"], totals["on_hold"], totals["remaining"], totals["doe"], 0)
        def height(v): return 0 if maxv <= 0 else max(2, round(v / maxv * 100, 2))
        points = [{
            "label": f"Ordered {ordered:,.0f}",
            "primary": totals["invoiced"], "secondary": totals["booked"],
            "tertiary": totals["on_hold"], "quaternary": totals["remaining"], "quinary": totals["doe"],
            "height": height(totals["invoiced"]), "secondary_height": height(totals["booked"]),
            "tertiary_height": height(totals["on_hold"]), "quaternary_height": height(totals["remaining"]), "quinary_height": height(totals["doe"]),
        }]
        series_labels = ["Invoiced", "Booked", "On Hold", "Due", "DOE"]
    pct = lambda n: 0 if ordered == 0 else round(n / ordered * 100, 2)
    return {
        "kind": "chart", "title_override": "PO / Order Quantity Status", "series_labels": series_labels,
        "points": points, "unit": "pcs", "subtitle": "Canonical Operations commitment position",
        "kpis": [
            {"label": "Ordered", "value": ordered}, {"label": "Invoiced", "value": totals["invoiced"]},
            {"label": "Booked", "value": totals["booked"]}, {"label": "On Hold", "value": totals["on_hold"]},
            {"label": "Due", "value": totals["remaining"]}, {"label": "DOE", "value": totals["doe"]},
        ],
        "footnote": f"Invoiced {pct(totals['invoiced'])}% · DOE {pct(totals['doe'])}% · Committed {pct(totals['invoiced'] + totals['booked'] + totals['on_hold'] + totals['doe'])}% · Due {pct(totals['remaining'])}%",
        "detail_available": True,
    }


def top_due_pos_payload(user, spec: dict):
    invoiced = effective_invoiced_qty_subquery("mnc_top_due_inv")
    booked = active_booked_qty_subquery("mnc_top_due_book")
    held = active_on_hold_qty_subquery("mnc_top_due_hold")
    doe = effective_doe_qty_subquery("mnc_top_due_doe")

    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import remaining_qty_expression
    from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate
    remaining = case((open_po_predicate(), remaining_qty_expression(invoiced=invoiced.c.invoiced_qty, historical_invoiced=invoiced.c.historical_invoiced_qty, booked=booked.c.booked_qty, held=held.c.on_hold_qty, doe=doe.c.doe_qty)), else_=0)
    stmt = (
        select(OperationsOrder.id, OperationsOrder.external_po_number.label("label"), func.sum(remaining).label("value"))
        .select_from(OperationsOrderLine).join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .join(Item, Item.id == OperationsOrderLine.item_id)
        .outerjoin(invoiced, invoiced.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(booked, booked.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(held, held.c.operations_order_line_id == OperationsOrderLine.id).outerjoin(doe, doe.c.operations_order_line_id == OperationsOrderLine.id)
        .where(OperationsOrderLine.is_active.is_(True))
    )
    predicate = operations_line_scope_predicate(user)
    if predicate is not None: stmt = stmt.where(predicate)
    stmt = _sales_filter(_apply_item_filters(stmt, spec, item_col=OperationsOrderLine.item_id), spec)
    rows = list(db.session.execute(stmt.group_by(OperationsOrder.id, OperationsOrder.external_po_number).where(open_po_predicate()).order_by(func.sum(remaining).desc()).limit(int(spec.get("top_n") or 10))))
    maxv = max((float(r.value or 0) for r in rows), default=0)
    points = [{"label": r.label, "primary": float(r.value or 0), "height": 0 if maxv <= 0 else max(2, round(float(r.value or 0)/maxv*100,2))} for r in rows]
    return {"kind":"chart","title_override":"Top POs by Due Quantity","series_labels":["Due Quantity"],"points":points,"unit":"pcs","detail_available":True}


def due_dimension_payload(user, spec: dict, dimension: str):
    req = operations_requirement_subquery(user, spec, f"mnc_due_{dimension}")
    if dimension == "supplier":
        stmt = select(Supplier.name.label("label"), func.sum(req.c.remaining_qty).label("value")).select_from(req).join(Item, Item.id==req.c.item_id).join(Supplier, Supplier.id==Item.supplier_id).group_by(Supplier.id,Supplier.name)
        title = "Due Quantity by Supplier"
    else:
        stmt = select((Item.item_code + literal(" · ") + Item.item_name).label("label"), req.c.remaining_qty.label("value")).select_from(req).join(Item, Item.id==req.c.item_id)
        title = "Due Quantity by Item"
    rows = list(db.session.execute(stmt.order_by(desc("value")).limit(int(spec.get("top_n") or 10))))
    maxv=max((float(r.value or 0) for r in rows),default=0)
    points=[{"label":r.label,"primary":float(r.value or 0),"height":0 if maxv<=0 else max(2,round(float(r.value or 0)/maxv*100,2))} for r in rows]
    return {"kind":"chart","title_override":title,"series_labels":["Due Quantity"],"points":points,"unit":"pcs","detail_available":True}


def invoice_business_summary_payload(user, spec: dict):
    from SIERRA_HEALTHCARE.app.modules.invoices.access import invoice_line_scope_predicate
    from SIERRA_HEALTHCARE.app.modules.invoices.models import InvoiceWorkflow
    direct=select(InvoiceWorkflow.id).where(InvoiceWorkflow.invoice_id==Invoice.id,
        InvoiceWorkflow.resolved_operation_type=='direct_customers').exists()
    # Real PO scope and explicit Direct Customers ownership share one predicate.
    base = (
        select(
            func.count(func.distinct(Invoice.id)).filter(Invoice.status == INVOICE_STATUS_ACTIVE).label("active"),
            func.count(func.distinct(Invoice.id)).filter(Invoice.status == INVOICE_STATUS_CANCELLED).label("cancelled"),
            func.count(func.distinct(Invoice.id)).filter(and_(Invoice.status == INVOICE_STATUS_ACTIVE, Invoice.paid.is_(True))).label("paid"),
            func.count(func.distinct(Invoice.id)).filter(and_(Invoice.status == INVOICE_STATUS_ACTIVE, Invoice.paid.is_(False))).label("unpaid"),
            func.count(func.distinct(Invoice.id)).filter(and_(Invoice.status == INVOICE_STATUS_ACTIVE, Invoice.receipt.is_(False))).label("receipt_pending"),
            func.count(func.distinct(Invoice.id)).filter(and_(Invoice.status == INVOICE_STATUS_ACTIVE, ~direct, or_(Invoice.asn_number.is_(None), func.btrim(Invoice.asn_number) == ""))).label("missing_asn"),
            func.count(func.distinct(Invoice.id)).filter(and_(Invoice.status == INVOICE_STATUS_ACTIVE, ~direct, or_(Invoice.gr_number.is_(None), func.btrim(Invoice.gr_number) == ""))).label("missing_gr"),
            func.count(func.distinct(Invoice.id)).filter(and_(Invoice.status == INVOICE_STATUS_ACTIVE, ~direct, or_(Invoice.sus_number.is_(None), func.btrim(Invoice.sus_number) == ""))).label("missing_sus"),
        )
        .select_from(InvoiceLine)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
        .join(Item, Item.id == InvoiceLine.item_id)
    )
    base = base.where(invoice_line_scope_predicate(user))
    if spec.get("sales_rep_user_id"):
        base = base.where(InvoiceLine.sales_rep_user_id == int(spec["sales_rep_user_id"]))
    base = _apply_item_filters(base, spec, item_col=InvoiceLine.item_id)
    start, end = _date_bounds(spec)
    if spec.get("date_range_key") and start is not None:
        base = base.where(Invoice.created_at >= start)
    if spec.get("date_range_key") and end is not None:
        base = base.where(Invoice.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time()))
    row = db.session.execute(base).one()
    points=[{"label":"Active","primary":float(row.active or 0)},{"label":"Cancelled","primary":float(row.cancelled or 0)},{"label":"Paid","primary":float(row.paid or 0)},{"label":"Unpaid","primary":float(row.unpaid or 0)}]
    maxv=max((p["primary"] for p in points),default=0)
    for p in points:p["height"]=0 if maxv<=0 else max(2,round(p["primary"]/maxv*100,2))
    return {"kind":"chart","title_override":"Invoice Business Summary","series_labels":["Invoices"],"points":points,
            "kpis":[{"label":"Receipt Pending","value":row.receipt_pending or 0},{"label":"Missing ASN","value":row.missing_asn or 0},{"label":"Missing GR","value":row.missing_gr or 0},{"label":"Missing SUS","value":row.missing_sus or 0}],"detail_available":True}


def item_requirement_payload(user, spec: dict, mode: str):
    rows = _item_requirement_stock_rows(user, spec, mode=mode)
    title = {"SHORTFALL":"High Requirement / Low Available","SURPLUS":"High Stock / Low Requirement","ALL":"Item Requirement vs Available"}[mode]
    points=[]
    maxv=max((max(float(r.requirement or 0),float(r.available or 0)) for r in rows),default=0)
    total_req=total_avail=total_short=total_surplus=0.0
    for r in rows:
        req=float(r.requirement or 0); avail=float(r.available or 0); short=float(r.shortfall or 0); surplus=float(r.surplus or 0)
        coverage=None if req == 0 else round(avail / req * 100, 2)
        total_req+=req; total_avail+=avail; total_short+=short; total_surplus+=surplus
        label=f"{r.item_code} · {r.item_name}"
        points.append({"label":label,"primary":req,"secondary":avail,"height":0 if maxv<=0 else max(2,round(req/maxv*100,2)),"secondary_height":0 if maxv<=0 else max(2,round(avail/maxv*100,2)),"shortfall":short,"surplus":surplus,"coverage":coverage})
    labels = ['Open Requirement', 'Available Stock']
    subtitle = None
    if spec.get('widget_key') == 'item_requirement_vs_available':
        labels.append('Minimum Stock Level')
        for point, row in zip(points, rows):
            point['tertiary'] = int(row.minimum) if row.minimum is not None else None
        subtitle = 'Requirement Schedule Date: ' + schedule_bounds(spec)[2]
    return {"kind":"chart","title_override":title,"series_labels":labels,"points":points,"unit":"pcs","detail_available":True,
            "subtitle":subtitle, "footnote": 'Minimum Stock Level is a standing target; shortage = max(Requirement − Available, 0). Missing schedule dates are excluded from bounded ranges.' if subtitle else None,
            "kpis":[{"label":"Requirement","value":total_req},{"label":"Available","value":total_avail},{"label":"Shortfall","value":total_short},{"label":"Surplus","value":total_surplus}]}


def top_delivered_payload(user, spec: dict):
    item_identity = func.coalesce(OperationsBooking.replacement_item_id, OperationsBooking.item_id)
    stmt = select(Item.item_code, Item.item_name, func.sum(OperationsBooking.actual_fulfillment_qty).label("value")).select_from(OperationsBooking).join(OperationsOrderLine,OperationsOrderLine.id==OperationsBooking.operations_entry_id).join(Item,Item.id==item_identity).where(OperationsBooking.status.in_(("DELIVERED", "RETURNED")))
    predicate=operations_line_scope_predicate(user)
    if predicate is not None: stmt=stmt.where(predicate)
    if spec.get("sales_rep_user_id"): stmt=stmt.where(OperationsOrderLine.salesman_user_id==int(spec["sales_rep_user_id"]))
    if spec.get("item_id"): stmt=stmt.where(item_identity==int(spec["item_id"]))
    if spec.get("supplier_id"): stmt=stmt.where(Item.supplier_id==int(spec["supplier_id"]))
    if spec.get("item_type_id"): stmt=stmt.where(Item.item_type_id==int(spec["item_type_id"]))
    start,end=_date_bounds(spec)
    if start: stmt=stmt.where(OperationsBooking.updated_at>=start)
    if end: stmt=stmt.where(OperationsBooking.updated_at < datetime.combine(end+timedelta(days=1), datetime.min.time()))
    rows=list(db.session.execute(stmt.group_by(Item.id,Item.item_code,Item.item_name).order_by(func.sum(OperationsBooking.actual_fulfillment_qty).desc()).limit(int(spec.get("top_n") or 10))))
    return _ranking_payload("Top Delivered Items",rows)


def _date_bounds(spec: dict):
    key=str(spec.get("date_range_key") or "LAST_30_DAYS").upper(); today=business_today(); cfg=spec.get("config") or {}
    if key=="TODAY": start=today
    elif key=="LAST_7_DAYS": start=today-timedelta(days=6)
    elif key=="LAST_30_DAYS": start=today-timedelta(days=29)
    elif key=="THIS_MONTH": start=today.replace(day=1)
    elif key=="PREVIOUS_MONTH":
        this=today.replace(day=1); end=this-timedelta(days=1); return end.replace(day=1), end
    elif key=="LAST_3_MONTHS": start=today-timedelta(days=92)
    elif key=="LAST_6_MONTHS": start=today-timedelta(days=184)
    elif key=="LAST_12_MONTHS": start=today-timedelta(days=366)
    elif key=="YEAR_TO_DATE": start=today.replace(month=1,day=1)
    elif key=="CUSTOM":
        try:return date.fromisoformat(str(cfg.get("from_date"))),date.fromisoformat(str(cfg.get("to_date")))
        except Exception:return today-timedelta(days=29),today
    else:start=today-timedelta(days=29)
    return start,today


def _ranking_payload(title, rows):
    maxv=max((float(r.value or 0) for r in rows),default=0)
    points=[{"label":f"{r.item_code} · {r.item_name}","primary":float(r.value or 0),"height":0 if maxv<=0 else max(2,round(float(r.value or 0)/maxv*100,2))} for r in rows]
    return {"kind":"chart","title_override":title,"series_labels":["Quantity"],"points":points,"unit":"pcs","detail_available":True}


def movement_speed_payload(spec: dict, mode: str):
    start,end=_date_bounds(spec)
    # Start from active Items so NO MOVEMENT is a true anti-join. Warehouse scope
    # is applied to the movement stream using canonical Location BIGINT FKs.
    movement_stmt = select(
        StockActivity.item_id.label("item_id"),
        func.sum(func.coalesce(StockActivity.quantity_in,0)+func.coalesce(StockActivity.quantity_out,0)).label("movement_qty"),
    ).where(
        StockActivity.created_at >= start,
        StockActivity.created_at < datetime.combine(end+timedelta(days=1), datetime.min.time()),
    )
    if spec.get("warehouse_id"):
        from_location = aliased(Location, name="mnc_movement_from_location")
        to_location = aliased(Location, name="mnc_movement_to_location")
        movement_stmt = (movement_stmt
            .outerjoin(from_location, from_location.id == StockActivity.from_location_id)
            .outerjoin(to_location, to_location.id == StockActivity.to_location_id)
            .where(or_(
                from_location.warehouse_id == int(spec["warehouse_id"]),
                to_location.warehouse_id == int(spec["warehouse_id"]),
            )))
    movement = movement_stmt.group_by(StockActivity.item_id).subquery(f"mnc_{mode.lower()}_movement")
    stock=current_stock_by_item_subquery(spec,f"mnc_{mode.lower()}_stock")
    stmt=select(Item.item_code,Item.item_name,func.coalesce(movement.c.movement_qty,0).label("value")).select_from(Item).join(stock,stock.c.item_id==Item.id).outerjoin(movement,movement.c.item_id==Item.id).where(Item.is_active.is_(True),stock.c.available_qty>0)
    if mode=="NO": stmt=stmt.where(func.coalesce(movement.c.movement_qty,0)==0).order_by(stock.c.available_qty.desc())
    else: stmt=stmt.where(func.coalesce(movement.c.movement_qty,0)>0).order_by(func.coalesce(movement.c.movement_qty,0).asc())
    rows=list(db.session.execute(stmt.limit(int(spec.get("top_n") or 10))))
    return _ranking_payload("No Movement Items" if mode=="NO" else "Slow Moving Items",rows)


def shipment_eta_risk_payload(spec: dict):
    today=business_today(); active_statuses=("DISPATCHED","IN_TRANSIT","ARRIVED_AT_PORT","CLEARED_FROM_PORT","ARRIVED_AT_WAREHOUSE")
    days=(today-Shipment.expected_arrival_date)
    stmt=select(Shipment.shipment_ref.label("label"),days.label("value")).where(Shipment.is_active.is_(True),Shipment.status.in_(active_statuses),Shipment.expected_arrival_date<today)
    rows=list(db.session.execute(stmt.order_by(Shipment.expected_arrival_date.asc()).limit(int(spec.get("top_n") or 10))))
    maxv=max((float(r.value or 0) for r in rows),default=0)
    points=[{"label":r.label,"primary":float(r.value or 0),"height":0 if maxv<=0 else max(2,round(float(r.value or 0)/maxv*100,2))} for r in rows]
    return {"kind":"chart","title_override":"Shipment ETA Risk","series_labels":["Days Past ETA"],"points":points,"unit":"days","detail_available":True}


def expiry_stock_subquery(spec: dict, name: str="mnc_expiry_stock"):
    balances=operational_location_balance_subquery(f"{name}_balances")
    start,end,_=expiry_bounds(spec)
    removed=exists(select(InventoryStockRemoval.id).where(InventoryStockRemoval.inventory_receipt_id==InventoryReceipt.id))
    basis=str((spec.get("config") or {}).get("stock_basis") or "AVAILABLE").upper()
    basis_qty=balances.c.remaining_qty if basis=="ON_HAND" else balances.c.available_qty
    stmt=(select(
        InventoryReceipt.item_id.label("item_id"),
        func.sum(func.coalesce(balances.c.remaining_qty,0)).label("on_hand_qty"),
        func.sum(func.coalesce(balances.c.available_qty,0)).label("available_qty"),
        func.sum(func.coalesce(balances.c.allocated_qty,0)).label("allocated_qty"),
        func.sum(func.coalesce(balances.c.on_hold_qty,0)).label("stock_on_hold_qty"),
        func.sum(func.coalesce(basis_qty,0)).label("basis_qty"),
        func.min(InventoryReceipt.exp_date).label("nearest_expiry"),
    ).select_from(balances).join(InventoryReceipt,InventoryReceipt.id==balances.c.receipt_id).join(Item,Item.id==InventoryReceipt.item_id).join(Location,Location.id==balances.c.location_id).where(~removed,balances.c.remaining_qty>0))
    if start is not None: stmt=stmt.where(InventoryReceipt.exp_date>=start)
    if end is not None: stmt=stmt.where(InventoryReceipt.exp_date<=end)
    if spec.get("warehouse_id"): stmt=stmt.where(Location.warehouse_id==int(spec["warehouse_id"]))
    stmt=_apply_item_filters(stmt,spec,item_col=InventoryReceipt.item_id)
    sfda=str((spec.get("config") or {}).get("sfda_status") or "").upper()
    flag=str((spec.get("config") or {}).get("flag_status") or "").upper()
    if sfda in {"CLEARED","PENDING"}: stmt=stmt.where(InventoryReceipt.sfda_status==sfda)
    if flag in {"CLEAR","ACTIVE","RESOLVED"}: stmt=stmt.where(InventoryReceipt.stock_issue_status==flag)
    return stmt.group_by(InventoryReceipt.item_id).subquery(name)


def expiry_item_statement(user, spec: dict, *, mode: str="RISK", limit: int | None = None):
    expiry=expiry_stock_subquery(spec,f"mnc_expiry_{mode.lower()}")
    req=operations_requirement_subquery(user,spec,f"mnc_expiry_req_{mode.lower()}")
    available=func.coalesce(expiry.c.available_qty,0); basis=func.coalesce(expiry.c.basis_qty,0); requirement=func.coalesce(req.c.remaining_qty,0)
    potential=func.least(available,func.greatest(requirement,0)); risk=func.greatest(available-requirement,0); after=func.greatest(requirement-available,0)
    coverage=case((available>0,potential*100.0/available),else_=0)
    stmt=select(Item.id,Item.item_code,Item.nupco_code,Item.item_name,Item.item_type,Supplier.name.label("supplier"),expiry.c.nearest_expiry,expiry.c.on_hand_qty,expiry.c.available_qty,expiry.c.allocated_qty,expiry.c.stock_on_hold_qty,basis.label("basis_qty"),requirement.label("requirement"),potential.label("potential"),risk.label("risk"),after.label("requirement_after"),coverage.label("coverage")).select_from(expiry).join(Item,Item.id==expiry.c.item_id).join(Supplier,Supplier.id==Item.supplier_id).outerjoin(req,req.c.item_id==expiry.c.item_id)
    if mode=="NO_REQUIREMENT": stmt=stmt.where(available>0,requirement==0).order_by(risk.desc(),expiry.c.nearest_expiry.asc())
    elif mode=="EARLIEST": stmt=stmt.order_by(expiry.c.nearest_expiry.asc(),Item.item_name.asc())
    elif mode=="EXPOSURE": stmt=stmt.order_by(basis.desc(),expiry.c.nearest_expiry.asc())
    else: stmt=stmt.order_by(risk.desc(),expiry.c.nearest_expiry.asc())
    effective_limit = int(spec.get("top_n") or 10) if limit is None else int(limit)
    return stmt.limit(effective_limit) if effective_limit > 0 else stmt


def expiry_summary_payload(user,spec:dict):
    expiry=expiry_stock_subquery(spec,"mnc_expiry_summary_stock"); req=operations_requirement_subquery(user,spec,"mnc_expiry_summary_req")
    available=func.coalesce(expiry.c.available_qty,0); requirement=func.coalesce(req.c.remaining_qty,0); potential=func.least(available,func.greatest(requirement,0)); risk=func.greatest(available-requirement,0)
    joined=select(expiry.c.item_id,expiry.c.on_hand_qty,available.label("available"),requirement.label("requirement"),potential.label("potential"),risk.label("risk")).select_from(expiry).outerjoin(req,req.c.item_id==expiry.c.item_id).subquery("mnc_expiry_summary_joined")
    row=db.session.execute(select(func.count(joined.c.item_id),func.coalesce(func.sum(joined.c.on_hand_qty),0),func.coalesce(func.sum(joined.c.available),0),func.coalesce(func.sum(joined.c.requirement),0),func.coalesce(func.sum(joined.c.potential),0),func.coalesce(func.sum(joined.c.risk),0))).one()
    _,_,window=expiry_bounds(spec)
    points=[{"label":"Potential Utilization","primary":float(row[4] or 0)},{"label":"Expiry Risk","primary":float(row[5] or 0)}]
    maxv=max((p["primary"] for p in points),default=0)
    for p in points:p["height"]=0 if maxv<=0 else max(2,round(p["primary"]/maxv*100,2))
    return {"kind":"chart","title_override":"Expiry Watch","subtitle":window,"series_labels":["Quantity"],"points":points,"unit":"pcs","kpis":[{"label":"Near-Expiry Items","value":row[0] or 0},{"label":"Near-Expiry On Hand","value":row[1] or 0},{"label":"Near-Expiry Available","value":row[2] or 0},{"label":"Open Requirement","value":row[3] or 0},{"label":"Potential Utilization","value":row[4] or 0},{"label":"Expiry Risk","value":row[5] or 0}],"detail_available":True}


def expiry_ranking_payload(user,spec:dict,mode:str):
    rows=list(db.session.execute(expiry_item_statement(user,spec,mode=mode)))
    if mode=="EARLIEST": value_key="basis_qty"; title="Earliest Expiring Stock"
    elif mode=="NO_REQUIREMENT": value_key="risk"; title="Expiring Stock With No Requirement"
    else: value_key="basis_qty"; title="Top Expiry Exposure Items"
    maxv=max((float(getattr(r,value_key) or 0) for r in rows),default=0)
    points=[]
    for r in rows:
        v=float(getattr(r,value_key) or 0); days=(r.nearest_expiry-business_today()).days if r.nearest_expiry else None
        points.append({"label":f"{r.item_code} · {r.item_name}","primary":v,"secondary":float(r.requirement or 0),"height":0 if maxv<=0 else max(2,round(v/maxv*100,2)),"expiry":r.nearest_expiry.isoformat() if r.nearest_expiry else None,"days_to_expiry":days,"requirement":float(r.requirement or 0),"potential":float(r.potential or 0),"risk":float(r.risk or 0)})
    _,_,window=expiry_bounds(spec)
    return {"kind":"chart","title_override":title,"subtitle":window,"series_labels":["Expiry Quantity","Requirement"],"points":points,"unit":"pcs","detail_available":True}


def expiry_vs_requirement_payload(user,spec:dict):
    rows=list(db.session.execute(expiry_item_statement(user,spec,mode="EXPOSURE")))
    maxv=max((max(float(r.available_qty or 0),float(r.requirement or 0)) for r in rows),default=0)
    points=[{"label":f"{r.item_code} · {r.item_name}","primary":float(r.available_qty or 0),"secondary":float(r.requirement or 0),"height":0 if maxv<=0 else max(2,round(float(r.available_qty or 0)/maxv*100,2)),"secondary_height":0 if maxv<=0 else max(2,round(float(r.requirement or 0)/maxv*100,2))} for r in rows]
    _,_,window=expiry_bounds(spec)
    return {"kind":"chart","title_override":"Expiry vs Open Requirement","subtitle":window,"series_labels":["Expiring Available","Open Requirement"],"points":points,"unit":"pcs","detail_available":True}


def expiry_utilization_payload(user,spec:dict):
    expiry=expiry_stock_subquery(spec,"mnc_expiry_util_stock"); req=operations_requirement_subquery(user,spec,"mnc_expiry_util_req")
    available=func.coalesce(expiry.c.available_qty,0); requirement=func.coalesce(req.c.remaining_qty,0); potential=func.least(available,func.greatest(requirement,0)); risk=func.greatest(available-requirement,0)
    row=db.session.execute(select(func.coalesce(func.sum(potential),0),func.coalesce(func.sum(risk),0)).select_from(expiry).outerjoin(req,req.c.item_id==expiry.c.item_id)).one()
    points=[{"label":"Potentially Utilizable","primary":float(row[0] or 0)},{"label":"At Risk / Excess","primary":float(row[1] or 0)}]
    _,_,window=expiry_bounds(spec)
    return {"kind":"chart","title_override":"Potential Utilization vs Expiry Risk","subtitle":window,"series_labels":["Quantity"],"points":points,"unit":"pcs","detail_available":True}


def expiry_by_month_payload(spec:dict):
    balances=operational_location_balance_subquery("mnc_expiry_month_bal"); start,end,window=expiry_bounds(spec); removed=exists(select(InventoryStockRemoval.id).where(InventoryStockRemoval.inventory_receipt_id==InventoryReceipt.id)); basis=str((spec.get("config") or {}).get("stock_basis") or "AVAILABLE").upper(); qty=balances.c.remaining_qty if basis=="ON_HAND" else balances.c.available_qty
    period=func.date_trunc("month",InventoryReceipt.exp_date).label("period")
    stmt=select(period,func.sum(qty).label("value")).select_from(balances).join(InventoryReceipt,InventoryReceipt.id==balances.c.receipt_id).join(Item,Item.id==InventoryReceipt.item_id).join(Location,Location.id==balances.c.location_id).where(~removed,balances.c.remaining_qty>0)
    if start is not None:stmt=stmt.where(InventoryReceipt.exp_date>=start)
    if end is not None:stmt=stmt.where(InventoryReceipt.exp_date<=end)
    if spec.get("warehouse_id"):stmt=stmt.where(Location.warehouse_id==int(spec["warehouse_id"]))
    stmt=_apply_item_filters(stmt,spec,item_col=InventoryReceipt.item_id)
    rows=list(db.session.execute(stmt.group_by(period).order_by(period)))
    maxv=max((float(r.value or 0) for r in rows),default=0); points=[{"label":r.period.strftime("%b %Y") if r.period else "","primary":float(r.value or 0),"height":0 if maxv<=0 else max(2,round(float(r.value or 0)/maxv*100,2))} for r in rows]
    return {"kind":"chart","title_override":"Expiry Quantity by Month","subtitle":window,"series_labels":[f"{basis.replace('_',' ').title()} Quantity"],"points":points,"unit":"pcs","detail_available":True}


def expiry_dimension_payload(spec:dict,dimension:str):
    balances=operational_location_balance_subquery(f"mnc_expiry_dim_{dimension}_bal"); start,end,window=expiry_bounds(spec); removed=exists(select(InventoryStockRemoval.id).where(InventoryStockRemoval.inventory_receipt_id==InventoryReceipt.id)); basis=str((spec.get("config") or {}).get("stock_basis") or "AVAILABLE").upper(); qty=balances.c.remaining_qty if basis=="ON_HAND" else balances.c.available_qty
    if dimension=="warehouse":
        label=(Warehouse.warehouse_code+literal(" · ")+Warehouse.warehouse_name); stmt=select(label.label("label"),func.sum(qty).label("value")).select_from(balances).join(InventoryReceipt,InventoryReceipt.id==balances.c.receipt_id).join(Item,Item.id==InventoryReceipt.item_id).join(Location,Location.id==balances.c.location_id).join(Warehouse,Warehouse.id==Location.warehouse_id)
        groups=(Warehouse.id,Warehouse.warehouse_code,Warehouse.warehouse_name); title="Expiring Stock by Warehouse"
    elif dimension=="supplier":
        stmt=select(Supplier.name.label("label"),func.sum(qty).label("value")).select_from(balances).join(InventoryReceipt,InventoryReceipt.id==balances.c.receipt_id).join(Item,Item.id==InventoryReceipt.item_id).join(Supplier,Supplier.id==Item.supplier_id).join(Location,Location.id==balances.c.location_id); groups=(Supplier.id,Supplier.name); title="Expiring Stock by Supplier"
    else:
        stmt=select(ItemType.name.label("label"),func.sum(qty).label("value")).select_from(balances).join(InventoryReceipt,InventoryReceipt.id==balances.c.receipt_id).join(Item,Item.id==InventoryReceipt.item_id).join(ItemType,ItemType.id==Item.item_type_id).join(Location,Location.id==balances.c.location_id); groups=(ItemType.id,ItemType.name); title="Expiring Stock by Item Type"
    stmt=stmt.where(~removed,balances.c.remaining_qty>0)
    if start is not None:stmt=stmt.where(InventoryReceipt.exp_date>=start)
    if end is not None:stmt=stmt.where(InventoryReceipt.exp_date<=end)
    if spec.get("warehouse_id"):stmt=stmt.where(Location.warehouse_id==int(spec["warehouse_id"]))
    stmt=_apply_item_filters(stmt,spec,item_col=InventoryReceipt.item_id)
    rows=list(db.session.execute(stmt.group_by(*groups).order_by(func.sum(qty).desc()).limit(int(spec.get("top_n") or 10))))
    maxv=max((float(r.value or 0) for r in rows),default=0); points=[{"label":r.label,"primary":float(r.value or 0),"height":0 if maxv<=0 else max(2,round(float(r.value or 0)/maxv*100,2))} for r in rows]
    return {"kind":"chart","title_override":title,"subtitle":window,"series_labels":["Quantity"],"points":points,"unit":"pcs","detail_available":True}


def expiry_batch_detail_statement(spec:dict):
    balances=operational_location_balance_subquery("mnc_expiry_detail_bal"); start,end,_=expiry_bounds(spec); removed=exists(select(InventoryStockRemoval.id).where(InventoryStockRemoval.inventory_receipt_id==InventoryReceipt.id)); days=(InventoryReceipt.exp_date-business_today()).label("days_to_expiry")
    full_location=case(
        (Location.location_kind=="UNALLOCATED", Warehouse.warehouse_code+literal(" - Unallocated")),
        (Location.location_kind=="AISLE", Warehouse.warehouse_code+literal(" - ")+func.coalesce(Location.aisle_name,literal(""))),
        (Warehouse.is_rack_based.is_(True), Warehouse.warehouse_code+literal(" - ")+func.coalesce(Location.rack,literal(""))+literal(" - ")+func.coalesce(Location.level,literal(""))),
        else_=Warehouse.warehouse_code,
    )
    stmt=select(InventoryReceipt.item_id,Item.item_code,Item.nupco_code,Item.item_name,InventoryReceipt.batch,InventoryReceipt.mfg_date,InventoryReceipt.exp_date,days,Warehouse.warehouse_code,Location.rack,Location.level,full_location.label("full_location"),balances.c.remaining_qty.label("on_hand_qty"),balances.c.allocated_qty,balances.c.on_hold_qty,balances.c.available_qty,InventoryReceipt.sfda_status,InventoryReceipt.stock_issue_status,PurchaseOrder.po_ref.label("po")).select_from(balances).join(InventoryReceipt,InventoryReceipt.id==balances.c.receipt_id).join(Item,Item.id==InventoryReceipt.item_id).join(Location,Location.id==balances.c.location_id).join(Warehouse,Warehouse.id==Location.warehouse_id).outerjoin(PurchaseOrder,PurchaseOrder.id==InventoryReceipt.purchase_order_id).where(~removed,balances.c.remaining_qty>0)
    if start is not None:stmt=stmt.where(InventoryReceipt.exp_date>=start)
    if end is not None:stmt=stmt.where(InventoryReceipt.exp_date<=end)
    if spec.get("warehouse_id"):stmt=stmt.where(Location.warehouse_id==int(spec["warehouse_id"]))
    stmt=_apply_item_filters(stmt,spec,item_col=InventoryReceipt.item_id)
    return stmt.order_by(InventoryReceipt.exp_date.asc(),Item.item_name.asc(),InventoryReceipt.batch.asc(),Location.id.asc())


def requirement_detail_statement(user,spec:dict):
    inv=effective_invoiced_qty_subquery("mnc_req_detail_inv"); book=active_booked_qty_subquery("mnc_req_detail_book"); hold=active_on_hold_qty_subquery("mnc_req_detail_hold")
    doe=effective_doe_qty_subquery("mnc_req_detail_doe")

    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import remaining_qty_expression
    from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate
    remaining = case((open_po_predicate(), remaining_qty_expression(invoiced=inv.c.invoiced_qty, historical_invoiced=inv.c.historical_invoiced_qty, booked=book.c.booked_qty, held=hold.c.on_hold_qty, doe=doe.c.doe_qty)), else_=0)
    stmt=select(OperationsOrderLine.id,OperationsOrder.external_po_number.label("po"),OperationsOrderLine.line_number,Item.item_code,Item.item_name,OperationsOrderLine.quantity.label("order_qty"),func.coalesce(inv.c.invoiced_qty,0).label("invoiced_qty"),func.coalesce(book.c.booked_qty,0).label("booked_qty"),func.coalesce(hold.c.on_hold_qty,0).label("on_hold_qty"),remaining.label("remaining_qty"),OperationsOrderLine.med_rep.label("sales_rep"),OperationsOrderLine.tender,OperationsOrderLine.hospital.label("delivery_type"),OperationsOrderLine.delivery_location.label("delivery_location")).select_from(OperationsOrderLine).join(OperationsOrder,OperationsOrder.id==OperationsOrderLine.operations_order_id).join(Item,Item.id==OperationsOrderLine.item_id).outerjoin(inv,inv.c.operations_order_line_id==OperationsOrderLine.id).outerjoin(book,book.c.operations_order_line_id==OperationsOrderLine.id).outerjoin(hold,hold.c.operations_order_line_id==OperationsOrderLine.id).outerjoin(doe,doe.c.operations_order_line_id==OperationsOrderLine.id).where(OperationsOrderLine.is_active.is_(True), open_po_predicate())
    pred=operations_line_scope_predicate(user)
    if pred is not None:stmt=stmt.where(pred)
    stmt=_sales_filter(_apply_item_filters(stmt,spec,item_col=OperationsOrderLine.item_id),spec)
    if spec.get('widget_key') == 'item_requirement_vs_available':
        stmt = _schedule_requirement_filter(stmt, spec).add_columns(OperationsOrderLine.schedule_date.label('schedule_date'))
    return stmt.order_by(OperationsOrderLine.id.desc())


def expiry_attention_metrics(user) -> dict[str, float]:
    spec={"config":{"expiry_range_key":"NEXT_30_DAYS","stock_basis":"AVAILABLE"},"top_n":10,"warehouse_id":None,"supplier_id":None,"item_type_id":None,"item_id":None,"sales_rep_user_id":None}
    expiry=expiry_stock_subquery(spec,"mnc_expiry_attention_stock")
    req=operations_requirement_subquery(user,spec,"mnc_expiry_attention_req")
    available=func.coalesce(expiry.c.available_qty,0); requirement=func.coalesce(req.c.remaining_qty,0); risk=func.greatest(available-requirement,0)
    row=db.session.execute(select(
        func.count(expiry.c.item_id).filter(and_(available>0, requirement==0)),
        func.coalesce(func.sum(risk),0),
    ).select_from(expiry).outerjoin(req,req.c.item_id==expiry.c.item_id)).one()
    return {"no_requirement_items":float(row[0] or 0),"risk_qty":float(row[1] or 0)}


def item_requirement_detail_statement(user, spec: dict):
    if spec.get('widget_key') == 'item_requirement_vs_available':
        rows = _item_requirement_statement(user, spec).subquery('displayed_item_comparison')
        start, end, label = schedule_bounds(spec)
        return select(rows.c.item_code.label('ITEM CODE'), rows.c.nupco_code.label('NUPCO'),
            rows.c.item_name.label('ITEM NAME'), literal(label).label('SCHEDULE DATE RANGE'),
            rows.c.requirement.label('OPEN REQUIREMENT'), rows.c.available.label('AVAILABLE'),
            case((rows.c.minimum.is_(None), 'Not Set'), else_=rows.c.minimum.cast(db.String)).label('MINIMUM STOCK LEVEL'),
            rows.c.shortfall.label('SHORTFALL'), rows.c.surplus.label('SURPLUS')).order_by(rows.c.requirement.desc(),rows.c.id)
    req=operations_requirement_subquery(user,spec,"mnc_item_detail_req"); stock=current_stock_by_item_subquery(spec,"mnc_item_detail_stock")
    requirement=func.coalesce(req.c.remaining_qty,0); available=func.coalesce(stock.c.available_qty,0); shortfall=func.greatest(requirement-available,0); surplus=func.greatest(available-requirement,0); coverage=case((requirement>0,available*100.0/requirement),else_=None)
    return select(
        Item.item_code.label("ITEM CODE"),Item.nupco_code.label("NUPCO"),Item.item_name.label("ITEM NAME"),Item.item_type.label("ITEM TYPE"),Supplier.name.label("SUPPLIER"),
        requirement.label("OPEN REQUIREMENT"),available.label("AVAILABLE"),shortfall.label("SHORTFALL"),surplus.label("SURPLUS"),coverage.label("COVERAGE %")
    ).select_from(Item).join(Supplier,Supplier.id==Item.supplier_id).outerjoin(req,req.c.item_id==Item.id).outerjoin(stock,stock.c.item_id==Item.id).where(
        Item.is_active.is_(True),or_(requirement!=0,available!=0)
    ).order_by(shortfall.desc(),surplus.desc(),Item.item_name.asc())


def item_requirement_detail_rows(user, spec: dict, *, limit: int | None = None):
    stmt=item_requirement_detail_statement(user,spec)
    if limit: stmt=stmt.limit(int(limit))
    return [dict(r._mapping) for r in db.session.execute(stmt)]


def invoice_detail_statement(user, spec: dict):
    from SIERRA_HEALTHCARE.app.modules.invoices.access import invoice_line_scope_predicate
    stmt=(select(
        Invoice.invoice_number.label("INVOICE"),Invoice.customer_name.label("CUSTOMER NAME"),Invoice.city.label("CITY"),Invoice.customer_reference.label("CUSTOMER REFERENCE"),Invoice.status.label("STATUS"),Invoice.paid.label("PAID"),Invoice.receipt.label("RECEIPT"),
        Invoice.asn_number.label("ASN"),Invoice.gr_number.label("GR"),Invoice.sus_number.label("SUS"),Invoice.created_at.label("CREATED AT"),
        OperationsOrder.external_po_number.label("PO"),OperationsOrderLine.line_number.label("LINE"),Item.item_code.label("ITEM CODE"),Item.nupco_code.label("NUPCO"),Item.item_name.label("ITEM"),
        InvoiceLine.effective_qty.label("INVOICE QUANTITY"),InvoiceLine.sales_rep_name_snapshot.label("SALES REP"),InvoiceLine.tender_snapshot.label("TENDER"),InvoiceLine.hospital_store_snapshot.label("HOSPITAL / STORE")
    ).select_from(InvoiceLine).join(Invoice,Invoice.id==InvoiceLine.invoice_id).outerjoin(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id).outerjoin(OperationsOrder,OperationsOrder.id==OperationsOrderLine.operations_order_id).join(Item,Item.id==InvoiceLine.item_id))
    stmt=stmt.where(invoice_line_scope_predicate(user))
    if spec.get("sales_rep_user_id"): stmt=stmt.where(InvoiceLine.sales_rep_user_id==int(spec["sales_rep_user_id"]))
    stmt=_apply_item_filters(stmt,spec,item_col=InvoiceLine.item_id)
    start,end=_date_bounds(spec)
    if spec.get("date_range_key") and start is not None: stmt=stmt.where(Invoice.created_at>=start)
    if spec.get("date_range_key") and end is not None: stmt=stmt.where(Invoice.created_at<datetime.combine(end+timedelta(days=1),datetime.min.time()))
    return stmt.order_by(Invoice.created_at.desc(),Invoice.id.desc(),InvoiceLine.id.desc())


def delivered_detail_statement(user, spec: dict):
    item_identity=func.coalesce(OperationsBooking.replacement_item_id,OperationsBooking.item_id)
    stmt=(select(
        OperationsBooking.booking_ref.label("BOOKING"),OperationsOrder.external_po_number.label("PO"),OperationsOrderLine.line_number.label("LINE"),
        Item.item_code.label("ITEM CODE"),Item.nupco_code.label("NUPCO"),Item.item_name.label("ITEM"),OperationsBooking.actual_fulfillment_qty.label("DELIVERED QUANTITY"),
        OperationsBooking.delivered_at.label("DELIVERED AT"),OperationsOrderLine.med_rep.label("SALES REP"),OperationsOrderLine.tender.label("TENDER"),OperationsOrderLine.hospital.label("DELIVERY TYPE"),OperationsOrderLine.delivery_location.label("DELIVERY LOCATION")
    ).select_from(OperationsBooking).join(OperationsOrderLine,OperationsOrderLine.id==OperationsBooking.operations_entry_id).join(OperationsOrder,OperationsOrder.id==OperationsOrderLine.operations_order_id).join(Item,Item.id==item_identity).where(OperationsBooking.status.in_(("DELIVERED", "RETURNED"))))
    pred=operations_line_scope_predicate(user)
    if pred is not None: stmt=stmt.where(pred)
    if spec.get("sales_rep_user_id"): stmt=stmt.where(OperationsOrderLine.salesman_user_id==int(spec["sales_rep_user_id"]))
    if spec.get("item_id"): stmt=stmt.where(item_identity==int(spec["item_id"]))
    if spec.get("supplier_id"): stmt=stmt.where(Item.supplier_id==int(spec["supplier_id"]))
    if spec.get("item_type_id"): stmt=stmt.where(Item.item_type_id==int(spec["item_type_id"]))
    start,end=_date_bounds(spec)
    if start is not None: stmt=stmt.where(OperationsBooking.updated_at>=start)
    if end is not None: stmt=stmt.where(OperationsBooking.updated_at<datetime.combine(end+timedelta(days=1),datetime.min.time()))
    return stmt.order_by(OperationsBooking.delivered_at.desc().nullslast(),OperationsBooking.id.desc())


def shipment_eta_detail_statement(spec: dict):
    today=business_today(); active_statuses=("DISPATCHED","IN_TRANSIT","ARRIVED_AT_PORT","CLEARED_FROM_PORT","ARRIVED_AT_WAREHOUSE")
    days=(today-Shipment.expected_arrival_date)
    stmt=select(
        Shipment.shipment_ref.label("SHIPMENT"),Shipment.status.label("STATUS"),Shipment.expected_arrival_date.label("ETA"),days.label("DAYS PAST ETA"),
        Shipment.shipped_qty.label("SHIPMENT QUANTITY"),Shipment.bl_number.label("BL NO"),Shipment.container_number.label("CONTAINER"),Shipment.transport_mode.label("MODE")
    ).where(Shipment.is_active.is_(True),Shipment.status.in_(active_statuses),Shipment.expected_arrival_date<today)
    return stmt.order_by(Shipment.expected_arrival_date.asc(),Shipment.id.asc())


def expired_stock_payload(spec: dict):
    copied={**spec,"config":{**(spec.get("config") or {}),"expiry_range_key":"EXPIRED"}}
    expiry=expiry_stock_subquery(copied,"mnc_expired_physical")
    basis=str((copied.get("config") or {}).get("stock_basis") or "AVAILABLE").upper(); value=func.coalesce(expiry.c.basis_qty,0)
    stmt=select(Item.item_code,Item.item_name,value.label("value"),expiry.c.nearest_expiry).select_from(expiry).join(Item,Item.id==expiry.c.item_id).order_by(value.desc(),expiry.c.nearest_expiry.asc()).limit(int(copied.get("top_n") or 10))
    rows=list(db.session.execute(stmt)); maxv=max((float(r.value or 0) for r in rows),default=0)
    points=[{"label":f"{r.item_code} · {r.item_name}","primary":float(r.value or 0),"height":0 if maxv<=0 else max(2,round(float(r.value or 0)/maxv*100,2)),"expiry":r.nearest_expiry.isoformat() if r.nearest_expiry else None} for r in rows]
    return {"kind":"chart","title_override":"Expired Stock","subtitle":f"{basis.replace('_',' ').title()} Quantity","series_labels":["Expired Quantity"],"points":points,"unit":"pcs","detail_available":True}

def analytics_detail_bundle(user,spec:dict,perms:dict|None=None,*,limit:int|None=500):
    key=str(spec.get("widget_key") or "")
    def rows(stmt):
        if limit: stmt=stmt.limit(int(limit))
        return [dict(r._mapping) for r in db.session.execute(stmt)]
    if key in {"item_requirement_vs_available","high_requirement_low_stock","high_stock_low_requirement"}:
        return {"title":"Item Requirement / Stock Detail","sheets":{"Item Requirement Analysis":rows(item_requirement_detail_statement(user,spec)),"Open Requirement Detail":rows(requirement_detail_statement(user,spec))},"truncated":bool(limit)}
    if key.startswith("expiry_") or key=="expired_stock":
        copied=spec if key!="expired_stock" else {**spec,"config":{**(spec.get("config") or {}),"expiry_range_key":"EXPIRED"}}
        if key=="expired_stock":
            stock_rows=rows(expiry_batch_detail_statement(copied))
            return {"title":"Expired Stock Detail","sheets":{"Batch Location Detail":stock_rows},"truncated":bool(limit)}
        item_stmt=expiry_item_statement(user,copied,mode="RISK",limit=0)
        if limit:item_stmt=item_stmt.limit(int(limit))
        items=list(db.session.execute(item_stmt))
        item_rows=[{"Item Code":r.item_code,"NUPCO":r.nupco_code,"Item Name":r.item_name,"Item Type":r.item_type,"Supplier":r.supplier,"Nearest Expiry":r.nearest_expiry,"Near-Expiry On Hand":r.on_hand_qty,"Near-Expiry Available":r.available_qty,"Open Requirement":r.requirement,"Potential Utilization":r.potential,"Expiry Risk":r.risk,"Requirement After":r.requirement_after,"Utilization %":r.coverage} for r in items]
        return {"title":"Expiry Watch Detail","sheets":{"Item Expiry Analysis":item_rows,"Batch Location Detail":rows(expiry_batch_detail_statement(copied)),"Open Requirement Detail":rows(requirement_detail_statement(user,copied))},"truncated":bool(limit)}
    if key=="invoice_business_summary":
        return {"title":"Invoice Detail","sheets":{"Invoice Detail":rows(invoice_detail_statement(user,spec))},"truncated":bool(limit)}
    if key=="top_delivered_items":
        return {"title":"Delivery Detail","sheets":{"Delivery Detail":rows(delivered_detail_statement(user,spec))},"truncated":bool(limit)}
    if key=="shipment_eta_risk":
        return {"title":"Shipment ETA Risk Detail","sheets":{"Shipment Detail":rows(shipment_eta_detail_statement(spec))},"truncated":bool(limit)}
    return {"title":"Analytics Detail","sheets":{"Detailed Data":rows(requirement_detail_statement(user,spec))},"truncated":bool(limit)}

def build_mnc_payload(user,spec:dict,perms:dict|None=None):
    key=str(spec.get("widget_key") or "")
    if key=="po_quantity_status": return po_quantity_status_payload(user,spec)
    if key=="top_due_pos": return top_due_pos_payload(user,spec)
    if key=="due_by_supplier": return due_dimension_payload(user,spec,"supplier")
    if key=="due_by_item": return due_dimension_payload(user,spec,"item")
    if key=="invoice_business_summary": return invoice_business_summary_payload(user,spec)
    if key=="item_requirement_vs_available": return item_requirement_payload(user,spec,"ALL")
    if key=="high_requirement_low_stock": return item_requirement_payload(user,spec,"SHORTFALL")
    if key=="high_stock_low_requirement": return item_requirement_payload(user,spec,"SURPLUS")
    if key=="top_delivered_items": return top_delivered_payload(user,spec)
    if key=="slow_moving_items": return movement_speed_payload(spec,"SLOW")
    if key=="no_movement_items": return movement_speed_payload(spec,"NO")
    if key=="shipment_eta_risk": return shipment_eta_risk_payload(spec)
    if key=="expiry_watch_summary": return expiry_summary_payload(user,spec)
    if key=="expiry_exposure_items": return expiry_ranking_payload(user,spec,"EXPOSURE")
    if key=="expiry_earliest_batches": return expiry_ranking_payload(user,spec,"EARLIEST")
    if key=="expiry_by_month": return expiry_by_month_payload(spec)
    if key=="expiry_vs_requirement": return expiry_vs_requirement_payload(user,spec)
    if key=="expiry_utilization_risk": return expiry_utilization_payload(user,spec)
    if key=="expiry_no_requirement": return expiry_ranking_payload(user,spec,"NO_REQUIREMENT")
    if key=="expiry_by_warehouse": return expiry_dimension_payload(spec,"warehouse")
    if key=="expiry_by_supplier": return expiry_dimension_payload(spec,"supplier")
    if key=="expiry_by_item_type": return expiry_dimension_payload(spec,"item_type")
    if key=="expired_stock": return expired_stock_payload(spec)
    raise ValueError("No MNC analytics service is configured for this widget.")
