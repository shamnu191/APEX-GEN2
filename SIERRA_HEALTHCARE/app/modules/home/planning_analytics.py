from __future__ import annotations

"""Read-only APEX allocation and procurement pipeline analytics.

Canonical PostgreSQL is the only data source.  Suggested allocation is a
planning simulation: it never creates Bookings, Holds, Inventory or Transfers.
"""

from collections import defaultdict
from datetime import date
from itertools import groupby

from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_aggregates import effective_doe_qty_subquery
from sqlalchemy import and_, case, exists, func, or_, select

from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.home.mnc_analytics import (
    _apply_item_filters, _sales_filter, current_stock_by_item_subquery,
    expiry_bounds, operations_requirement_subquery,
)
from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryStockRemoval
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_UNALLOCATED
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import active_booked_qty_subquery, active_on_hold_qty_subquery
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from SIERRA_HEALTHCARE.app.modules.procurement.models import (
    PurchaseOrder, PurchaseOrderLine, PurchaseOrderDispatch, PurchaseOrderDispatchLine,
    PurchaseOrderCancellationAction, APPROVED_CANCELLATION_ACTIONS,
    PO_STATUS_DRAFT, PO_STATUS_CANCELLED,
)
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, ShipmentLine, WarehouseReceipt


PLANNING_KEYS = frozenset({
    "stock_coverage_allocation", "procurement_pipeline", "procurement_gap_items",
    "ordered_not_dispatched", "waiting_arrival", "projected_supply",
    "unallocated_warehouse_stock", "expiry_allocation_opportunity",
})


def _filters(stmt, spec, item_col=Item.id):
    return _apply_item_filters(stmt, spec, item_col=item_col)


