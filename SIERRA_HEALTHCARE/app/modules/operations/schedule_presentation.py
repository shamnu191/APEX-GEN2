"""0162 read-only Delivery Schedule / Sales PO presentation helpers."""
from __future__ import annotations

def area_summary(values):
    values = list(values)
    areas = sorted({str(value).strip() for value in values if str(value or "").strip()})
    missing = any(not str(value or "").strip() for value in values)
    if len(areas) > 1:
        return "Multiple Areas"
    if not areas:
        return "Not specified"
    return areas[0] + (" · Some line areas not specified" if missing else "")

def queue_order(value):
    return "oldest" if value == "oldest" else "newest"

def page_size(state):
    # Retain the prior 50-row ordinary register and 10-row Home drilldown limits.
    return 10 if state.get("home") == "1" else 50
