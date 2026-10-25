from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from flask import current_app
from sqlalchemy import asc, desc, distinct, false, func, or_, select
from sqlalchemy.orm import joinedload, with_expression

from app.extensions import db
from app.modules.items.models import Item
from app.modules.po_types.models import POType
from app.modules.operations.models import OperationsOrder, OperationsOrderLine
from app.modules.operations.tracking_quantities import (
    active_booked_qty_subquery,
    active_on_hold_qty_subquery,
)
from app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from app.modules.operations.sales_scope import apply_operations_scope


_ACTIVE_INVOICE_TOTALS = effective_invoiced_qty_subquery("operations_active_invoice_totals")
_ACTIVE_BOOKING_TOTALS = active_booked_qty_subquery("operations_active_booking_totals")
_ACTIVE_HOLD_TOTALS = active_on_hold_qty_subquery("operations_active_hold_totals")


def tracking_invoiced_qty_expression():
    return func.coalesce(_ACTIVE_INVOICE_TOTALS.c.invoiced_qty, 0)


def tracking_booked_qty_expression():
    return func.coalesce(_ACTIVE_BOOKING_TOTALS.c.booked_qty, 0)


def tracking_on_hold_qty_expression():
    return func.coalesce(_ACTIVE_HOLD_TOTALS.c.on_hold_qty, 0)


def tracking_remaining_qty_expression():
    # Final operational rule; deliberately not clamped so historical integrity
    # problems remain visible instead of being hidden as zero.
    return (
        func.coalesce(OperationsOrderLine.quantity, 0)
        - tracking_invoiced_qty_expression()
        - tracking_booked_qty_expression()
        - tracking_on_hold_qty_expression()
    )


def tracking_total_price_remaining_expression():
    return func.coalesce(OperationsOrderLine.price_w_vat, 0) * tracking_remaining_qty_expression()

SEARCH_FIELDS = (
    OperationsOrder.external_po_number,
    OperationsOrderLine.line_number,
    POType.name,
    OperationsOrderLine.item_code,
    OperationsOrderLine.product_description,
    Item.item_code,
    Item.nupco_code,
    Item.item_name,
    OperationsOrderLine.hospital,
    OperationsOrderLine.moh_code,
    OperationsOrderLine.hospital_code,
    OperationsOrderLine.hospital_internal_po,
    OperationsOrderLine.tender,
    OperationsOrderLine.supervisor,
    OperationsOrderLine.med_rep,
    OperationsOrderLine.remarks,
)


def system_update_date_expr():
    """Business-date expression for the system-maintained latest successful update."""
    timezone_name = current_app.config.get("APP_TIMEZONE", "Asia/Riyadh")
    return func.date(func.timezone(timezone_name, OperationsOrderLine.updated_at))


SORT_COLUMNS = {
    "id": OperationsOrderLine.id,
    "po_number": OperationsOrder.external_po_number,
    "line_number": OperationsOrderLine.line_number,
    "po_type": POType.name,
    "nupco_code": Item.nupco_code,
    "item_code": func.coalesce(Item.item_code, OperationsOrderLine.item_code),
    "product_description": func.coalesce(Item.item_name, OperationsOrderLine.product_description),
    "item_type": func.coalesce(Item.item_type, OperationsOrderLine.item_type),
    "area": OperationsOrderLine.area,
    "type": OperationsOrderLine.type,
    "hospital": OperationsOrderLine.hospital,
    "schedule_date": OperationsOrderLine.schedule_date,
    "price_wo_vat": OperationsOrderLine.price_wo_vat,
    "vat_rate": OperationsOrderLine.vat_rate,
    "price_w_vat": OperationsOrderLine.price_w_vat,
    "quantity": OperationsOrderLine.quantity,
    "invoiced_qty": tracking_invoiced_qty_expression(),
    "on_hold": tracking_on_hold_qty_expression(),
    "booked": tracking_booked_qty_expression(),
    "delivered": OperationsOrderLine.delivered,
    "remaining": tracking_remaining_qty_expression(),
    "total_price": OperationsOrderLine.price_w_vat * OperationsOrderLine.quantity,
    "total_price_on_hold": OperationsOrderLine.price_w_vat * tracking_on_hold_qty_expression(),
    "total_price_booked": OperationsOrderLine.price_w_vat * tracking_booked_qty_expression(),
    "total_price_delivered": OperationsOrderLine.price_w_vat * OperationsOrderLine.delivered,
    "total_price_remaining": tracking_total_price_remaining_expression(),
    "moh_code": OperationsOrderLine.moh_code,
    "hospital_code": OperationsOrderLine.hospital_code,
    "hospital_internal_po": OperationsOrderLine.hospital_internal_po,
    "tender": OperationsOrderLine.tender,
    "update_date": OperationsOrderLine.updated_at,
    "remarks": OperationsOrderLine.remarks,
    "supervisor": OperationsOrderLine.supervisor,
    "med_rep": OperationsOrderLine.med_rep,
}