def _active_demand_statement(user, spec: dict):
    """Every authorized positive open Operations line, earliest due first."""
    invoiced = effective_invoiced_qty_subquery("plan_line_invoiced")
    booked = active_booked_qty_subquery("plan_line_booked")
    held = active_on_hold_qty_subquery("plan_line_held")
    doe = effective_doe_qty_subquery("plan_line_doe")

    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import remaining_qty_expression
    from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate
    remaining = case((open_po_predicate(), remaining_qty_expression(invoiced=invoiced.c.invoiced_qty, historical_invoiced=invoiced.c.historical_invoiced_qty, booked=booked.c.booked_qty, held=held.c.on_hold_qty, doe=doe.c.doe_qty)), else_=0)
    stmt = (
        select(
            OperationsOrderLine.id.label("line_id"), OperationsOrderLine.item_id,
            Item.item_code, Item.nupco_code, Item.item_name, Item.item_type,
            Supplier.name.label("supplier"), OperationsOrder.external_po_number.label("po"),
            OperationsOrderLine.line_number, OperationsOrderLine.schedule_date.label("due_date"),
            OperationsOrder.created_at.label("order_date"),
            OperationsOrderLine.hospital.label("delivery_type"), OperationsOrderLine.delivery_location, OperationsOrderLine.med_rep.label("sales_rep"),
            OperationsOrderLine.tender, remaining.label("open_requirement"),
            OperationsOrderLine.quantity.label("ordered_qty"),
            func.coalesce(invoiced.c.invoiced_qty, 0).label("invoiced_qty"),
            func.coalesce(booked.c.booked_qty, 0).label("booked_qty"),
            func.coalesce(held.c.on_hold_qty, 0).label("on_hold_qty"),
        )
        .select_from(OperationsOrderLine)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .join(Item, Item.id == OperationsOrderLine.item_id)
        .join(Supplier, Supplier.id == Item.supplier_id)
        .outerjoin(invoiced, invoiced.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(booked, booked.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(held, held.c.operations_order_line_id == OperationsOrderLine.id).outerjoin(doe, doe.c.operations_order_line_id == OperationsOrderLine.id)
        .where(OperationsOrderLine.is_active.is_(True), remaining > 0)
    )
    scope = operations_line_scope_predicate(user)
    if scope is not None:
        stmt = stmt.where(scope)
    stmt = _sales_filter(_filters(stmt, spec, OperationsOrderLine.item_id), spec)
    return stmt.order_by(
        OperationsOrderLine.item_id.asc(),
        OperationsOrderLine.schedule_date.asc().nullslast(),
        OperationsOrder.created_at.asc(), OperationsOrderLine.id.asc(),
    )


def _available_stock_statement(spec: dict, *, expiry_only: bool = False):
    """Current usable location sources ordered by Item / FEFO / BIGINT identity."""
    balances = operational_location_balance_subquery("plan_live_location_balances")
    removed = exists(select(InventoryStockRemoval.id).where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id))
    stmt = (
        select(
            InventoryReceipt.item_id, Item.item_code, Item.nupco_code, Item.item_name,
            Item.item_type, Supplier.name.label("supplier"),
            InventoryReceipt.id.label("inventory_id"), InventoryReceipt.display_reference.label("inventory_ref"),
            InventoryReceipt.batch, InventoryReceipt.exp_date,
            Location.id.label("location_id"), Location.location_kind,
            Warehouse.warehouse_code, Location.rack, Location.level, Location.aisle_name,
            balances.c.allocation_id, balances.c.available_qty.label("available_qty"),
        )
        .select_from(balances)
        .join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(Supplier, Supplier.id == Item.supplier_id)
        .join(Location, Location.id == balances.c.location_id)
        .join(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(
            ~removed, Item.is_active.is_(True), Location.is_active.is_(True),
            balances.c.available_qty > 0, InventoryReceipt.exp_date >= business_today(),
        )
    )
    if spec.get("warehouse_id"):
        stmt = stmt.where(Location.warehouse_id == int(spec["warehouse_id"]))
    stmt = _filters(stmt, spec, InventoryReceipt.item_id)
    if expiry_only:
        start, end, _ = expiry_bounds(spec)
        if start is not None:
            stmt = stmt.where(InventoryReceipt.exp_date >= start)
        if end is not None:
            stmt = stmt.where(InventoryReceipt.exp_date <= end)
    return stmt.order_by(
        InventoryReceipt.item_id.asc(), InventoryReceipt.exp_date.asc().nullslast(),
        InventoryReceipt.id.asc(), balances.c.allocation_id.asc(),
    )


def _by_item(stmt):
    result = db.session.execute(stmt.execution_options(stream_results=True, max_row_buffer=1000)).yield_per(1000)
    return iter((int(item_id), list(rows)) for item_id, rows in groupby(result, key=lambda r: int(r.item_id)))


def allocation_simulation(user, spec: dict, *, expiry_only=False):
    """Yield one Item result at a time; two grouped streaming queries, no N+1.

    FEFO supply is used only if the lot survives the receiving order's due date.
    Committed lots and future inbound shipments are never offered for planning.
    """
    from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
    supplies = _by_item(_available_stock_statement(spec, expiry_only=expiry_only))
    demands = _by_item(_active_demand_statement(user, spec))
    s = next(supplies, None)
    d = next(demands, None)
    while s is not None or d is not None:
        item_id = min(entry[0] for entry in (s, d) if entry is not None)
        sr = s[1] if s is not None and s[0] == item_id else []
        dr = d[1] if d is not None and d[0] == item_id else []
        if s is not None and s[0] == item_id:
            s = next(supplies, None)
        if d is not None and d[0] == item_id:
            d = next(demands, None)
        identity = sr[0] if sr else dr[0]
        available = sum(int(row.available_qty or 0) for row in sr)
        required = sum(int(row.open_requirement or 0) for row in dr)
        position_remaining = [int(row.available_qty or 0) for row in sr]
        allocations = []
        unfulfilled = []
        # Demand priority: due-date ASC/NULL LAST. Supply priority: expiry ASC.
        # Any already-expired source is excluded by _available_stock_statement.
        supply_idx = 0
        for demand in dr:
            pending = int(demand.open_requirement or 0)
            before = pending
            while pending > 0 and supply_idx < len(sr):
                stock = sr[supply_idx]
                if position_remaining[supply_idx] <= 0:
                    supply_idx += 1
                    continue
                if demand.due_date is not None and stock.exp_date is not None and stock.exp_date < demand.due_date:
                    # This stock is ineligible for this and any later-due order.
                    supply_idx += 1
                    continue
                take = min(position_remaining[supply_idx], pending)
                location = format_location_display(stock.warehouse_code, stock.rack, stock.level, location_kind=stock.location_kind, aisle_name=getattr(stock, "aisle_name", None))
                allocations.append({
                    "ITEM CODE": stock.item_code, "NUPCO": stock.nupco_code,
                    "ITEM NAME": stock.item_name, "SUPPLIER": stock.supplier,
                    "SOURCE WAREHOUSE": stock.warehouse_code,
                    "SOURCE LOCATION": location, "BATCH": stock.batch,
                    "EXP DATE": stock.exp_date, "SOURCE AVAILABLE QUANTITY": int(stock.available_qty),
                    "INVENTORY ID": int(stock.inventory_id), "LOCATION ID": int(stock.location_id),
                    "PO": demand.po, "PO LINE": demand.line_number,
                    "OPERATIONS LINE ID": int(demand.line_id),
                    "DELIVERY TYPE": demand.delivery_type, "DELIVERY LOCATION": demand.delivery_location, "SALES REP": demand.sales_rep,
                    "DUE DATE": demand.due_date,
                    "OPEN REQUIREMENT BEFORE": before,
                    "SUGGESTED ALLOCATED QUANTITY": take,
                    "OPEN REQUIREMENT AFTER": pending - take,
                    "BASIS": "FEFO Stock · Earliest Due Order · Planning Only",
                })
                position_remaining[supply_idx] -= take
                pending -= take
                before = pending
                if position_remaining[supply_idx] <= 0:
                    supply_idx += 1
            if pending:
                unfulfilled.append({
                    "PO": demand.po, "LINE": demand.line_number,
                    "ITEM CODE": demand.item_code, "ITEM NAME": demand.item_name,
                    "DUE DATE": demand.due_date,
                    "OPEN REQUIREMENT": int(demand.open_requirement),
                    "SUGGESTED ALLOCATED": int(demand.open_requirement) - pending,
                    "UNFULFILLED": pending, "SALES REP": demand.sales_rep,
                    "DELIVERY TYPE": demand.delivery_type, "DELIVERY LOCATION": demand.delivery_location, "TENDER": demand.tender,
                })
        suggested = sum(int(r["SUGGESTED ALLOCATED QUANTITY"]) for r in allocations)
        shortage = required - suggested
        surplus = available - suggested
        status = "NO CURRENT REQUIREMENT" if required == 0 else (
            "NO AVAILABLE STOCK" if available == 0 else (
                "FULLY COVERED" if shortage == 0 else "PARTIALLY COVERED"))
        yield {
            "item_id": item_id, "item_code": identity.item_code, "nupco": identity.nupco_code,
            "item_name": identity.item_name, "item_type": identity.item_type,
            "supplier": identity.supplier, "requirement": required,
            "available": available, "allocated": suggested,
            "unfulfilled": shortage, "surplus": surplus,
            "coverage": (round(suggested / required * 100, 2) if required else None),
            "status": status, "allocations": allocations, "unfulfilled_orders": unfulfilled,
            "remaining_stock": [
                {"ITEM CODE": stock.item_code, "ITEM NAME": stock.item_name,
                 "BATCH": stock.batch, "EXP DATE": stock.exp_date,
                 "WAREHOUSE": stock.warehouse_code,
                 "LOCATION": format_location_display(stock.warehouse_code, stock.rack, stock.level, location_kind=stock.location_kind, aisle_name=getattr(stock, "aisle_name", None)),
                 "AVAILABLE BEFORE": int(stock.available_qty),
                 "SUGGESTED ALLOCATED": int(stock.available_qty) - position_remaining[i],
                 "SURPLUS AFTER": position_remaining[i], "SUPPLIER": stock.supplier}
                for i, stock in enumerate(sr) if position_remaining[i] > 0
            ],
        }


def _payload_from_points(title: str, metrics: list[dict], points: list[dict], *, labels=None):
    max_value = max((max(float(p.get("primary") or 0), float(p.get("secondary") or 0)) for p in points), default=0)
    for p in points:
        for key, size_key in (("primary", "height"), ("secondary", "secondary_height")):
            if key in p:
                value = float(p[key] or 0)
                p[size_key] = 0 if max_value <= 0 else max(2, round(value / max_value * 100, 2))
    return {"kind":"chart", "title_override":title, "series_labels":labels or ["Quantity"],
            "points":points, "unit":"pcs", "kpis":metrics, "detail_available":True}


def allocation_payload(user, spec: dict, *, expiry_only=False):
    totals = defaultdict(float)
    top = []
    for row in allocation_simulation(user, spec, expiry_only=expiry_only):
        for name in ("requirement", "available", "allocated", "unfulfilled", "surplus"):
            totals[name] += row[name]
        if row["requirement"] > 0 and row["unfulfilled"] == 0:
            totals["fully_covered_items"] += 1
        if row["unfulfilled"] > 0:
            totals["shortage_items"] += 1
        if row["surplus"] > 0:
            totals["surplus_items"] += 1
        if row["requirement"] and not row["available"]:
            totals["zero_stock_items"] += 1
        top.append({"label": f"{row['item_code']} · {row['item_name']}",
                    "primary":row["requirement"], "secondary":row["allocated"],
                    "unfulfilled":row["unfulfilled"], "surplus":row["surplus"]})
    top.sort(key=lambda r:(-r["unfulfilled"],-r["primary"],r["label"]))
    top = top[:max(1, min(20, int(spec.get("top_n") or 10)))]
    metrics = [{"label":label,"value":totals[key]} for key,label in (
        ("requirement","Open Requirement"),("available","Current Available"),
        ("allocated","Suggested Allocation"),("unfulfilled","Unfulfilled"),
        ("surplus","Surplus"),("fully_covered_items","Fully Covered Items"),
        ("shortage_items","Shortage Items"),("zero_stock_items","Items With Zero Stock"),
    )]
    title = "Expiry Suggested Allocation" if expiry_only else "Stock Coverage & Allocation"
    return {**_payload_from_points(title,metrics,top,labels=["Open Requirement","Suggested Allocation"]),
            "subtitle":"Planning only · FEFO Stock + Earliest Due PO · No ERP transaction"}


def _planning_pipeline_sources(spec: dict):
    """One order-basis SQL source for planning summaries and detail exports."""
    from SIERRA_HEALTHCARE.app.modules.procurement.forecasting import _pipeline_projection_by_po_line
    cancel = (
        select(PurchaseOrderCancellationAction.purchase_order_line_id.label("line_id"),
               func.sum(PurchaseOrderCancellationAction.approved_cancel_qty).label("cancelled_qty"))
        .where(PurchaseOrderCancellationAction.purchase_order_line_id.is_not(None),
               PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)))
        .group_by(PurchaseOrderCancellationAction.purchase_order_line_id)
        .subquery("pipeline_cancellations")
    )
    dispatch = (
        select(PurchaseOrderDispatchLine.purchase_order_line_id.label("line_id"),
               func.sum(PurchaseOrderDispatchLine.dispatched_qty).label("dispatched_qty"))
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .where(PurchaseOrderDispatch.is_active.is_(True))
        .group_by(PurchaseOrderDispatchLine.purchase_order_line_id)
        .subquery("pipeline_dispatch")
    )
    # Preserve planning's Order basis even before a supplier response. Scope
    # remains a PostgreSQL query; no list of all PO or Item identities is loaded.
    po_statement=(select(PurchaseOrderLine.id.label("po_line_id"),PurchaseOrderLine.item_id,
        PurchaseOrderLine.procurement_route,PurchaseOrder.status.label("po_status"),
        PurchaseOrderLine.ordered_qty.label("original_ordered_qty"),
        func.coalesce(cancel.c.cancelled_qty,0).label("cancelled_qty"),
        func.greatest(PurchaseOrderLine.ordered_qty-func.coalesce(cancel.c.cancelled_qty,0),0).label("ordered_qty"))
        .join(PurchaseOrder,PurchaseOrder.id==PurchaseOrderLine.purchase_order_id)
        .outerjoin(cancel,cancel.c.line_id==PurchaseOrderLine.id))
    if spec.get("supplier_id"):
        po_statement=po_statement.where(PurchaseOrder.supplier_id==int(spec["supplier_id"]))
    if spec.get("item_id"):
        po_statement=po_statement.where(PurchaseOrderLine.item_id==int(spec["item_id"]))
    po=po_statement.subquery("planning_pipeline_po_lines")
    processed = (
        select(WarehouseReceipt.shipment_line_id.label("line_id"),
               func.sum(WarehouseReceipt.received_qty).label("received_qty"))
        .where(WarehouseReceipt.shipment_line_id.is_not(None))
        .group_by(WarehouseReceipt.shipment_line_id).subquery("pipeline_received")
    )
    waiting=func.greatest(ShipmentLine.shipped_qty-func.coalesce(processed.c.received_qty,0),0)
    stage=case((Shipment.status=="DISPATCHED","dispatched"),
        (Shipment.status=="IN_TRANSIT","in_transit"),
        (Shipment.status=="ARRIVED_AT_PORT","in_port"),else_="cleared")
    shipped=(select(ShipmentLine.id.label("shipment_line_id"),ShipmentLine.item_id,
        ShipmentLine.purchase_order_line_id.label("po_line_id"),Shipment.dispatch_id,
        ShipmentLine.shipped_qty,func.coalesce(processed.c.received_qty,0).label("processed_qty"),
        waiting.label("inbound_qty"),stage.label("stage"))
        .select_from(ShipmentLine).join(Shipment,Shipment.id==ShipmentLine.shipment_id)
        .join(PurchaseOrderDispatch,PurchaseOrderDispatch.id==Shipment.dispatch_id)
        .outerjoin(processed,processed.c.line_id==ShipmentLine.id)
        .where(Shipment.is_active.is_(True),PurchaseOrderDispatch.is_active.is_(True),
               ShipmentLine.purchase_order_line_id.in_(select(po.c.po_line_id)))
        .subquery("planning_pipeline_shipments"))
    future,shipment_rows=_pipeline_projection_by_po_line(po,shipped)
    undisp=case((po.c.procurement_route=="LOCAL_FACTORY",
        func.greatest(po.c.ordered_qty-func.coalesce(future.c.physical_received,0),0)),
        else_=func.greatest(po.c.ordered_qty-func.coalesce(dispatch.c.dispatched_qty,0)
                           -func.coalesce(future.c.unpaired_local,0),0))
    line_quantities=(select(po.c.po_line_id,po.c.item_id,po.c.po_status,
        po.c.original_ordered_qty,po.c.cancelled_qty,
        func.coalesce(dispatch.c.dispatched_qty,0).label("dispatched_qty"),
        undisp.label("not_dispatched_qty"))
        .select_from(po).outerjoin(dispatch,dispatch.c.line_id==po.c.po_line_id)
        .outerjoin(future,future.c.po_line_id==po.c.po_line_id)
        .subquery("planning_line_quantities"))
    return line_quantities,shipment_rows


