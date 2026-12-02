from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import false, func, or_, select
from sqlalchemy.orm import joinedload

from SIERRA_LIFE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_LIFE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.po_types.models import POType
from SIERRA_LIFE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_LIFE.app.modules.operations.sales_scope import operations_line_scope_predicate


def invoice_quantity_filter(filters: dict):
    """An optional exact-integer display query; never changes invoice data.

    Invalid submitted bounds match no records instead of silently dropping the
    restriction. Zero remains a real value; a blank quantity adds no predicate.
    """
    value = filters.get("invoice_qty")
    raw = "" if value is None else str(value).strip()
    operator = str(filters.get("qty_op") or "eq").strip()
    if not raw:
        return None, "eq", None
    if operator not in {"eq", "gte", "lte"}:
        return None, None, "Choose =, ≥ or ≤ for the Invoice Quantity filter."
    if not raw.isascii() or not raw.isdigit() or len(raw) > 19:
        return None, None, "Invoice Quantity must be a whole number from 0 to 9,223,372,036,854,775,807."
    quantity = int(raw)
    if quantity > 9223372036854775807:
        return None, None, "Invoice Quantity must be a whole number from 0 to 9,223,372,036,854,775,807."
    return quantity, operator, None


def _date_bound(value: str | None, *, end: bool = False):
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        day = datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None
    zone = ZoneInfo(current_app.config["APP_TIMEZONE"])
    local = datetime.combine(day + (timedelta(days=1) if end else timedelta()), time.min, tzinfo=zone)
    return local.astimezone(timezone.utc)


def _apply_line_filters(stmt, user, filters: dict):
    stmt = stmt.where(item_cost_visibility_predicate(user))
    predicate = operations_line_scope_predicate(user)
    if predicate is not None:
        stmt = stmt.where(predicate)

    status = str(filters.get("status") or "ACTIVE").strip().upper()
    if status in {"ACTIVE", "CANCELLED"}:
        stmt = stmt.where(Invoice.status == status)

    missing_column = {'asn': Invoice.asn_number, 'gr': Invoice.gr_number, 'sus': Invoice.sus_number}.get(str(filters.get('missing') or ''))
    if missing_column is not None:
        stmt = stmt.where(func.coalesce(func.btrim(missing_column), '') == '')
    q = str(filters.get("q") or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(
            Invoice.invoice_number.ilike(pattern),
            OperationsOrder.external_po_number.ilike(pattern),
            OperationsOrderLine.line_number.ilike(pattern),
            Item.item_code.ilike(pattern), Item.nupco_code.ilike(pattern), Item.item_name.ilike(pattern),
            Invoice.asn_number.ilike(pattern), Invoice.gr_number.ilike(pattern), Invoice.sus_number.ilike(pattern),
            InvoiceLine.tender_snapshot.ilike(pattern), InvoiceLine.hospital_store_snapshot.ilike(pattern),
            InvoiceLine.sales_rep_name_snapshot.ilike(pattern),
        ))
    for key, column in (
        ("po", OperationsOrder.external_po_number),
        ("line", OperationsOrderLine.line_number),
        ("asn", Invoice.asn_number),
        ("gr", Invoice.gr_number),
        ("sus", Invoice.sus_number),
        ("tender", InvoiceLine.tender_snapshot),
        ("hospital", InvoiceLine.hospital_store_snapshot),
        ("sales_rep", InvoiceLine.sales_rep_name_snapshot),
    ):
        value = str(filters.get(key) or "").strip()
        if value:
            stmt = stmt.where(column.ilike(f"%{value}%"))
    item = str(filters.get("item") or "").strip()
    if item:
        pattern = f"%{item}%"
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), Item.nupco_code.ilike(pattern), Item.item_name.ilike(pattern)))

    type_id = str(filters.get("po_type_id") or "").strip()
    if type_id == "none":
        stmt = stmt.where(OperationsOrderLine.po_type_id.is_(None))
    elif type_id:
        stmt = stmt.where(OperationsOrderLine.po_type_id == int(type_id)) if type_id.isascii() and type_id.isdigit() and len(type_id) <= 19 and 0 < int(type_id) <= 9223372036854775807 else stmt.where(false())
    receipt = str(filters.get("receipt") or "").strip().lower()
    if receipt in {"yes", "1", "true"}:
        stmt = stmt.where(Invoice.receipt.is_(True))
    elif receipt in {"no", "0", "false"}:
        stmt = stmt.where(Invoice.receipt.is_(False))
    paid = str(filters.get("paid") or "").strip().lower()
    if paid in {"yes", "1", "true"}:
        stmt = stmt.where(Invoice.paid.is_(True))
    elif paid in {"no", "0", "false"}:
        stmt = stmt.where(Invoice.paid.is_(False))

    quantity, quantity_operator, quantity_error = invoice_quantity_filter(filters)
    if quantity_error:
        stmt = stmt.where(false())
    elif quantity is not None:
        predicate = (InvoiceLine.invoice_qty >= quantity if quantity_operator == "gte"
                     else InvoiceLine.invoice_qty <= quantity if quantity_operator == "lte"
                     else InvoiceLine.invoice_qty == quantity)
        stmt = stmt.where(predicate)

    payment_date = str(filters.get("payment_date") or "").strip()
    if payment_date:
        try:
            first=datetime.strptime(payment_date, "%Y-%m-%d").date()
            last=datetime.strptime(str(filters.get('payment_date_to') or payment_date), "%Y-%m-%d").date()
            first,last=sorted((first,last))
            stmt = stmt.where(Invoice.payment_date.between(first,last))
        except ValueError:
            pass
    start = _date_bound(filters.get("date_from"))
    end = _date_bound(filters.get("date_to"), end=True)
    if start is not None:
        stmt = stmt.where(Invoice.created_at >= start)
    if end is not None:
        stmt = stmt.where(Invoice.created_at < end)
    return stmt