FILTER_COLUMNS = {
    "item_type": func.coalesce(Item.item_type, OperationsOrderLine.item_type),
    "area": OperationsOrderLine.area,
    "type": OperationsOrderLine.type,
    "hospital": OperationsOrderLine.hospital,
    "supervisor": OperationsOrderLine.supervisor,
    "med_rep": OperationsOrderLine.med_rep,
}


def _column_filter_defs():
    # Expressions deliberately mirror the central Operations field registry. The
    # registry controls which UI control is rendered; this mapping controls the
    # exact PostgreSQL expression used before pagination.
    return {
        "id": (OperationsOrderLine.id, "int", "exact"),
        "po_number": (OperationsOrder.external_po_number, "text", "contains"),
        "line_number": (OperationsOrderLine.line_number, "text", "contains"),
        "po_type": (OperationsOrderLine.po_type_id, "int", "exact"),
        "nupco_code": (Item.nupco_code, "text", "contains"),
        "item_code": (func.coalesce(Item.item_code, OperationsOrderLine.item_code), "text", "contains"),
        "product_description": (func.coalesce(Item.item_name, OperationsOrderLine.product_description), "text", "contains"),
        "item_type": (func.coalesce(Item.item_type, OperationsOrderLine.item_type), "text", "contains"),
        "area": (OperationsOrderLine.area, "text", "contains"),
        "type": (OperationsOrderLine.type, "text", "contains"),
        "hospital": (OperationsOrderLine.hospital, "text", "contains"),
        "schedule_date": (OperationsOrderLine.schedule_date, "date", "exact"),
        "price_wo_vat": (OperationsOrderLine.price_wo_vat, "decimal", "exact"),
        "vat_rate": (OperationsOrderLine.vat_rate, "int", "exact"),
        "price_w_vat": (OperationsOrderLine.price_w_vat, "decimal", "exact"),
        "quantity": (OperationsOrderLine.quantity, "int", "exact"),
        "invoiced_qty": (tracking_invoiced_qty_expression(), "int", "exact"),
        "on_hold": (tracking_on_hold_qty_expression(), "int", "exact"),
        "booked": (tracking_booked_qty_expression(), "int", "exact"),
        "delivered": (OperationsOrderLine.delivered, "int", "exact"),
        "remaining": (tracking_remaining_qty_expression(), "int", "exact"),
        "total_price": (OperationsOrderLine.price_w_vat * OperationsOrderLine.quantity, "decimal", "exact"),
        "total_price_on_hold": (OperationsOrderLine.price_w_vat * tracking_on_hold_qty_expression(), "decimal", "exact"),
        "total_price_booked": (OperationsOrderLine.price_w_vat * tracking_booked_qty_expression(), "decimal", "exact"),
        "total_price_delivered": (OperationsOrderLine.price_w_vat * OperationsOrderLine.delivered, "decimal", "exact"),
        "total_price_remaining": (tracking_total_price_remaining_expression(), "decimal", "exact"),
        "moh_code": (OperationsOrderLine.moh_code, "text", "contains"),
        "hospital_code": (OperationsOrderLine.hospital_code, "text", "contains"),
        "hospital_internal_po": (OperationsOrderLine.hospital_internal_po, "text", "contains"),
        "tender": (OperationsOrderLine.tender, "text", "contains"),
        "update_date": (system_update_date_expr(), "date", "exact"),
        "remarks": (OperationsOrderLine.remarks, "text", "contains"),
        "supervisor": (OperationsOrderLine.supervisor, "text", "contains"),
        "med_rep": (OperationsOrderLine.med_rep, "text", "contains"),
    }


