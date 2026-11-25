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
    from .queries import operations_line_statement, tracking_remaining_qty_expression

    stmt = operations_line_statement({}, user=user).where(Line.operations_order_id.in_(ids)).with_only_columns(
        Line.operations_order_id.label("order_id"), Line.delivery_mode, Line.facility_name,
        Line.hospital, Line.area, Line.tender, Line.type.label("legacy_type"),
        POType.name.label("po_type"), Line.schedule_date, Line.line_type, Line.item_id,
        Line.is_cancelled, OperationsOrder.is_closed,
        tracking_remaining_qty_expression().label("remaining"),
        delivery_cost_operations_line_predicate().label("cost_only"),
    ).order_by(None)
    grouped = defaultdict(list)
    for row in db.session.execute(stmt).mappings():
        grouped[row["order_id"]].append(row)
    return {order_id: summarize_po_lines(grouped.get(order_id, ())) for order_id in ids}
