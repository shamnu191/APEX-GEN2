"""Parameter selection for existing chart services without changing their queries."""
import re

from .metric_registry import stable_color

SERIES_FIELDS = ("primary", "secondary", "tertiary", "quaternary", "quinary") + tuple(f"series_{i}" for i in range(5, 32))
ALIASES = {
    "available": "available", "available_qty": "available", "booked": "booked", "booked_qty": "booked",
    "on_hold": "on_hold", "on_hold_qty": "on_hold", "invoiced": "effective_invoiced", "invoice_qty": "effective_invoiced",
    "due": "remaining_requirement", "on_hand": "on_hand", "on_hand_qty": "on_hand", "active": "issued_count",
    "cancelled": "cancelled_count", "paid": "paid_count", "unpaid": "unpaid_count",
    "good": "received_good", "damage": "damaged", "expired": "expired", "near_expiry": "near_expiry",
    "transfer_out_qty": "transfer_out", "transfer_return_qty": "transfer_return",
    "invoiced_qty": "effective_invoiced", "ordered_qty": "operations_qty", "due_qty": "remaining_requirement",
    "open_requirement": "remaining_requirement", "available_stock": "available", "good_received_qty": "received_good",
    "potential_utilization": "potential_utilization", "potentially_utilizable": "potential_utilization",
    "expiry_risk": "expiry_risk", "at_risk_excess": "expiry_risk",
}
POINT_METRICS = {"po_quantity_status", "invoice_business_summary", "invoice_paid_distribution", "receipt_quality_distribution", "expiry_watch_summary", "expiry_utilization_risk"}


def _key(widget_key, label):
    slug = re.sub(r"[^a-z0-9]+", "_", str(label).lower()).strip("_")
    if slug == "ordered_qty" and widget_key in {"po_trend", "top_ordered_items"}:
        return "effective_ordered"
    return ALIASES.get(slug, f"{widget_key}:{slug}")


class ChartCompositionError(ValueError):
    """The selected values cannot form a valid part-to-whole chart."""


def apply_legacy_selection(spec, data):
    if data.get("kind") != "chart":
        return data
    data = dict(data)
    labels = list(data.get("series_labels") or ["Quantity"])
    original = list(data.get("points") or [])
    point_mode = spec["widget_key"] in POINT_METRICS and len(labels) == 1
    metric_labels = [p["label"] for p in original] if point_mode else labels
    metric_keys = [_key(spec["widget_key"], label) for label in metric_labels]
    def groups(key):
        if spec["widget_key"] == "invoice_business_summary":
            return [i for i, group in enumerate(({"issued_count", "cancelled_count"}, {"paid_count", "unpaid_count", "cancelled_count"})) if key in group]
        if spec["widget_key"] in {"po_quantity_status", "invoice_paid_distribution", "receipt_quality_distribution", "expiry_watch_summary", "expiry_utilization_risk", "movement_trend", "transfer_activity_trend"}:
            return [0]
        return []
    options = [{"key": key, "label": label, "color": stable_color(key), "unit": data.get("unit") or "Value",
                "family": "existing", "composition_groups": groups(key)}
               for key, label in zip(metric_keys, metric_labels)]
    requested = (spec.get("config") or {}).get("selected_metrics")
    selected = metric_keys if requested is None else requested
    if any(key not in metric_keys for key in selected):
        raise ValueError("A selected analytics parameter is not supported by this widget. Review its configuration.")
    chosen = [i for i, key in enumerate(metric_keys) if key in selected]
    chart_type = spec.get("chart_type") or "BAR"
    composition = chart_type in {"DONUT", "PIE", "STACKED_BAR", "PERCENT_STACKED_BAR"}
    if spec["widget_key"] == "invoice_business_summary" and composition and "issued_count" in selected and ({"paid_count", "unpaid_count"} & set(selected)):
        raise ChartCompositionError("Issued invoices include Paid and Unpaid invoices. Use Bar to compare these overlapping metrics, or select Paid, Unpaid and Cancelled for a donut.")
    if composition and len(chosen) > 1 and not any(all(group in groups(metric_keys[i]) for i in chosen) for group in groups(metric_keys[chosen[0]])):
        raise ChartCompositionError("These metrics are comparisons rather than a verified part-to-whole total. Use Bar to compare them.")
    negative = any(float(original[i].get("primary") or 0) < 0 for i in chosen) if point_mode else any(float(point.get(SERIES_FIELDS[i]) or 0) < 0 for point in original for i in chosen)
    if composition and negative:
        raise ChartCompositionError("Negative balances cannot form a part-to-whole chart. Use Bar to inspect the discrepancy.")
    if point_mode:
        data["points"] = [{**original[i], "metric_key": metric_keys[i], "color": options[i]["color"]} for i in chosen]
        data["series_keys"] = ["quantity"]
        data["series_colors"] = [stable_color("quantity")]
    else:
        data["series_labels"] = [labels[i] for i in chosen]
        data["series_keys"] = [metric_keys[i] for i in chosen]
        data["series_colors"] = [options[i]["color"] for i in chosen]
        data["points"] = [] if not chosen else [
            {**{key: value for key, value in point.items() if key not in SERIES_FIELDS and not key.endswith("height")},
             "label": point.get("label", ""), **{SERIES_FIELDS[target]: point.get(SERIES_FIELDS[source], 0) for target, source in enumerate(chosen)},
             "color": stable_color(str(point.get("metric_key") or point.get("label") or metric_keys[chosen[0]]))}
            for point in original]
        if chart_type in {"DONUT", "PIE"} and len(chosen) > 1:
            raise ChartCompositionError("This chart has multiple comparison series. Use Bar; they are not a verified composition for a donut.")
    data["metric_options"] = options
    data["selected_metrics"] = [metric_keys[i] for i in chosen]
    if not chosen:
        data["empty_state"] = "No analytics parameters selected. Open Configure to choose metrics."
    return data