def _parsed_date(args, key: str):
    value = str(args.get(key, "") or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _apply_column_filters(stmt, args):
    for key, (column, value_type, mode) in _column_filter_defs().items():
        raw = str(args.get(f"cf_{key}", "") or "").strip()
        if not raw:
            continue
        if value_type == "text":
            stmt = stmt.where(column == raw if mode == "exact" else column.ilike(f"%{raw}%"))
            continue
        if value_type == "date":
            try:
                value = date.fromisoformat(raw)
            except ValueError:
                stmt = stmt.where(false())
            else:
                stmt = stmt.where(column == value)
            continue
        if key == "po_type":
            # Canonical BIGINT filter; reject forged/out-of-range values before SQL.
            if not (raw.isascii() and raw.isdigit() and len(raw) <= 19 and 0 < int(raw) <= 9223372036854775807):
                stmt = stmt.where(false())
            else:
                stmt = stmt.where(column == int(raw))
            continue
        if value_type == "int":
            try:
                value = int(raw.replace(",", ""))
            except ValueError:
                stmt = stmt.where(false())
            else:
                stmt = stmt.where(column == value)
            continue
        if value_type == "decimal":
            try:
                value = Decimal(raw.replace(",", ""))
                if not value.is_finite():
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                stmt = stmt.where(false())
            else:
                stmt = stmt.where(column == value)
    return stmt


def _apply_filters(stmt, args):
    stmt = stmt.where(OperationsOrderLine.is_active.is_(True))
    q = str(args.get("q", "") or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(*(column.ilike(pattern) for column in SEARCH_FIELDS)))
    for key, column in FILTER_COLUMNS.items():
        value = str(args.get(key, "") or "").strip()
        if value:
            stmt = stmt.where(column == value)

    type_filter = str(args.get("po_type_id", "") or "").strip()
    if type_filter == "none":
        stmt = stmt.where(OperationsOrderLine.po_type_id.is_(None))
    elif type_filter:
        stmt = stmt.where(OperationsOrderLine.po_type_id == int(type_filter)) if type_filter.isascii() and type_filter.isdigit() and len(type_filter) <= 19 and 0 < int(type_filter) <= 9223372036854775807 else stmt.where(false())
    schedule_from = _parsed_date(args, "schedule_from")
    schedule_to = _parsed_date(args, "schedule_to")
    update_from = _parsed_date(args, "update_from")
    update_to = _parsed_date(args, "update_to")
    update_expr = system_update_date_expr()
    if schedule_from:
        stmt = stmt.where(OperationsOrderLine.schedule_date >= schedule_from)
    if schedule_to:
        stmt = stmt.where(OperationsOrderLine.schedule_date <= schedule_to)
    if update_from:
        stmt = stmt.where(update_expr >= update_from)
    if update_to:
        stmt = stmt.where(update_expr <= update_to)
    return _apply_column_filters(stmt, args)


def operations_line_statement(args, *, user=None):
    stmt = (
        select(OperationsOrderLine)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
        .outerjoin(POType, POType.id == OperationsOrderLine.po_type_id)
        .outerjoin(_ACTIVE_INVOICE_TOTALS, _ACTIVE_INVOICE_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(_ACTIVE_BOOKING_TOTALS, _ACTIVE_BOOKING_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(_ACTIVE_HOLD_TOTALS, _ACTIVE_HOLD_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .options(
            joinedload(OperationsOrderLine.order),
            joinedload(OperationsOrderLine.item),
            joinedload(OperationsOrderLine.po_type),
            with_expression(OperationsOrderLine.tracking_invoiced_qty, tracking_invoiced_qty_expression()),
            with_expression(OperationsOrderLine.tracking_booked_qty, tracking_booked_qty_expression()),
            with_expression(OperationsOrderLine.tracking_on_hold_qty, tracking_on_hold_qty_expression()),
            with_expression(OperationsOrderLine.tracking_remaining_qty, tracking_remaining_qty_expression()),
            with_expression(OperationsOrderLine.tracking_total_price_remaining, tracking_total_price_remaining_expression()),
        )
    )
    stmt = _apply_filters(stmt, args)
    if user is not None:
        stmt = apply_operations_scope(stmt, user)
    sort_key = str(args.get("sort", "") or "").strip()
    sort_col = SORT_COLUMNS.get(sort_key)
    direction = str(args.get("dir", "desc") or "desc").lower()
    if sort_col is not None:
        stmt = stmt.order_by(asc(sort_col) if direction == "asc" else desc(sort_col), OperationsOrderLine.id.desc())
    else:
        stmt = stmt.order_by(OperationsOrderLine.created_at.desc(), OperationsOrderLine.id.desc())
    # Ensure query_expression values refresh even if the same Operations line was
    # already present in the request's identity map (for example after hold expiry).
    return stmt.execution_options(populate_existing=True)


def operations_export_statement(args, *, user=None):
    return operations_line_statement(args, user=user)


def operations_summary(args, *, user=None) -> dict:
    base = (
        select(
            func.count(distinct(OperationsOrderLine.operations_order_id)).label("po_count"),
            func.count(OperationsOrderLine.id).label("line_count"),
            func.coalesce(func.sum(OperationsOrderLine.quantity), 0).label("total_qty"),
            func.coalesce(func.sum(tracking_invoiced_qty_expression()), 0).label("invoiced_qty"),
            func.coalesce(func.sum(tracking_booked_qty_expression()), 0).label("booked_qty"),
            func.coalesce(func.sum(tracking_on_hold_qty_expression()), 0).label("on_hold_qty"),
            func.coalesce(func.sum(tracking_remaining_qty_expression()), 0).label("remaining_qty"),
        )
        .select_from(OperationsOrderLine)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
        .outerjoin(POType, POType.id == OperationsOrderLine.po_type_id)
        .outerjoin(_ACTIVE_INVOICE_TOTALS, _ACTIVE_INVOICE_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(_ACTIVE_BOOKING_TOTALS, _ACTIVE_BOOKING_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(_ACTIVE_HOLD_TOTALS, _ACTIVE_HOLD_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
    )
    base = _apply_filters(base, args)
    if user is not None:
        base = apply_operations_scope(base, user)
    row = db.session.execute(base).one()
    return {
        "po_count": int(row.po_count or 0),
        "line_count": int(row.line_count or 0),
        "total_qty": int(row.total_qty or 0),
        "invoiced_qty": int(row.invoiced_qty or 0),
        "booked_qty": int(row.booked_qty or 0),
        "on_hold_qty": int(row.on_hold_qty or 0),
        "remaining_qty": int(row.remaining_qty or 0),
    }


def filter_options(*, user=None) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for key, column in FILTER_COLUMNS.items():
        stmt = (
            select(distinct(column))
            .select_from(OperationsOrderLine)
            .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
        .outerjoin(POType, POType.id == OperationsOrderLine.po_type_id)
            .where(OperationsOrderLine.is_active.is_(True), column.is_not(None), func.btrim(column) != "")
            .order_by(column)
            .limit(150)
        )
        if user is not None:
            stmt = apply_operations_scope(stmt, user)
        values = db.session.execute(stmt).scalars().all()
        result[key] = [str(value) for value in values]
    return result
