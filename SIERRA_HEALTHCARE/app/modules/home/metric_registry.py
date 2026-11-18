"""Stable analytics identities, units, colors and composition rules.

Colors travel with canonical keys, never with selection position. Current
balances and dated event volumes are intentionally different metric families.
"""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    color: str
    unit: str = "Quantity"
    family: str = "current"
    time_series: bool = False
    financial: bool = False


METRICS = {m.key: m for m in (
    Metric("on_hand", "On Hand Quantity", "#64748b"),
    Metric("available", "Available Quantity", "#0d9488"),
    Metric("booked", "Booked Quantity", "#3b82f6"),
    Metric("on_hold", "On Hold Quantity", "#d99a13"),
    Metric("warehouse_held", "Holded by Warehouse Quantity", "#8b5cf6"),
    Metric("near_expiry", "Near Expiry Quantity", "#e5ad21"),
    Metric("expired", "Expired Quantity", "#e05261"),
    Metric("sfda_pending", "SFDA Pending Quantity", "#e87924"),
    Metric("sfda_cleared", "SFDA Cleared Quantity", "#22a06b"),
    Metric("flagged", "Flagged Quantity", "#c75183"),
    Metric("effective_ordered", "Effective Ordered Quantity", "#64748b"),
    Metric("supplier_confirmed", "Supplier Confirmed Quantity", "#22a06b"),
    Metric("supplier_shortfall", "Supplier Shortfall Quantity", "#e05261"),
    Metric("ordered_not_dispatched", "Ordered Not Dispatched Quantity", "#8b5cf6"),
    Metric("dispatched_total", "Dispatched Quantity", "#06a6c8"),
    Metric("remaining_po", "Remaining PO Quantity", "#d99a13"),
    Metric("dispatched", "Dispatched Quantity", "#06a6c8"),
    Metric("in_transit", "In Transit Quantity", "#3b82f6"),
    Metric("in_port", "Arrived at Port Quantity", "#e87924"),
    Metric("cleared", "Cleared / Ready for Receiving Quantity", "#22a06b"),
    Metric("received_good_current", "Received Good Quantity", "#0d9488"),
    Metric("unallocated", "Unallocated Quantity", "#e87924"),
    Metric("physically_placed", "Physically Placed Quantity", "#3b82f6"),
    Metric("pending_allocation", "Pending Physical Allocation Quantity", "#d99a13"),
    Metric("received_good", "Received Good Quantity", "#0d9488", family="movement", time_series=True),
    Metric("damaged", "Damaged Quantity", "#e05261", family="movement", time_series=True),
    Metric("transfer_out", "Transfer Out Quantity", "#06a6c8", family="movement", time_series=True),
    Metric("transfer_return", "Transfer Return Quantity", "#8b5cf6", family="movement", time_series=True),
    Metric("operations_qty", "Operations Order Quantity", "#64748b", time_series=True),
    Metric("effective_invoiced", "Effective Invoiced Quantity", "#06a6c8", time_series=True),
    Metric("remaining_requirement", "Remaining Requirement Quantity", "#e05261"),
    Metric("fulfilled", "Fulfilled Quantity", "#22a06b", family="movement", time_series=True),
    Metric("issued_count", "Issued Invoice Count (active)", "#3b82f6", unit="Invoices", time_series=True),
    Metric("cancelled_count", "Cancelled Invoice Count", "#b66b78", unit="Invoices", time_series=True),
    Metric("paid_count", "Paid Invoice Count", "#0d9488", unit="Invoices", time_series=True),
    Metric("unpaid_count", "Unpaid Invoice Count", "#d99a13", unit="Invoices"),
    Metric("invoice_value", "Invoice Value (active)", "#64748b", unit="SAR", time_series=True, financial=True),
    Metric("paid_value", "Paid Invoice Value", "#0d9488", unit="SAR", time_series=True, financial=True),
    Metric("unpaid_value", "Unpaid Invoice Value", "#d99a13", unit="SAR", financial=True),
)}

