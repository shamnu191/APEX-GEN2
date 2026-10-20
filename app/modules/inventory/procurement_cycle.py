"""Item Analysis optional PO / Shipment metrics, keyed by canonical BIGINT Item IDs.

Uses the existing forecasting PO-line and Shipment-line helpers. Every shipment
line contributes to exactly one current lifecycle bucket; PO ordered/confirmed
are separate baseline/milestone metrics, never additive supply buckets.
"""
from __future__ import annotations
from sqlalchemy import case, func, select
from app.modules.procurement.forecasting import _effective_po_lines, _shipments_by_line

CYCLE_COLUMNS = (
    ("ORDERED", "Ordered Qty", "ordered_qty"),
    ("SUPPLIER_CONFIRMED", "Supplier Confirmed Qty", "supplier_confirmed_qty"),
    ("ORDERED_NOT_DISPATCHED", "Ordered Not Dispatched", "ordered_not_dispatched_qty"),
    ("DISPATCHED", "Dispatched Qty", "dispatched_qty"),
    ("IN_TRANSIT", "In Transit Qty", "in_transit_qty"),
    ("IN_PORT", "In Port Qty", "in_port_qty"),
    ("CLEARED", "Cleared / Ready Qty", "cleared_qty"),
    ("RECEIVED", "Received Good Qty", "received_qty"),
)
COLUMN_BY_KEY = {key: (label, column) for key, label, column in CYCLE_COLUMNS}
CYCLE_SORT_KEYS = frozenset(COLUMN_BY_KEY)


def parse_cycle_columns(value: str) -> tuple[str, ...]:
    """Strict whitelist: no SQL identifiers or routes may come from the browser."""
    raw = [v.strip().upper() for v in str(value or "").split(",") if v.strip()]
    # Old saved Item Analysis URLs may still contain the two dormant Ready
    # columns. Ignore only these known removed keys; reject all other input.
    retired = {"PRODUCT_READY", "READY_FOR_DISPATCH"}
    if len(raw) > len(CYCLE_COLUMNS) + len(retired) or any(
        v not in COLUMN_BY_KEY and v not in retired for v in raw
    ):
        raise ValueError("Invalid Procurement / Shipment column selection.")
    raw = [v for v in raw if v not in retired]
    chosen = set(raw)
    return tuple(key for key, _, _ in CYCLE_COLUMNS if key in chosen)


def procurement_cycle_by_item():
    """One row per Item. Shipment+receipt data grouped before PO joins.

    Supplier Confirmed reflects actual supplier response line approved qty;
    approved cancellations are excluded using the canonical effective PO line.
    """
    po_lines = _effective_po_lines()
    shipped = _shipments_by_line()
    shipment_line_totals = (
        select(shipped.c.po_line_id,
               func.coalesce(func.sum(shipped.c.shipped_qty), 0).label("shipped_qty"),
               func.coalesce(func.sum(shipped.c.good_qty), 0).label("received_qty"),
               *[func.coalesce(func.sum(case((shipped.c.stage == stage, shipped.c.inbound_qty), else_=0)), 0).label(stage)
                 for stage in ("dispatched", "in_transit", "in_port", "cleared")])
        .group_by(shipped.c.po_line_id)
        .subquery("cycle_shipments_by_po_line")
    )
    po_line_balances = (
        select(po_lines.c.item_id,
               po_lines.c.effective_qty.label("ordered_qty"),
               po_lines.c.supplier_confirmed_qty.label("supplier_confirmed_qty"),
               func.greatest(0, po_lines.c.effective_qty - func.coalesce(shipment_line_totals.c.shipped_qty, 0))
                   .label("ordered_not_dispatched_qty"),
               func.coalesce(shipment_line_totals.c.received_qty, 0).label("received_qty"),
               *[func.coalesce(shipment_line_totals.c[stage], 0).label(f"{stage}_qty")
                 for stage in ("dispatched", "in_transit", "in_port", "cleared")])
        .select_from(po_lines)
        .outerjoin(shipment_line_totals, shipment_line_totals.c.po_line_id == po_lines.c.po_line_id)
        .subquery("cycle_po_line_balance")
    )
    return (
        select(po_line_balances.c.item_id,
               *[func.coalesce(func.sum(po_line_balances.c[column]), 0).label(column)
                 for _, _, column in CYCLE_COLUMNS])
        .group_by(po_line_balances.c.item_id)
        .subquery("cycle_by_item")
    )
