"""Read-only Sales PO metadata shared by real cards and selected PO previews.

Queue membership/counts still come from the filtered Sales Orders query. Header
metadata comes from every *authorized active* line of those same canonical POs,
so a search cannot randomly change a PO's delivery mode or effective schedule.
No stock, quantity, date or classification is written by this presenter.
"""
from __future__ import annotations

from collections import defaultdict

from .schedule_presentation import area_summary


def _text(value):
    return str(value).strip() if value is not None else ""


def _classification(rows, key, plural):
    values = sorted({_text(row.get(key)) for row in rows if _text(row.get(key))}, key=lambda value: (value.casefold(), value))
    missing = any(not _text(row.get(key)) for row in rows)
    display = values[0] if len(values) == 1 else plural if values else "—"
    # Keep one value compact; expose missing assignments and all actual values
    # in the same tooltip used by the actual cards and their live preview.
    hint = "; ".join(values) or "Not assigned"
    if missing and values:
        hint += "; some lines are not assigned"
    return display, hint


def _date_label(value):
    return value.strftime("%d %b %Y")


def summarize_po_lines(rows):
    """Summarize already scoped canonical line projections without more queries.

    ``remaining`` must be the existing tracking_remaining_qty_expression result,
    never the stored historical ``remaining`` cache. Dates are not constrained
    to today: overdue outstanding requirements remain the first applicable date.
    """
    rows = [dict(row) for row in rows]
    result = {}
    titles = {}
    for key, plural in (
        ("delivery_mode", "Multiple delivery modes"),
        ("facility_name", "Multiple facilities"),
        ("facility_type", "Multiple facility types"),
        ("hospital", "Multiple destinations"),
        ("tender", "Multiple tenders"),
    ):
        result[key + "_summary"], titles[key] = _classification(rows, key, plural)
    # Preserve the existing PO Type legacy compatibility display. It never
    # supplies Delivery Mode, which reads only its dedicated canonical field.
    canonical_types = any(_text(row.get("po_type")) for row in rows)
    type_rows = [dict(po_type=row.get("po_type") if canonical_types else row.get("legacy_type")) for row in rows]
    result["po_type_summary"], titles["po_type"] = _classification(type_rows, "po_type", "Multiple PO types")
    result["area_summary"] = area_summary(row.get("area") for row in rows)
    _, titles["area"] = _classification(rows, "area", "Multiple Areas")

    applicable = [row for row in rows if row.get("line_type") == "NORMAL"
                  and row.get("item_id") is not None and not row.get("cost_only")
                  and not row.get("is_cancelled")]
    outstanding = [row for row in applicable if not row.get("is_closed") and (row.get("remaining") or 0) > 0]
    dated = sorted({row["schedule_date"] for row in applicable if row.get("schedule_date") is not None})
    eligible = outstanding if outstanding else applicable
    eligible_dates = sorted({row["schedule_date"] for row in eligible if row.get("schedule_date") is not None})
    effective = eligible_dates[0] if eligible_dates else None
    result["schedule_date"] = effective
    result["schedule_date_count"] = len(dated)
    result["schedule_scope"] = "outstanding" if outstanding else "historical"
    label = _date_label(effective) if effective else "—"
    if effective and len(dated) > 1:
        label += f" (+{len(dated) - 1} dates)"
    if outstanding:
        hint = "Earliest outstanding line Schedule Date." if effective else "Outstanding lines have no assigned Schedule Date."
    else:
        hint = "No outstanding lines; earliest recorded applicable line Schedule Date." if effective else "No applicable line Schedule Date assigned."
    if dated:
        hint += " Line dates: " + ", ".join(_date_label(value) for value in dated[:8])
        if len(dated) > 8:
            hint += f"; {len(dated) - 8} more dates"
        hint += ". Open Item Lines for each line's full details."
    if eligible and any(row.get("schedule_date") is None for row in eligible):
        hint += " Some applicable lines have no assigned Schedule Date."
    result["schedule_date_label"] = label
    result["schedule_date_hint"] = hint
    titles["schedule_date"] = hint
    result["card_titles"] = titles
    return result


def metadata_for_orders(order_ids, user):
    """Load metadata for the current queue page/selected PO in one scoped query."""
    ids = tuple(set(order_ids))
    if not ids:
        return {}
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_operations_line_predicate
    from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
    from .models import OperationsOrder, OperationsOrderLine as Line
    from .queries import operations_line_statement, tracking_remaining_qty_expression, tracking_invoiced_qty_expression, total_financial_value_expression
    from SIERRA_HEALTHCARE.app.modules.facility_types.models import FacilityType

    from sqlalchemy import literal
    from .sales_scope import scope_for_user
    financial_visible = not scope_for_user(user).restricted
    stmt = operations_line_statement({}, user=user).where(Line.operations_order_id.in_(ids)).outerjoin(FacilityType, FacilityType.id == Line.facility_type_id).with_only_columns(
        Line.operations_order_id.label("order_id"), Line.delivery_mode, Line.facility_name,
        Line.hospital, Line.area, Line.tender, Line.type.label("legacy_type"),
        FacilityType.name.label("facility_type"), Line.quantity,
        tracking_invoiced_qty_expression().label("invoiced_qty"),
        (total_financial_value_expression() if financial_visible else literal(None)).label("po_value"),
        POType.name.label("po_type"), Line.schedule_date, Line.line_type, Line.item_id,
        Line.is_cancelled, OperationsOrder.is_closed,
        tracking_remaining_qty_expression().label("remaining"),
        delivery_cost_operations_line_predicate().label("cost_only"),
    ).order_by(None)
    grouped = defaultdict(list)
    all_rows = [dict(row) for row in db.session.execute(stmt).mappings()]
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement, stock_coverage
    quantities = {row.item_id: row.available_qty for row in db.session.execute(available_by_item_statement({r["item_id"] for r in all_rows if r["item_id"] is not None}))}
    for row in all_rows:
        row["stock_status"] = ("Cancelled" if row["is_cancelled"] else "Closed" if row["is_closed"] else
            stock_coverage(quantities.get(row["item_id"], 0), row["remaining"], stock_required=bool(row["item_id"] and row["line_type"] == "NORMAL" and not row["cost_only"])).label)
        grouped[row["order_id"]].append(row)
    result = {}
    for order_id in ids:
        rows = grouped.get(order_id, ())
        metadata = summarize_po_lines(rows)
        stock, hint = _classification(rows, "stock_status", "Multiple stock statuses")
        metadata["card_titles"]["stock_availability"] = hint
        values = {"po_type": metadata["po_type_summary"], "delivery_mode": metadata["delivery_mode_summary"],
            "facility_name": metadata["facility_name_summary"], "facility_type": metadata["facility_type_summary"],
            "hospital": metadata["hospital_summary"], "area": metadata["area_summary"], "tender": metadata["tender_summary"],
            "schedule_date": metadata["schedule_date_label"], "stock_availability": stock,
            "item_count": str(len(rows)) + (" line" if len(rows) == 1 else " lines"),
            "ordered_qty": str(sum(r["quantity"] or 0 for r in rows)),
            "invoiced_qty": str(sum(r["invoiced_qty"] or 0 for r in rows)),
            "remaining_qty": str(sum(r["remaining"] or 0 for r in rows))}
        if financial_visible:
            priced = [r["po_value"] for r in rows if r["po_value"] is not None]
            values["po_value"] = str(sum(priced)) if priced else None
        metadata["card_values"] = values
        result[order_id] = metadata
    return result
