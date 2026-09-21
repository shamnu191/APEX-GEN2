from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from flask import current_app
from sqlalchemy import asc, desc, distinct, false, func, or_, select
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.modules.items.models import Item
from app.modules.operations.models import OperationsOrder, OperationsOrderLine
from app.modules.operations.booking_quantities import canonical_remaining_expression
from app.modules.operations.sales_scope import apply_operations_scope

SEARCH_FIELDS = (
    OperationsOrder.external_po_number,
    OperationsOrderLine.line_number,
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
    "on_hold": OperationsOrderLine.on_hold,
    "booked": OperationsOrderLine.booked,
    "delivered": OperationsOrderLine.delivered,
    "remaining": canonical_remaining_expression(),
    "total_price": OperationsOrderLine.price_w_vat * OperationsOrderLine.quantity,
    "total_price_on_hold": OperationsOrderLine.price_w_vat * OperationsOrderLine.on_hold,
    "total_price_booked": OperationsOrderLine.price_w_vat * OperationsOrderLine.booked,
    "total_price_delivered": OperationsOrderLine.price_w_vat * OperationsOrderLine.delivered,
    "total_price_remaining": OperationsOrderLine.price_w_vat * canonical_remaining_expression(),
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
        "on_hold": (OperationsOrderLine.on_hold, "int", "exact"),
        "booked": (OperationsOrderLine.booked, "int", "exact"),
        "delivered": (OperationsOrderLine.delivered, "int", "exact"),
        "remaining": (canonical_remaining_expression(), "int", "exact"),
        "total_price": (OperationsOrderLine.price_w_vat * OperationsOrderLine.quantity, "decimal", "exact"),
        "total_price_on_hold": (OperationsOrderLine.price_w_vat * OperationsOrderLine.on_hold, "decimal", "exact"),
        "total_price_booked": (OperationsOrderLine.price_w_vat * OperationsOrderLine.booked, "decimal", "exact"),
        "total_price_delivered": (OperationsOrderLine.price_w_vat * OperationsOrderLine.delivered, "decimal", "exact"),
        "total_price_remaining": (OperationsOrderLine.price_w_vat * canonical_remaining_expression(), "decimal", "exact"),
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
        .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item))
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
    return stmt


def operations_export_statement(args, *, user=None):
    return operations_line_statement(args, user=user)


def operations_summary(args, *, user=None) -> dict:
    base = (
        select(
            func.count(distinct(OperationsOrderLine.operations_order_id)).label("po_count"),
            func.count(OperationsOrderLine.id).label("line_count"),
            func.coalesce(func.sum(OperationsOrderLine.quantity), 0).label("total_qty"),
            func.coalesce(func.sum(canonical_remaining_expression()), 0).label("remaining_qty"),
        )
        .select_from(OperationsOrderLine)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
    )
    base = _apply_filters(base, args)
    if user is not None:
        base = apply_operations_scope(base, user)
    row = db.session.execute(base).one()
    return {
        "po_count": int(row.po_count or 0),
        "line_count": int(row.line_count or 0),
        "total_qty": int(row.total_qty or 0),
        "remaining_qty": int(row.remaining_qty or 0),
    }


def filter_options(*, user=None) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for key, column in FILTER_COLUMNS.items():
        stmt = (
            select(distinct(column))
            .select_from(OperationsOrderLine)
            .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
            .where(OperationsOrderLine.is_active.is_(True), column.is_not(None), func.btrim(column) != "")
            .order_by(column)
            .limit(150)
        )
        if user is not None:
            stmt = apply_operations_scope(stmt, user)
        values = db.session.execute(stmt).scalars().all()
        result[key] = [str(value) for value in values]
    return result
