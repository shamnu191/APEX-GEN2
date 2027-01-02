from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from datetime import date
from decimal import Decimal, InvalidOperation

from flask import current_app
from sqlalchemy import asc, case, desc, distinct, false, func, or_, select
from sqlalchemy.orm import joinedload, with_expression

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine, OperationsBooking
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import (
    remaining_qty_expression,
    active_booked_qty_subquery,
    active_on_hold_qty_subquery,
)
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope


from .fulfillment_aggregates import effective_doe_qty_subquery

_ACTIVE_DOE_TOTALS = effective_doe_qty_subquery("operations_active_doe_totals")
_ACTIVE_INVOICE_TOTALS = effective_invoiced_qty_subquery("operations_active_invoice_totals")
_ACTIVE_BOOKING_TOTALS = active_booked_qty_subquery("operations_active_booking_totals")
_ACTIVE_HOLD_TOTALS = active_on_hold_qty_subquery("operations_active_hold_totals")


def tracking_invoiced_qty_expression():
    return func.coalesce(_ACTIVE_INVOICE_TOTALS.c.invoiced_qty, 0)


def tracking_booked_qty_expression():
    return func.coalesce(_ACTIVE_BOOKING_TOTALS.c.booked_qty, 0)


def tracking_on_hold_qty_expression():
    return func.coalesce(_ACTIVE_HOLD_TOTALS.c.on_hold_qty, 0)


def tracking_doe_qty_expression():
    return func.coalesce(_ACTIVE_DOE_TOTALS.c.doe_qty, 0)


def tracking_remaining_qty_expression():
    return remaining_qty_expression(invoiced=tracking_invoiced_qty_expression(), historical_invoiced=_ACTIVE_INVOICE_TOTALS.c.historical_invoiced_qty,
        booked=tracking_booked_qty_expression(), held=tracking_on_hold_qty_expression(),
        doe=tracking_doe_qty_expression())


def tracking_total_price_remaining_expression():
    return func.coalesce(OperationsOrderLine.price_w_vat, 0) * tracking_remaining_qty_expression()

def total_financial_value_expression():
    """Signed Sales Orders value, not an invoice/payment metric."""
    return case((OperationsOrderLine.line_type == "PENALTY", OperationsOrderLine.adjustment_value),
                else_=OperationsOrderLine.price_w_vat * OperationsOrderLine.quantity)

