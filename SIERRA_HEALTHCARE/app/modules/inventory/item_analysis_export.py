"""Item Analysis row scope and optional column scope; no quantity calculations.

Authorization is still enforced by the route and the canonical statement(user).
Only temporary browser filters are discarded for Full Data, never permission
predicates or the user's Operations scope.
"""
from SIERRA_HEALTHCARE.app.modules.inventory.procurement_cycle import CYCLE_COLUMNS

ROW_FILTER_KEYS = ("q", "warehouse_id", "supplier_id", "item_type_id",
                   "item_status", "stock_status", "requirement_status")


def export_arguments(args, *, procurement_visible: bool):
    scope = str(args.get("export_scope") or "filtered").strip().lower()
    if scope not in {"full", "filtered"}:
        raise ValueError("Choose Full Data or Filtered Data for Item Analysis export.")
    values = {key: args.get(key) for key in ("sort", "direction") if args.get(key)}
    if scope == "filtered":
        values.update({key: args.get(key) for key in ROW_FILTER_KEYS if args.get(key)})
        values["cycle"] = (args.get("cycle") or "") if procurement_visible else ""
    else:
        values["cycle"] = ",".join(key for key, _, _ in CYCLE_COLUMNS) if procurement_visible else ""
    return scope, values


def applied_item_filters(filters):
    """Never describe a column selection, sort, or metric as a row filter."""
    names = (("search", "Item Search"), ("item_status", "Item Status"),
             ("stock_status", "Stock Status"), ("requirement_status", "Requirement Status"),
             ("warehouse_id", "Warehouse ID (stock scope)"), ("supplier_id", "Supplier ID"),
             ("item_type_id", "Item Type ID"))
    return {label: value for key, label in names if (value := filters.get(key)) not in (None, "")}