def pipeline_subqueries(user, spec: dict):
    """The exact order-basis totals also used by both planning detail exports."""
    lines,shipments=_planning_pipeline_sources(spec)
    ordered_not_dispatched=(select(lines.c.item_id,func.sum(lines.c.not_dispatched_qty).label("qty"))
        .where(lines.c.po_status.notin_((PO_STATUS_DRAFT,PO_STATUS_CANCELLED)))
        .group_by(lines.c.item_id).subquery("pipeline_undispatched"))
    incoming=(select(shipments.c.item_id,func.sum(shipments.c.remaining_inbound_qty).label("qty"))
        .group_by(shipments.c.item_id).subquery("pipeline_waiting_receipt"))
    return ordered_not_dispatched,incoming


def procurement_pipeline_statement(user, spec: dict):
    active_lines = _active_demand_statement(user, spec).order_by(None).subquery("pipeline_active_lines")
    requirement = (
        select(active_lines.c.item_id.label("item_id"),
               func.sum(active_lines.c.open_requirement).label("remaining_qty"))
        .group_by(active_lines.c.item_id).subquery("pipeline_req")
    )
    stock = current_stock_by_item_subquery(spec, "pipeline_current_stock")
    undispatched, inbound = pipeline_subqueries(user, spec)
    req_qty = func.coalesce(requirement.c.remaining_qty, 0)
    avail = func.coalesce(stock.c.available_qty, 0)
    undisp = func.coalesce(undispatched.c.qty, 0)
    waiting = func.coalesce(inbound.c.qty, 0)
    projected = avail + undisp + waiting
    gap = func.greatest(req_qty - projected, 0)
    surplus = func.greatest(projected - req_qty, 0)
    stmt = (
        select(Item.id.label("item_id"), Item.item_code, Item.nupco_code,
               Item.item_name, Item.item_type, Supplier.name.label("supplier"),
               req_qty.label("open_requirement"), avail.label("available"),
               undisp.label("ordered_not_dispatched"), waiting.label("waiting_receipt"),
               projected.label("projected_supply"), gap.label("procurement_gap"),
               surplus.label("projected_surplus"))
        .select_from(Item).join(Supplier, Supplier.id == Item.supplier_id)
        .outerjoin(requirement, requirement.c.item_id == Item.id)
        .outerjoin(stock, stock.c.item_id == Item.id)
        .outerjoin(undispatched, undispatched.c.item_id == Item.id)
        .outerjoin(inbound, inbound.c.item_id == Item.id)
        .where(Item.is_active.is_(True), or_(req_qty > 0, avail > 0, undisp > 0, waiting > 0))
    )
    return _filters(stmt, spec)