DOMAINS = {
    "inventory_analytics": ("on_hand", "available", "booked", "on_hold", "warehouse_held", "near_expiry", "expired", "sfda_pending", "sfda_cleared", "flagged"),
    "procurement_analytics": ("effective_ordered", "supplier_confirmed", "supplier_shortfall", "ordered_not_dispatched", "dispatched_total", "remaining_po"),
    "shipment_analytics": ("dispatched", "in_transit", "in_port", "cleared", "received_good_current"),
    "warehouse_analytics": ("on_hand", "unallocated", "physically_placed", "pending_allocation", "warehouse_held", "received_good", "damaged", "transfer_out", "transfer_return"),
    "operations_analytics": ("operations_qty", "effective_invoiced", "booked", "on_hold", "remaining_requirement", "fulfilled"),
    "invoice_analytics": ("issued_count", "cancelled_count", "paid_count", "unpaid_count", "effective_invoiced", "invoice_value", "paid_value", "unpaid_value"),
}
DEFAULTS = {
    "inventory_analytics": ("available", "booked", "on_hold", "warehouse_held"),
    "procurement_analytics": ("effective_ordered", "supplier_confirmed", "ordered_not_dispatched", "dispatched_total"),
    "shipment_analytics": DOMAINS["shipment_analytics"],
    "warehouse_analytics": ("on_hand", "unallocated", "physically_placed", "warehouse_held"),
    "operations_analytics": ("operations_qty", "effective_invoiced", "booked", "on_hold", "remaining_requirement"),
    "invoice_analytics": ("paid_count", "unpaid_count", "cancelled_count"),
}
COMPOSITIONS = {
    "inventory_analytics": ({"available", "booked", "on_hold", "warehouse_held"}, {"sfda_pending", "sfda_cleared"}, {"expired", "near_expiry"}),
    "procurement_analytics": (),
    "shipment_analytics": (set(DOMAINS["shipment_analytics"]),),
    "warehouse_analytics": ({"unallocated", "physically_placed"}, {"pending_allocation", "physically_placed"}, {"received_good", "damaged"}),
    "operations_analytics": ({"effective_invoiced", "booked", "on_hold", "remaining_requirement"},),
    "invoice_analytics": ({"issued_count", "cancelled_count"}, {"paid_count", "unpaid_count", "cancelled_count"}, {"paid_value", "unpaid_value"}),
}


def options(user, key, perms=None):
    from .customization import financial_values_allowed
    if perms is None:
        from .services import _dashboard_permission_map
        perms = _dashboard_permission_map(user)
    warehouse_sources = {
        "on_hand": "inventory", "unallocated": "inventory", "physically_placed": "inventory",
        "pending_allocation": "inventory", "warehouse_held": "inventory",
        "received_good": "warehouse_receipt", "damaged": "warehouse_receipt",
        "transfer_out": "transfer_out", "transfer_return": "transfer_return",
    }
    return [dict(asdict(METRICS[k]), composition_groups=[i for i, group in enumerate(COMPOSITIONS[key]) if k in group])
            for k in DOMAINS.get(key, ())
            if (key != "warehouse_analytics" or perms.get(warehouse_sources[k], False))
            and (not METRICS[k].financial or financial_values_allowed(user, perms))]


def validate_selection(user, key, raw, chart, perms=None):
    allowed = {row["key"] for row in options(user, key, perms)}
    selected = [k for k in DEFAULTS[key] if k in allowed] if raw is None else raw
    if raw is None and not selected and key == "warehouse_analytics":
        # A receiver or transfer-only user still gets an authorized useful
        # default. Deliberately saved empty selections remain empty.
        selected = [k for k in DOMAINS[key] if k in allowed and METRICS[k].family == "movement"]
    if not isinstance(selected, list) or len(selected) > len(DOMAINS[key]) or any(not isinstance(k, str) or k not in allowed for k in selected):
        raise ValueError("Selected analytics parameters are invalid or outside your current permissions.")
    selected = [k for k in DOMAINS[key] if k in selected]
    if len({METRICS[k].unit for k in selected}) > 1:
        raise ValueError("Invoice counts, physical Quantity and SAR values use different units. Select one unit per chart.")
    if len({METRICS[k].family for k in selected}) > 1 and key == "warehouse_analytics":
        raise ValueError("Current physical balances and historical movement volumes are different measures. Select one group per chart.")
    if chart in {"DONUT", "PIE", "STACKED_BAR", "PERCENT_STACKED_BAR"} and len(selected) > 1:
        if not any(set(selected) <= group for group in COMPOSITIONS[key]):
            raise ValueError("These metrics overlap and cannot be summed into one total or percentage. Use a Bar chart for comparison.")
    if chart in {"LINE", "MULTI_LINE"} and any(not METRICS[k].time_series for k in selected):
        raise ValueError("These metrics describe current balances or states. Historical snapshots are not stored, so a historical line would be misleading. Use a Bar chart.")
    return selected


def stable_color(key):
    if key in METRICS:
        return METRICS[key].color
    import hashlib
    palette = ("#0d9488", "#3b82f6", "#d99a13", "#8b5cf6", "#06a6c8", "#e87924", "#e05261", "#64748b")
    return palette[int.from_bytes(hashlib.sha256(key.encode()).digest()[:4], "big") % len(palette)]