def invoice_line_list_statement(user, filters: dict):
    stmt = (
        select(InvoiceLine)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .join(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .join(Item, Item.id == InvoiceLine.item_id)
        .outerjoin(POType, POType.id == OperationsOrderLine.po_type_id)
        .options(
            joinedload(InvoiceLine.invoice).joinedload(Invoice.created_by),
            joinedload(InvoiceLine.operations_order),
            joinedload(InvoiceLine.operations_line).joinedload(OperationsOrderLine.po_type),
            joinedload(InvoiceLine.item),
            joinedload(InvoiceLine.sales_rep),
        )
    )
    stmt = _apply_line_filters(stmt, user, filters)
    columns = {"created": Invoice.created_at, "po": OperationsOrder.external_po_number,
               "line": OperationsOrderLine.line_number, "po_type": POType.name,
               "invoice_number": Invoice.invoice_number, "invoice_qty": InvoiceLine.invoice_qty,
               "item": Item.item_name, "paid": Invoice.paid, "receipt": Invoice.receipt}
    column = columns.get(str(filters.get("sort") or ""), Invoice.created_at)
    ordered = column.asc() if filters.get("dir") == "asc" else column.desc()
    return action_destination((stmt.order_by(ordered, Invoice.id.desc(), InvoiceLine.id.asc())), 'invoice', Invoice.id, user=user)


def invoice_list_statement(user, filters: dict):
    """Backward-compatible Header statement used by non-operational callers."""
    line_ids = invoice_line_list_statement(user, filters).order_by(None).with_only_columns(InvoiceLine.invoice_id).distinct().subquery()
    return select(Invoice).join(line_ids, line_ids.c.invoice_id == Invoice.id).order_by(Invoice.created_at.desc(), Invoice.id.desc())


def visible_lines_statement(user, invoice_ids: list[int] | tuple[int, ...]):
    ids = [int(value) for value in invoice_ids]
    if not ids:
        return select(InvoiceLine).where(false())
    stmt = (
        select(InvoiceLine)
        .join(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
        .options(
            joinedload(InvoiceLine.operations_order),
            joinedload(InvoiceLine.operations_line).joinedload(OperationsOrderLine.po_type),
            joinedload(InvoiceLine.item),
            joinedload(InvoiceLine.sales_rep),
        )
        .where(InvoiceLine.invoice_id.in_(ids), InvoiceLine.item.has(item_cost_visibility_predicate(user)))
    )
    predicate = operations_line_scope_predicate(user)
    if predicate is not None:
        stmt = stmt.where(predicate)
    return stmt.order_by(InvoiceLine.invoice_id.asc(), InvoiceLine.id.asc())


def invoice_export_lines_statement(user, filters: dict):
    return invoice_line_list_statement(user, filters)