def procurement_payload(user, spec: dict, *, key="procurement_pipeline"):
    stmt = procurement_pipeline_statement(user, spec)
    source = stmt.subquery("pipeline_group")
    sums = db.session.execute(select(*(
        func.coalesce(func.sum(getattr(source.c,name)),0).label(name)
        for name in ("open_requirement","available","ordered_not_dispatched","waiting_receipt","projected_supply","procurement_gap","projected_surplus")
    ))).one()
    labels={"procurement_pipeline":"Procurement Pipeline","procurement_gap_items":"Top Procurement Gap Items","ordered_not_dispatched":"Ordered Not Dispatched","waiting_arrival":"Waiting for Arrival / Receipt","projected_supply":"Projected Supply"}
    field={"procurement_gap_items":"procurement_gap","ordered_not_dispatched":"ordered_not_dispatched","waiting_arrival":"waiting_receipt","projected_supply":"projected_supply"}.get(key,"open_requirement")
    rows = list(db.session.execute(
        select(source).order_by(getattr(source.c, field).desc(), source.c.item_id.asc())
        .limit(max(1, min(20, int(spec.get("top_n") or 10))))
    ))
    points=[{"label":f"{r.item_code} · {r.item_name}","primary":float(getattr(r,field) or 0),"secondary":float(r.available or 0)} for r in rows]
    metrics=[{"label":label,"value":float(getattr(sums,name) or 0)} for name,label in (
        ("open_requirement","Open Requirement"),("available","Current Available"),
        ("ordered_not_dispatched","Not Dispatched"),("waiting_receipt","Waiting Receipt"),
        ("projected_supply","Projected Supply"),("procurement_gap","Procurement Gap"),
        ("projected_surplus","Projected Surplus"),
    )]
    return {**_payload_from_points(labels[key],metrics,points,labels=[field.replace('_',' ').title(),"Current Available"]),
            "subtitle":"Current Available + undispatched PO + unreceived Shipment (projected, not guaranteed)"}


