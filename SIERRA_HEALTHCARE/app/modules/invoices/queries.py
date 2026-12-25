from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import false, func, or_, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from .access import invoice_line_scope_predicate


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
    # Legacy line consumers (including Home attention) use the same authorized
    # invoice/workflow register as the Operations screen and universal import.
    # In particular, Hospital/RGR invoices must never appear as missing ASN,
    # and POD is not a completed applicable GR.
    from .operations_services import _base_register, _filters_query
    canonical={key:filters.get(key) for key in ('sublist','q','operation_type','po_number','area','facility','date_from','date_to','cancelled_from','cancelled_to','cancelled_by',
        'cancelled_status','gr_status','workflow_status','next_action','next_action_key','payment_status','cancellation_status','queue','missing','receipt','currency') if filters.get(key) not in (None,'')}
    canonical['status']=filters.get('status') or ('ALL' if filters.get('sublist')=='cancelled' else 'ACTIVE')
    status=str(canonical.get('cancelled_status') or canonical['status']).strip().upper()
    if status in ('CANCELLED','DELETED') and not filters.get('sublist'):canonical['sublist']='cancelled'
    receipt=str(filters.get('receipt') or '').strip().lower()
    if receipt in ('yes','1','true'):canonical['receipt']='yes'
    elif receipt in ('no','0','false'):canonical['receipt']='no'
    paid=str(filters.get('paid') or '').strip().lower()
    if paid in ('yes','1','true'):canonical['payment_status']='PAID'
    elif paid in ('no','0','false'):canonical['payment_status']='UNPAID'
    register=_base_register(user)
    matching=_filters_query(register,canonical).with_only_columns(register.c.id).order_by(None)
    stmt=stmt.where(Invoice.id.in_(matching))
    stmt = stmt.where(invoice_line_scope_predicate(user))

    if status in {"ACTIVE", "CANCELLED"}:
        stmt = stmt.where(Invoice.status == status,Invoice.is_deleted.is_(False))
    elif status=='DELETED':
        stmt=stmt.where(Invoice.is_deleted.is_(True))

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
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern)))

    type_id = str(filters.get("po_type_id") or "").strip()
    if type_id == "none":
        stmt = stmt.where(InvoiceLine.po_type_id_snapshot.is_(None))
    elif type_id:
        stmt = stmt.where(InvoiceLine.po_type_id_snapshot == int(type_id)) if type_id.isascii() and type_id.isdigit() and len(type_id) <= 19 and 0 < int(type_id) <= 9223372036854775807 else stmt.where(false())

    quantity, quantity_operator, quantity_error = invoice_quantity_filter(filters)
    if quantity_error:
        stmt = stmt.where(false())
    elif quantity is not None:
        predicate = (InvoiceLine.effective_qty >= quantity if quantity_operator == "gte"
                     else InvoiceLine.effective_qty <= quantity if quantity_operator == "lte"
                     else InvoiceLine.effective_qty == quantity)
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
    return stmt


def invoice_line_list_statement(user, filters: dict):
    stmt = (
        select(InvoiceLine)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
        .outerjoin(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .join(Item, Item.id == InvoiceLine.item_id)
        .outerjoin(POType, POType.id == InvoiceLine.po_type_id_snapshot)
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
               "line": OperationsOrderLine.line_number, "po_type": InvoiceLine.po_type_name_snapshot,
               "invoice_number": Invoice.invoice_number, "invoice_qty": InvoiceLine.effective_qty,
               "item": Item.item_name, "paid": Invoice.paid, "receipt": Invoice.receipt}
    column = columns.get(str(filters.get("sort") or ""), Invoice.created_at)
    ordered = column.asc() if filters.get("dir") == "asc" else column.desc()
    return stmt.order_by(ordered, Invoice.id.desc(), InvoiceLine.id.asc())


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
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
        .join(Item, Item.id == InvoiceLine.item_id)
        .options(
            joinedload(InvoiceLine.operations_order),
            joinedload(InvoiceLine.operations_line).joinedload(OperationsOrderLine.po_type),
            joinedload(InvoiceLine.item),
            joinedload(InvoiceLine.sales_rep),
        )
        .where(InvoiceLine.invoice_id.in_(ids), invoice_line_scope_predicate(user))
    )
    return stmt.order_by(InvoiceLine.invoice_id.asc(), InvoiceLine.id.asc())


def invoice_export_lines_statement(user, filters: dict):
    return invoice_line_list_statement(user, filters)