SEARCH_FIELDS = (
    OperationsOrderLine.line_type,
    OperationsOrderLine.adjustment_description,
    OperationsOrder.external_po_number,
    OperationsOrderLine.line_number,
    POType.name,
    OperationsOrderLine.item_code,
    OperationsOrderLine.product_description,
    Item.item_code,
    Item.nupco_code,
    Item.nupco_shared_code,
    Item.item_name,
    OperationsOrderLine.hospital,
    OperationsOrderLine.delivery_location,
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
    "line_status": OperationsOrderLine.is_cancelled,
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
    "delivery_location": OperationsOrderLine.delivery_location,
    "schedule_date": OperationsOrderLine.schedule_date,
    "price_wo_vat": OperationsOrderLine.price_wo_vat,
    "vat_rate": OperationsOrderLine.vat_rate,
    "line_type": OperationsOrderLine.line_type,
    "price_w_vat": OperationsOrderLine.price_w_vat,
    "quantity": OperationsOrderLine.quantity,
    "invoiced_qty": tracking_invoiced_qty_expression(),
    "on_hold": tracking_on_hold_qty_expression(),
    "booked": tracking_booked_qty_expression(),
    "delivered": OperationsOrderLine.delivered,
    "remaining": tracking_remaining_qty_expression(),
    "total_price": total_financial_value_expression(),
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
    "facility_name": func.nullif(func.btrim(OperationsOrderLine.facility_name), ''),
    "line_type": OperationsOrderLine.line_type,
    "item_type": func.coalesce(Item.item_type, OperationsOrderLine.item_type),
    "area": OperationsOrderLine.area,
    "type": OperationsOrderLine.type,
    "hospital": OperationsOrderLine.hospital,
    "delivery_location": OperationsOrderLine.delivery_location,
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
        "po_status": (OperationsOrder.po_status, "text", "exact"),
        "line_status": (case((OperationsOrderLine.is_cancelled.is_(True), "Cancelled"), else_="Active"), "text", "exact"),
        "line_number": (OperationsOrderLine.line_number, "text", "contains"),
        "po_type": (OperationsOrderLine.po_type_id, "int", "exact"),
        "nupco_code": (Item.nupco_code, "text", "contains"),
        "item_code": (func.coalesce(Item.item_code, OperationsOrderLine.item_code), "text", "contains"),
        "product_description": (func.coalesce(Item.item_name, OperationsOrderLine.product_description), "text", "contains"),
        "item_type": (func.coalesce(Item.item_type, OperationsOrderLine.item_type), "text", "contains"),
        "area": (OperationsOrderLine.area, "text", "contains"),
        "type": (OperationsOrderLine.type, "text", "contains"),
        "hospital": (OperationsOrderLine.hospital, "text", "contains"),
        "delivery_location": (OperationsOrderLine.delivery_location, "text", "contains"),
        "schedule_date": (OperationsOrderLine.schedule_date, "date", "exact"),
        "price_wo_vat": (OperationsOrderLine.price_wo_vat, "decimal", "exact"),
        "vat_rate": (OperationsOrderLine.vat_rate, "int", "exact"),
        "line_type": (OperationsOrderLine.line_type, "text", "exact"),
        "price_w_vat": (OperationsOrderLine.price_w_vat, "decimal", "exact"),
        "quantity": (OperationsOrderLine.quantity, "int", "exact"),
        "invoiced_qty": (tracking_invoiced_qty_expression(), "int", "exact"),
        "on_hold": (tracking_on_hold_qty_expression(), "int", "exact"),
        "booked": (tracking_booked_qty_expression(), "int", "exact"),
        "delivered": (OperationsOrderLine.delivered, "int", "exact"),
        "remaining": (tracking_remaining_qty_expression(), "int", "exact"),
        "total_price": (total_financial_value_expression(), "decimal", "exact"),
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
        if key == "po_type" and raw == "none":
            stmt = stmt.where(column.is_(None))
            continue
        if key == "po_type" and raw == "multiple":
            stmt = stmt.where(multiple_po_predicate())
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


def multiple_po_predicate():
    """Derived parent membership; never join child counts into register rows."""
    from sqlalchemy.orm import aliased
    line = aliased(OperationsOrderLine, name="mixed_po_type_lines")
    parents = select(line.operations_order_id).where(line.is_active.is_(True),
        line.line_type == "NORMAL", line.item_id.is_not(None))\
        .group_by(line.operations_order_id).having(func.count(func.distinct(line.po_type_id)) > 1)
    return OperationsOrder.id.in_(parents)


def _apply_filters(stmt, args):
    stmt = stmt.where(OperationsOrderLine.is_active.is_(True))
    status = str(args.get('po_status') or '').strip().title()
    if status in ('Active', 'Inactive'):
        stmt = stmt.where(OperationsOrder.po_status == status)
    elif status and status != 'All':
        stmt = stmt.where(false())
    line_status = str(args.get("line_status") or "").strip().title()
    if line_status in ("Active", "Cancelled"):
        stmt = stmt.where(OperationsOrderLine.is_cancelled.is_(line_status == "Cancelled"))
    elif line_status and line_status != "All":
        stmt = stmt.where(false())
    if args.get("home_filter") == "open":
        stmt = stmt.where(tracking_remaining_qty_expression() > 0, OperationsOrder.is_closed.is_(False), OperationsOrder.po_status == 'Active', OperationsOrderLine.is_cancelled.is_(False))
    q = str(args.get("q", "") or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(*(column.ilike(pattern) for column in SEARCH_FIELDS)))
    from SIERRA_HEALTHCARE.app.core.register_choices import FIELDS, selections
    for key, column in FILTER_COLUMNS.items():
        if key in FIELDS:
            values = selections(args, key)
            if values:
                stmt = stmt.where(func.btrim(column).in_(values))
            continue
        value = str(args.get(key, "") or "").strip()
        if value:
            stmt = stmt.where(column == value)

    type_filter = str(args.get("po_type_id", "") or "").strip()
    if type_filter == "none":
        stmt = stmt.where(OperationsOrderLine.po_type_id.is_(None))
    elif type_filter == "multiple":
        stmt = stmt.where(multiple_po_predicate())
    elif type_filter:
        stmt = stmt.where(OperationsOrderLine.po_type_id == int(type_filter)) if type_filter.isascii() and type_filter.isdigit() and len(type_filter) <= 19 and 0 < int(type_filter) <= 9223372036854775807 else stmt.where(false())
    asn_filter = str(args.get("marketplace_asn_po", "") or "").strip().lower()
    if asn_filter in {"yes", "no"}:
        from ..invoices.destination import destination_sql
        from ..invoices.line_workflows import canonical_source_operation_expr
        place=destination_sql()
        stmt = stmt.where(canonical_source_operation_expr()=='marketplace',
                          place=='nupco' if asn_filter=='yes' else place.in_(('other','hospital')))
    elif asn_filter:
        stmt = stmt.where(false())
    from .date_ranges import date_window
    schedule_from,schedule_to=date_window(args,"schedule","Schedule Date")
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
    from .date_ranges import date_window
    delivery_from,delivery_to=date_window(args,"delivery","Delivery Date")
    if delivery_from or delivery_to:
        deliveries=select(1).where(OperationsBooking.operations_entry_id==OperationsOrderLine.id,OperationsBooking.status!="CANCELLED")
        if delivery_from:deliveries=deliveries.where(OperationsBooking.delivery_date>=delivery_from)
        if delivery_to:deliveries=deliveries.where(OperationsBooking.delivery_date<=delivery_to)
        stmt=stmt.where(deliveries.correlate(OperationsOrderLine).exists())
    return _apply_column_filters(stmt, args)


def operations_line_statement(args, *, user=None):
    # Normal pages fetch canonical inventory once for the visible item IDs.
    # Only status-filter/sort requests require a grouped SQL join before paging.
    stock_needed=bool(args.get("cf_stock_availability_qty") or args.get("sort")=="stock_availability_qty")
    stmt = (
        select(OperationsOrderLine)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
        .outerjoin(POType, POType.id == OperationsOrderLine.po_type_id)
        .outerjoin(_ACTIVE_INVOICE_TOTALS, _ACTIVE_INVOICE_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(_ACTIVE_BOOKING_TOTALS, _ACTIVE_BOOKING_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(_ACTIVE_HOLD_TOTALS, _ACTIVE_HOLD_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(_ACTIVE_DOE_TOTALS, _ACTIVE_DOE_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
        .options(
            joinedload(OperationsOrderLine.order),
            joinedload(OperationsOrderLine.item),
            joinedload(OperationsOrderLine.po_type),
            joinedload(OperationsOrderLine.facility_type),
            with_expression(OperationsOrderLine.tracking_invoiced_qty, tracking_invoiced_qty_expression()),
            with_expression(OperationsOrderLine.tracking_historical_invoiced_qty, _ACTIVE_INVOICE_TOTALS.c.historical_invoiced_qty),
            with_expression(OperationsOrderLine.tracking_doe_qty, tracking_doe_qty_expression()),
            with_expression(OperationsOrderLine.tracking_booked_qty, tracking_booked_qty_expression()),
            with_expression(OperationsOrderLine.tracking_on_hold_qty, tracking_on_hold_qty_expression()),
            with_expression(OperationsOrderLine.tracking_remaining_qty, tracking_remaining_qty_expression()),
            with_expression(OperationsOrderLine.tracking_total_price_remaining, tracking_total_price_remaining_expression()),
        )
    )
    stmt = _apply_filters(stmt, args)
    stock_qty=None
    if stock_needed:
        stmt,stock_qty=_join_authorized_stock(stmt,args,user,"shared_stock")
        stmt=_stock_filter(stmt,args,stock_qty)
    if user is not None:
        stmt = apply_operations_scope(stmt, user)
    sort_key = str(args.get("sort", "") or "").strip()
    sort_col = _stock_status_expression(stock_qty) if sort_key == "stock_availability_qty" else SORT_COLUMNS.get(sort_key)
    direction = str(args.get("dir", "desc") or "desc").lower()
    if sort_key == "line_number":
        from SIERRA_HEALTHCARE.app.modules.operations.line_ordering import po_line_ordering
        stmt = stmt.order_by(*po_line_ordering(descending=direction != "asc"))
    elif sort_col is not None:
        stmt = stmt.order_by(asc(sort_col) if direction == "asc" else desc(sort_col), OperationsOrderLine.id.desc())
    else:
        stmt = stmt.order_by(OperationsOrderLine.created_at.desc(), OperationsOrderLine.id.desc())
    # Ensure query_expression values refresh even if the same Operations line was
    # already present in the request's identity map (for example after hold expiry).
    return action_destination((stmt.execution_options(populate_existing=True)), 'operations_line', OperationsOrderLine.id, user=user)


def operations_export_statement(args, *, user=None):
    return operations_line_statement(args, user=user)


def _stock_status_expression(stock_qty):
    remaining = tracking_remaining_qty_expression()
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_operations_line_predicate
    return case((OperationsOrderLine.is_cancelled.is_(True), "CANCELLED"), (OperationsOrder.is_closed.is_(True), "CLOSED"), (or_(remaining <= 0, OperationsOrderLine.line_type != "NORMAL", OperationsOrderLine.item_id.is_(None), delivery_cost_operations_line_predicate()), "FULFILLED"), (stock_qty >= remaining, "FULL"),
                (stock_qty * 4 >= remaining, "PARTIAL"), (stock_qty > 0, "INSUFFICIENT"), else_="NONE")

def _join_authorized_stock(stmt,args,user,name):
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
    # Scope the aggregate to authorized filtered Item IDs, not the entire master.
    ids=select(OperationsOrderLine.item_id).join(OperationsOrder,OperationsOrder.id==OperationsOrderLine.operations_order_id).outerjoin(Item,Item.id==OperationsOrderLine.item_id).outerjoin(POType,POType.id==OperationsOrderLine.po_type_id).outerjoin(_ACTIVE_INVOICE_TOTALS,_ACTIVE_INVOICE_TOTALS.c.operations_order_line_id==OperationsOrderLine.id).outerjoin(_ACTIVE_BOOKING_TOTALS,_ACTIVE_BOOKING_TOTALS.c.operations_order_line_id==OperationsOrderLine.id).outerjoin(_ACTIVE_HOLD_TOTALS,_ACTIVE_HOLD_TOTALS.c.operations_order_line_id==OperationsOrderLine.id).outerjoin(_ACTIVE_DOE_TOTALS,_ACTIVE_DOE_TOTALS.c.operations_order_line_id==OperationsOrderLine.id)
    ids=_apply_filters(ids,args)
    if user is not None:ids=apply_operations_scope(ids,user)
    stock=available_by_item_statement(user=user,item_id_query=ids.distinct()).subquery(name)
    return stmt.outerjoin(stock,stock.c.item_id==OperationsOrderLine.item_id),func.coalesce(stock.c.available_qty,0)

def _stock_filter(stmt,args,stock_qty):
    raw=str(args.get("cf_stock_availability_qty") or "").strip()
    aliases={"Available":"FULL", "Partially Available":"PARTIAL", "—":"NONE",
             "Insufficient Stock":"INSUFFICIENT", "Not Available":"NONE", "Stock Unavailable":"NONE",
             "Fulfilled / No Open Requirement":"FULFILLED"}
    if raw:
        value=aliases.get(raw,raw.upper())
        if value not in {"FULL","PARTIAL","NONE","INSUFFICIENT","FULFILLED","CLOSED","CANCELLED"}:return stmt.where(false())
        stmt=stmt.where(_stock_status_expression(stock_qty)==value)
    return stmt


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
        .outerjoin(_ACTIVE_DOE_TOTALS, _ACTIVE_DOE_TOTALS.c.operations_order_line_id == OperationsOrderLine.id)
    )
    if args.get('cf_stock_availability_qty'):
        base,stock_qty=_join_authorized_stock(base,args,user,"summary_stock")
        base=_stock_filter(base,args,stock_qty)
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