def unallocated_stock_payload(spec:dict):
    balances = operational_location_balance_subquery("mnc_unallocated_stock")
    removed = exists(select(InventoryStockRemoval.id).where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id))
    stmt = (
        select(Warehouse.warehouse_code.label("label"), func.sum(balances.c.remaining_qty).label("qty"))
        .select_from(balances).join(InventoryReceipt,InventoryReceipt.id==balances.c.receipt_id)
        .join(Location,Location.id==balances.c.location_id)
        .join(Warehouse,Warehouse.id==Location.warehouse_id)
        .join(Item,Item.id==InventoryReceipt.item_id)
        .where(Location.location_kind==LOCATION_KIND_UNALLOCATED,balances.c.remaining_qty>0,~removed)
    )
    if spec.get("warehouse_id"): stmt=stmt.where(Location.warehouse_id==int(spec["warehouse_id"]))
    stmt=_filters(stmt,spec,InventoryReceipt.item_id)
    rows=list(db.session.execute(stmt.group_by(Warehouse.id,Warehouse.warehouse_code).order_by(func.sum(balances.c.remaining_qty).desc()).limit(20)))
    points=[{"label":r.label,"primary":float(r.qty or 0)} for r in rows]
    return _payload_from_points("Unallocated Warehouse Stock",[{"label":"Unallocated On Hand","value":sum(r["primary"] for r in points)}],points)


def planning_payload(user, spec:dict):
    key=str(spec.get("widget_key") or "")
    if key=="stock_coverage_allocation": return allocation_payload(user,spec)
    if key=="expiry_allocation_opportunity": return allocation_payload(user,spec,expiry_only=True)
    if key=="unallocated_warehouse_stock": return unallocated_stock_payload(spec)
    return procurement_payload(user,spec,key=key)


# These details and exports are generated only when explicitly requested,
# never during normal dashboard shell loads.
def ordered_not_dispatched_detail_statement(spec: dict):
    quantities,_=_planning_pipeline_sources(spec)
    remaining=quantities.c.not_dispatched_qty
    stmt = (
        select(PurchaseOrder.po_ref.label("PO"), PurchaseOrderLine.id.label("PO LINE ID"),
               Item.item_code.label("ITEM CODE"), Item.nupco_code.label("NUPCO"),
               Item.item_name.label("ITEM NAME"), Supplier.name.label("SUPPLIER"),
               PurchaseOrderLine.ordered_qty.label("ORDERED QUANTITY"),
               quantities.c.cancelled_qty.label("CANCELLED QUANTITY"),
               quantities.c.dispatched_qty.label("DISPATCHED QUANTITY"),
               remaining.label("NOT DISPATCHED QUANTITY"))
        .select_from(PurchaseOrderLine).join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
        .join(Item, Item.id == PurchaseOrderLine.item_id).join(Supplier, Supplier.id == Item.supplier_id)
        .join(quantities,quantities.c.po_line_id==PurchaseOrderLine.id)
        .where(PurchaseOrder.status.notin_((PO_STATUS_DRAFT, PO_STATUS_CANCELLED)), remaining > 0)
    )
    if spec.get("supplier_id"): stmt = stmt.where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    stmt = _filters(stmt, spec, PurchaseOrderLine.item_id)
    return stmt.order_by(PurchaseOrder.id.asc(), PurchaseOrderLine.id.asc())


def waiting_arrival_detail_statement(spec: dict):
    _,quantities=_planning_pipeline_sources(spec)
    waiting=quantities.c.remaining_inbound_qty
    stmt = (
        select(Shipment.shipment_ref.label("SHIPMENT"), PurchaseOrder.po_ref.label("PO"),
               ShipmentLine.id.label("SHIPMENT LINE ID"), Item.item_code.label("ITEM CODE"),
               Item.nupco_code.label("NUPCO"), Item.item_name.label("ITEM NAME"),
               Supplier.name.label("SUPPLIER"), ShipmentLine.shipped_qty.label("SHIPPED QUANTITY"),
               quantities.c.processed_qty.label("RECEIPT PROCESSED QUANTITY"),
               waiting.label("WAITING FOR RECEIPT QUANTITY"))
        .select_from(ShipmentLine).join(Shipment, Shipment.id == ShipmentLine.shipment_id)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == Shipment.dispatch_id)
        .join(PurchaseOrder, PurchaseOrder.id == ShipmentLine.purchase_order_id)
        .join(Item, Item.id == ShipmentLine.item_id).join(Supplier, Supplier.id == Item.supplier_id)
        .join(quantities,quantities.c.shipment_line_id==ShipmentLine.id)
        .where(Shipment.is_active.is_(True), PurchaseOrderDispatch.is_active.is_(True), waiting > 0)
    )
    stmt = _filters(stmt, spec, ShipmentLine.item_id)
    return stmt.order_by(Shipment.id.asc(), ShipmentLine.id.asc())


def allocation_report_rows(user, spec: dict, sheet: str, *, expiry_only=False):
    """Stream one output sheet at a time. No data mutation or detail on Home load."""
    for result in allocation_simulation(user, spec, expiry_only=expiry_only):
        if sheet == "items":
            yield {
                "ITEM CODE":result["item_code"], "NUPCO":result["nupco"],
                "ITEM NAME":result["item_name"], "ITEM TYPE":result["item_type"],
                "SUPPLIER":result["supplier"], "OPEN REQUIREMENT":result["requirement"],
                "CURRENT AVAILABLE":result["available"], "SUGGESTED ALLOCATED":result["allocated"],
                "UNFULFILLED":result["unfulfilled"], "SURPLUS":result["surplus"],
                "COVERAGE %":result["coverage"], "STATUS":result["status"],
            }
        elif sheet == "allocations":
            yield from result["allocations"]
        elif sheet == "unfulfilled":
            yield from result["unfulfilled_orders"]
        elif sheet == "surplus":
            yield from result["remaining_stock"]


def planning_detail_bundle(user, spec: dict, *, limit=500):
    key = spec.get("widget_key")
    if key in {"stock_coverage_allocation", "expiry_allocation_opportunity"}:
        expiry = key == "expiry_allocation_opportunity"
        sheets = {}
        for name, what in (("Item Coverage", "items"), ("Suggested Allocation", "allocations"),
                           ("Unfulfilled Orders", "unfulfilled"), ("Remaining Stock", "surplus")):
            from itertools import islice
            sheets[name] = list(islice(allocation_report_rows(user, spec, what, expiry_only=expiry), limit))
        return {"title":"Suggested Allocation · Planning Only", "sheets":sheets, "truncated":True}
    if key == "unallocated_warehouse_stock":
        from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery
        b = operational_location_balance_subquery("unallocated_drill")
        stmt = (select(Item.item_code, Item.item_name, InventoryReceipt.batch,
                       InventoryReceipt.exp_date, Warehouse.warehouse_code,
                       b.c.remaining_qty, b.c.available_qty)
                .select_from(b).join(InventoryReceipt, InventoryReceipt.id == b.c.receipt_id)
                .join(Location, Location.id == b.c.location_id)
                .join(Warehouse, Warehouse.id == Location.warehouse_id)
                .join(Item, Item.id == InventoryReceipt.item_id)
                .where(Location.location_kind == LOCATION_KIND_UNALLOCATED, b.c.remaining_qty > 0))
        if spec.get("warehouse_id"): stmt = stmt.where(Location.warehouse_id == int(spec["warehouse_id"]))
        stmt = _filters(stmt, spec, InventoryReceipt.item_id).limit(limit)
        return {"title":"Unallocated Stock Detail", "sheets":{"Stock Positions":[dict(r._mapping) for r in db.session.execute(stmt)]}, "truncated":True}
    return {"title":"Procurement Pipeline Detail", "sheets":{
        "Item Pipeline":[dict(r._mapping) for r in db.session.execute(procurement_pipeline_statement(user,spec).limit(limit))],
        "Ordered Not Dispatched":[dict(r._mapping) for r in db.session.execute(ordered_not_dispatched_detail_statement(spec).limit(limit))],
        "Waiting Warehouse Receipt":[dict(r._mapping) for r in db.session.execute(waiting_arrival_detail_statement(spec).limit(limit))],
    },"truncated":True}


def planning_open_requirement_detail_statement(user, spec: dict):
    """The exact positive Operations lines contributing to planning demand."""
    active = _active_demand_statement(user, spec)
    return active
