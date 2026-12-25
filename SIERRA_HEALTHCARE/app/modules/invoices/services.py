from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Iterable

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.import_identifiers import nupco_identifier
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from SIERRA_HEALTHCARE.app.core.references import reserve_serial_references
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_by_operations_line_ids
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.services import calculate_price_w_vat
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import TrackingQuantitySnapshot, tracking_quantity_snapshots_by_line_ids

MONEY_QUANTUM = Decimal("0.001")
MAX_BULK_ROWS = 500
# Excel capacity is separate from the existing fast-entry screen limit.
from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks, MAX_XLSX_ROWS
from .upload_validation import CONTEXT_KEYS, context_errors
from SIERRA_HEALTHCARE.app.modules.historical_openings.rules import OpeningValidationError, invoice_mode
from SIERRA_HEALTHCARE.app.modules.historical_openings.services import opening_states, add_invoice_matches, require_admin, require_reason


def _opening_states(ids, *, lock=False):
    try:
        return opening_states(ids, lock=lock)
    except OpeningValidationError as exc:
        raise InvoiceValidationError(str(exc)) from exc


def _invoice_mode(raw, opening, actor, reason=None):
    try:
        mode = invoice_mode(raw, has_opening=opening is not None)
        if mode == 'HISTORICAL':
            require_admin(actor)
            require_reason(reason)
        return mode
    except OpeningValidationError as exc:
        raise InvoiceValidationError(str(exc)) from exc


class InvoiceValidationError(ValueError):
    def __init__(self, message: str, *, errors: list[dict] | None = None, line_count: int | None = None):
        super().__init__(message)
        self.errors = errors or []
        self.line_count = line_count


@dataclass(frozen=True)
class InvoiceLineState:
    line: OperationsOrderLine
    invoiced_qty: int
    remaining_qty: int
    unit_price: Decimal
    invoiceable_qty: int = 0
    opening_id: int | None = None
    unmatched_historical_qty: int = 0


def clean_text(value, *, max_length: int | None = None) -> str:
    text = str(value or "").strip()
    if max_length and len(text) > max_length:
        raise InvoiceValidationError(f"Value exceeds the {max_length}-character limit.")
    return text


def optional_text(value, *, max_length: int | None = None) -> str | None:
    text = clean_text(value, max_length=max_length)
    return text or None


def optional_date(value, label: str = "Payment Date"):
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise InvoiceValidationError(f"{label} must be a valid date.") from None


def bulk_invoice_date(value):
    """Use the same actual-date rules as reviewed manual invoice creation."""
    from apex_runtime.business_dates import actual
    try:
        return actual(value, 'Invoice Date', optional=True)
    except ValueError as exc:
        raise InvoiceValidationError(str(exc)) from None


def normalize_invoice_number(value) -> tuple[str, str]:
    display = clean_text(value, max_length=160)
    if not display:
        raise InvoiceValidationError("Invoice Number is required.")
    return display, display.upper()


def normalize_e_inv_number(value) -> str | None:
    """Keep the external reference as exact digits, including leading zeros.

    JSON numbers cannot reliably carry 21 digits. Callers must supply text so a
    rounded/scientific numeric value can never become an apparently valid ref.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvoiceValidationError('E-Inv Number must be entered as text containing 1 to 21 digits.')
    value = value.strip()
    if not value:
        return None
    if not value.isascii() or not value.isdigit() or len(value) > 21:
        raise InvoiceValidationError('E-Inv Number must contain 1 to 21 digits, or remain blank.')
    return value


def parse_bool(value, *, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    raw = str(value).strip().lower()
    if raw in {"1", "true", "yes", "y"}:
        return True
    if raw in {"0", "false", "no", "n"}:
        return False
    raise InvoiceValidationError("Use Yes or No for boolean fields.")


def parse_positive_qty(value) -> int:
    raw = str(value or "").strip()
    if not raw:
        raise InvoiceValidationError("Invoice Quantity is required.")
    if not raw.isdigit():
        raise InvoiceValidationError("Invoice Quantity must be a whole positive number.")
    qty = int(raw)
    if qty <= 0:
        raise InvoiceValidationError("Invoice Quantity must be greater than zero.")
    return qty


def _canonical_price_inputs(line: OperationsOrderLine) -> tuple[Decimal, Decimal]:
    """Use the actual Sales price and VAT; an inclusive price is not a tax source."""
    label = f"PO {line.order.external_po_number} / Line {line.line_number}"
    if line.price_wo_vat is None or line.vat_rate is None:
        raise InvoiceValidationError(f"{label} needs its canonical net Unit Price and VAT before invoicing.")
    net, vat = Decimal(line.price_wo_vat), Decimal(line.vat_rate)
    if not net.is_finite() or not vat.is_finite() or net < 0 or vat < 0 or vat > 100:
        raise InvoiceValidationError(f"{label} has invalid canonical pricing or VAT; review Sales PO pricing.")
    return net, vat


def canonical_unit_price(line: OperationsOrderLine) -> Decimal:
    net, vat = _canonical_price_inputs(line)
    with localcontext() as context:
        context.prec = 64
        return (net * (Decimal(1) + vat / Decimal(100))).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def canonical_line_amounts(line: OperationsOrderLine, qty: int) -> dict:
    quantity = parse_positive_qty(qty)
    net_unit, vat_rate = _canonical_price_inputs(line)
    return invoice_line_amounts(quantity, net_unit, vat_rate)


def invoice_line_amounts(quantity: int, net_unit: Decimal, vat_rate: Decimal) -> dict:
    """Shared issued-line rounding for PO and explicit Direct Customers prices."""
    quantity = parse_positive_qty(quantity)
    # BIGINT quantities multiplied by NUMERIC price snapshots can exceed the
    # default Decimal context before validation. Keep their exact arithmetic
    # long enough to return a controlled range error instead of a server error.
    with localcontext() as context:
        context.prec = 64
        net_value = (Decimal(quantity) * net_unit).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
        vat_value = (net_value * vat_rate / Decimal(100)).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
        total_value = net_value + vat_value
        unit_price = (net_unit * (Decimal(1) + vat_rate / Decimal(100))).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
    if total_value >= Decimal('10000000000000000000'):
        raise InvoiceValidationError('Invoice line amount exceeds the supported monetary range.')
    if unit_price >= Decimal('1000000000000000'):
        raise InvoiceValidationError('Invoice unit price exceeds the supported monetary range.')
    return {'net_unit_price': net_unit, 'vat_rate': vat_rate, 'net_value': net_value,
        'vat_value': vat_value, 'total_value': total_value, 'line_value': total_value,
        'unit_price': unit_price}


def direct_financial_snapshot(qty, unit_price, vat_rate):
    """Explicit actual net price and VAT, using existing Healthcare money rules.

    Item Master has no tax configuration. The authorized invoice creator must
    record this item's actual 0% or 15% treatment; no global default is inferred.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.entry_rules import money, EntryValidationError
    from SIERRA_HEALTHCARE.app.modules.operations.services import parse_vat_rate, OperationsValidationError
    try:
        price = money(unit_price, 'Unit Price', optional=False)
        rate = Decimal(parse_vat_rate(vat_rate))
    except (EntryValidationError, OperationsValidationError) as exc:
        raise InvoiceValidationError(str(exc)) from None
    return dict(invoice_line_amounts(qty, price, rate), currency='SAR')


def validate_invoice_total(amounts) -> None:
    # Cancellation and correction ledgers store the complete invoice amount
    # as NUMERIC(22,3); every accepted invoice must remain representable there.
    with localcontext() as context:
        context.prec = 64
        total = sum((Decimal(amount) for amount in amounts), Decimal('0.000'))
    if not total.is_finite() or total < 0 or total >= Decimal('10000000000000000000'):
        raise InvoiceValidationError('Invoice total exceeds the supported monetary range.')


def canonical_invoice_currency(source_currency=None, *, currency=None, default_missing=True) -> str:
    """Resolve Healthcare's new-invoice SAR default without relabeling issued money.

    An explicit source currency remains authoritative. For an existing invoice,
    callers disable the new-invoice default and may supply its established
    currency. No source PO or historical invoice is changed by this calculation.
    """
    source = clean_text(source_currency, max_length=3).upper()
    issued = clean_text(currency, max_length=3).upper()
    for value in (source, issued):
        if value and (len(value) != 3 or not value.isascii() or not value.isalpha()):
            raise InvoiceValidationError('Currency must be a valid three-letter currency code.')
    code = source or ('SAR' if default_missing else issued)
    if not code:
        raise InvoiceValidationError('The established invoice currency is unrecorded. Complete its authorized financial review before adding new lines.')
    if issued and code != issued:
        raise InvoiceValidationError('Invoice currency conflicts with its canonical Sales PO currency or applicable SAR default.')
    return code


def canonical_financial_snapshot(line: OperationsOrderLine, qty: int, *, currency=None, default_missing=True) -> dict:
    """A new issued line's immutable Decimal snapshot from its exact Sales line."""
    amounts=canonical_line_amounts(line,qty)
    source_currency = clean_text(getattr(line, 'currency', None)) or getattr(line.order, 'currency', None)
    code = canonical_invoice_currency(source_currency, currency=currency, default_missing=default_missing)
    return {**amounts, 'currency': code,
        'sales_rep_user_id': line.salesman_user_id,
        'sales_rep_name_snapshot': optional_text(line.med_rep or (line.salesman_user.username if line.salesman_user else None), max_length=200)}


def calculate_line_value(qty: int, unit_price: Decimal) -> Decimal:
    return (Decimal(qty) * Decimal(unit_price)).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _effective_qty(line: OperationsOrderLine) -> int:
    # Operations quantity is the current canonical business PO-line quantity.
    # Removed lines are never invoiceable.
    return max(0, int(line.quantity or 0)) if line.is_active else 0


def invoiced_qty_by_line(line_ids: Iterable[int]) -> dict[int, int]:
    # Shared canonical ACTIVE-Invoice aggregate used by Operations Sales Orders
    # and Invoice validation; exact BIGINT Operations-line lineage only.
    return effective_invoiced_qty_by_operations_line_ids(line_ids)


def canonical_invoiced_qty(operations_line_id: int) -> int:
    """Authoritative active Invoice quantity for one Operations PO Line."""
    return int(invoiced_qty_by_line([int(operations_line_id)]).get(int(operations_line_id), 0))


def remaining_to_invoice(line: OperationsOrderLine) -> int:
    """Financial invoiceability, separate from operational commitments."""
    snap = tracking_quantity_snapshots_by_line_ids([int(line.id)]).get(int(line.id))
    return max(0, int(snap.quantity) - int(snap.invoiced_qty)) if snap is not None and line.is_active else 0


def line_state(
    line: OperationsOrderLine,
    *,
    invoiced_qty: int = 0,
    tracking_snapshot: TrackingQuantitySnapshot | None = None,
    opening_state=None,
) -> InvoiceLineState:
    effective = _effective_qty(line)
    invoiced = max(0, int(invoiced_qty or 0))
    remaining = (
        int(tracking_snapshot.remaining_qty)
        if tracking_snapshot is not None
        else effective - invoiced
    )
    return InvoiceLineState(
        line=line,
        invoiced_qty=invoiced,
        remaining_qty=max(0, remaining),
        unit_price=canonical_unit_price(line),
        invoiceable_qty=max(0, effective - int(tracking_snapshot.invoiced_qty if tracking_snapshot is not None else invoiced)),
        opening_id=int(opening_state.opening.id) if opening_state else None,
        unmatched_historical_qty=opening_state.unmatched_qty if opening_state else 0,
    )


def serialize_line_state(state: InvoiceLineState, *, include_money: bool = True) -> dict:
    line = state.line
    item = line.item
    price = state.unit_price
    return {
        "operations_order_id": str(line.operations_order_id),
        "operations_line_id": str(line.id),
        "po_number": line.order.external_po_number,
        "line_number": line.line_number,
        "item_id": str(line.item_id) if line.item_id is not None else None,
        "item_code": item.item_code if item else (line.item_code or ""),
        "nupco_code": item.nupco_code if item else "",
        "item_name": item.item_name if item else (line.product_description or ""),
        "item_type": item.item_type if item else (line.item_type or ""),
        "effective_qty": _effective_qty(line),
        "already_invoiced": state.invoiced_qty,
        "opening_id": str(state.opening_id) if state.opening_id is not None else None,
        "unmatched_historical_qty": state.unmatched_historical_qty,
        "remaining_qty": state.remaining_qty,
        "invoiceable_qty": state.invoiceable_qty,
        "unit_price": f"{price:.3f}" if include_money else None,
        "net_unit_price": str(line.price_wo_vat) if include_money else None,
        "vat_rate": str(line.vat_rate) if line.vat_rate is not None else None,
        "tender": line.tender or "",
        "hospital_store": line.hospital or "",
        "sales_rep_user_id": str(line.salesman_user_id) if line.salesman_user_id else None,
        "sales_rep": line.med_rep or (line.salesman_user.username if line.salesman_user else ""),
        "invoiceable": bool(line.is_active and line.item_id and (state.invoiceable_qty > 0 or state.unmatched_historical_qty > 0)),
    }


def invoice_number_exists(invoice_number, *, exclude_invoice_id=None) -> bool:
    return invoice_identity_for_number(invoice_number, exclude_invoice_id=exclude_invoice_id) is not None


def invoice_identity_for_number(invoice_number, *, exclude_invoice_id=None) -> int | None:
    """Find the one non-deleted owner of a normalized business reference.

    Cancelled invoices still reserve their number. Deleted history keeps its
    original number and is resolved only through its permanent Invoice ID.
    """
    _, norm = normalize_invoice_number(invoice_number)
    statement = select(Invoice.id).where(Invoice.invoice_number_norm == norm, Invoice.is_deleted.is_(False))
    if exclude_invoice_id is not None:
        statement = statement.where(Invoice.id != exclude_invoice_id)
    return db.session.execute(statement).scalar_one_or_none()


def searchable_orders(user, query: str, *, limit: int = 20) -> list[dict]:
    committed = clean_text(query, max_length=120)
    if not committed:
        return []
    line_scope = operations_line_scope_predicate(user)
    line_exists = select(OperationsOrderLine.id).where(
        OperationsOrderLine.operations_order_id == OperationsOrder.id,
        OperationsOrderLine.is_active.is_(True),
        OperationsOrderLine.item_id.is_not(None),
    )
    if line_scope is not None:
        line_exists = line_exists.where(line_scope)
    stmt = select(OperationsOrder).where(
        OperationsOrder.external_po_number.ilike(f"%{committed}%"),
        line_exists.exists(),
    ).order_by(OperationsOrder.external_po_number.asc()).limit(max(1, min(int(limit), 50)))
    return [
        {"operations_order_id": int(row.id), "po_number": row.external_po_number}
        for row in db.session.execute(stmt).scalars()
    ]


def order_line_states(user, order_id: int) -> list[InvoiceLineState]:
    stmt = (
        select(OperationsOrderLine)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.salesman_user))
        .where(
            OperationsOrderLine.operations_order_id == int(order_id),
            OperationsOrderLine.is_active.is_(True),
        )
        .order_by(OperationsOrderLine.id.asc())
    )
    predicate = operations_line_scope_predicate(user)
    if predicate is not None:
        stmt = stmt.where(predicate)
    lines = list(db.session.execute(stmt).unique().scalars())
    invoice_map = invoiced_qty_by_line(line.id for line in lines)
    tracking_map = tracking_quantity_snapshots_by_line_ids(line.id for line in lines)
    opening_map = _opening_states(line.id for line in lines)
    states: list[InvoiceLineState] = []
    for line in lines:
        if line.item_id is None:
            continue
        try:
            states.append(line_state(line, invoiced_qty=invoice_map.get(int(line.id), 0), tracking_snapshot=tracking_map.get(int(line.id)), opening_state=opening_map.get(int(line.id))))
        except InvoiceValidationError:
            # Keep lines with missing pricing visible at route layer through the
            # dedicated resolver only if requested; normal picker should not offer
            # an unpriceable line for invoice creation.
            continue
    return states


def _header_from_payload(payload: dict) -> dict:
    number, norm = normalize_invoice_number(payload.get("invoice_number"))
    paid = parse_bool(payload.get("paid"), default=False)
    payment_date = optional_date(payload.get("payment_date"))
    if paid and payment_date is None:
        raise InvoiceValidationError("Payment Date is required when Paid is Yes.")
    if not paid:
        payment_date = None
    return {
        "invoice_number": number,
        "invoice_number_norm": norm,
        "e_inv_number": normalize_e_inv_number(payload.get('e_inv_number')),
        "invoice_date": optional_date(payload.get("invoice_date"), "Invoice Date") or business_today(),
        "currency": clean_text(payload.get("currency") or "SAR", max_length=3).upper(),
        "gr_status": "REVIEW" if parse_bool(payload.get("receipt"), default=False) else "NO",
        "receipt": parse_bool(payload.get("receipt"), default=False),
        "asn_number": optional_text(payload.get("asn_number"), max_length=160),
        "gr_number": optional_text(payload.get("gr_number"), max_length=160),
        "sus_number": optional_text(payload.get("sus_number"), max_length=160),
        "paid": paid,
        "payment_date": payment_date,
        "remarks": optional_text(payload.get("remarks"), max_length=4000),
    }




def _can_access_line_with_scope(scope, line: OperationsOrderLine) -> bool:
    """Pure in-memory authorization check using one precomputed Sales scope."""
    from SIERRA_HEALTHCARE.app.modules.operations.sales_assignment_policy import scope_allows_operations_line
    return scope_allows_operations_line(scope, line)


def _load_locked_lines(line_ids: Iterable[int]) -> dict[int, OperationsOrderLine]:
    ids = sorted({int(value) for value in line_ids if value is not None})
    # Use the same canonical parent-before-line order as workflow mutations and
    # Marketplace slot allocation. Two import paths cannot invert these locks.
    po_ids = sorted(set(db.session.scalars(select(OperationsOrderLine.operations_order_id).where(OperationsOrderLine.id.in_(ids)))))
    for batch in chunks(po_ids):
        list(db.session.scalars(select(OperationsOrder.id).where(OperationsOrder.id.in_(batch)).order_by(OperationsOrder.id).with_for_update()))
    locked_ids = set()
    for batch in chunks(ids):
        locked = db.session.execute(select(OperationsOrderLine).where(OperationsOrderLine.id.in_(batch))
            .order_by(OperationsOrderLine.id).with_for_update(of=OperationsOrderLine)
            .execution_options(populate_existing=True)).scalars()
        locked_ids.update(int(row.id) for row in locked)
    rows = {}
    for batch in chunks(ids):
        stmt = select(OperationsOrderLine).options(joinedload(OperationsOrderLine.order),
            joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.salesman_user),
            joinedload(OperationsOrderLine.po_type).joinedload(POType.canonical_type)).where(
                OperationsOrderLine.id.in_(batch)).execution_options(populate_existing=True)
        rows.update({int(row.id):row for row in db.session.execute(stmt).unique().scalars() if int(row.id) in locked_ids})
    return rows


def save_invoice_groups(*, groups: list[dict], actor_user, bulk: bool = False) -> list[Invoice]:
    """Validate and stage one or many invoices in the current DB transaction.

    The caller commits exactly once. Any exception must be followed by rollback,
    guaranteeing normal and bulk all-or-nothing behavior.
    """
    if not groups:
        raise InvoiceValidationError("Add at least one Invoice line.")
    if len(groups) == 1 and groups[0].get('operation_type') == 'direct_customers' and not groups[0].get('operations_order_id'):
        if bulk:
            raise InvoiceValidationError('Use reviewed manual invoice creation for Direct Customers without a PO.')
        return [_save_direct_customer_group(groups[0], actor_user)]

    normalized_headers: list[dict] = []
    all_line_ids: list[int] = []
    requested_by_line: dict[int, int] = defaultdict(int)
    normalized_group_lines: list[list[dict]] = []
    for group_index, group in enumerate(groups, start=1):
        if bulk:
            invoice_date = bulk_invoice_date(group.get('invoice_date'))
            if invoice_date is None:
                raise InvoiceValidationError(f"Invoice Date is required for Invoice {clean_text(group.get('invoice_number')) or group_index}.")
            group = {**group, 'invoice_date': invoice_date}
        header = _header_from_payload(group)
        if bulk and not group.get('currency'):
            header['currency'] = None
        if header['currency'] is not None and (len(header['currency']) != 3 or not header['currency'].isascii() or not header['currency'].isalpha()):
            raise InvoiceValidationError('Currency must be a three-letter currency code.')
        rows = group.get("lines") or []
        if not isinstance(rows, list) or not rows:
            raise InvoiceValidationError(f"Invoice {header['invoice_number']} has no lines.")
        normalized_lines: list[dict] = []
        for row_index, row in enumerate(rows, start=1):
            raw_id = row.get("operations_line_id")
            if not str(raw_id or "").isdigit():
                raise InvoiceValidationError(f"Invoice {header['invoice_number']} line {row_index}: select a valid PO Line.")
            line_id = int(raw_id)
            qty = parse_positive_qty(row.get("invoice_qty"))
            normalized_line = {"operations_line_id": line_id, "invoice_qty": qty,
                "invoice_mode": row.get("invoice_mode"),
                "reconciliation_reason": row.get("reconciliation_reason")}
            if row.get("expected_nupco_code") is not None:
                try:
                    normalized_line["expected_nupco_code"] = nupco_identifier(row["expected_nupco_code"])
                    normalized_line["expected_item_id"] = int(row["expected_item_id"])
                except (ValueError, TypeError, KeyError) as exc:
                    raise InvoiceValidationError("Invalid uploaded Item identity. Validate the workbook again.") from exc
            if row.get("upload_identity") is not None:
                identity = row["upload_identity"]
                if not isinstance(identity, dict) or set(identity) != {"po_number", "line_number"}:
                    raise InvoiceValidationError("Invalid uploaded PO identity. Validate the workbook again.")
                normalized_line["upload_identity"] = dict(identity)
                normalized_line["uploaded_context"] = {key: (row.get("uploaded_context") or {}).get(key) for key in CONTEXT_KEYS}
            normalized_lines.append(normalized_line)
            all_line_ids.append(line_id)
        # Creating/importing a header does not bypass independently granted
        # receipt, workflow, payment or remark capabilities.
        from SIERRA_HEALTHCARE.app.core.security import module_permissions
        required=[]
        if header['receipt']:required.append(('invoices_gr','record GR/POD receipt information'))
        if any(header.get(key) for key in ('asn_number','gr_number','sus_number')):required.append(('invoices_workflow','record invoice workflow references'))
        if header['paid']:required.append(('invoices_payment','record received payment'))
        if header['remarks']:required.append(('invoices_remarks','add invoice remarks'))
        for permission,action in required:
            if not module_permissions(actor_user,permission).edit:
                raise InvoiceValidationError(f'You do not have permission to {action}.')
        normalized_headers.append(header)
        normalized_group_lines.append(normalized_lines)

    # Batch duplicate check. Repeated numbers inside current groups were already
    # grouped by the caller; two group objects with the same normalized number are
    # rejected to guarantee one Header per Invoice Number.
    norms = [header["invoice_number_norm"] for header in normalized_headers]
    if len(set(norms)) != len(norms):
        raise InvoiceValidationError("Repeated Invoice Number groups must be combined into one Invoice Header.")
    existing = set()
    for batch in chunks(sorted(norms)):
        existing.update(db.session.execute(select(Invoice.invoice_number_norm).where(
            Invoice.invoice_number_norm.in_(batch), Invoice.is_deleted.is_(False))).scalars())
    if existing:
        duplicate = next(header["invoice_number"] for header in normalized_headers if header["invoice_number_norm"] in existing)
        raise InvoiceValidationError(f"Invoice number already exists: {duplicate}.")

    line_map = _load_locked_lines(all_line_ids)
    missing = sorted(set(all_line_ids) - set(line_map))
    if missing:
        raise InvoiceValidationError(f"One or more PO Lines no longer exist or are unavailable: {', '.join(map(str, missing[:5]))}.")

    # XLSX identity checks use fresh Item state under shared locks; ordinary
    # manual invoice paths retain their existing eligibility contract.
    upload_ids={row['operations_line_id'] for group_rows in normalized_group_lines for row in group_rows if row.get('upload_identity') is not None}
    if upload_ids:
        from SIERRA_HEALTHCARE.app.modules.items.models import Item
        for batch in chunks(sorted({int(line_map[i].item_id) for i in upload_ids if line_map[i].item_id})):
            list(db.session.execute(select(Item).where(Item.id.in_(batch)).order_by(Item.id)
                .with_for_update(read=True,of=Item).execution_options(populate_existing=True)).scalars())
    sales_scope = scope_for_user(actor_user)
    for line in line_map.values():
        if not _can_access_line_with_scope(sales_scope, line):
            raise InvoiceValidationError("One or more PO Lines are outside your authorized Sales scope.")
        from .destination import validate_destination
        validate_destination(line)
        if not line.is_active:
            raise InvoiceValidationError(f"PO {line.order.external_po_number} / Line {line.line_number} is inactive.")
        if line.item_id is None or line.item is None:
            raise InvoiceValidationError(f"PO {line.order.external_po_number} / Line {line.line_number} is not linked to Item Master.")

    for rows in normalized_group_lines:
        for row in rows:
            if "expected_nupco_code" not in row:
                continue  # Existing manual invoice workflows do not require spreadsheet input.
            line = line_map[row["operations_line_id"]]
            if (int(line.item_id) != row["expected_item_id"]
                    or row["expected_nupco_code"] not in (line.item.nupco_code,line.item.nupco_shared_code)):
                raise InvoiceValidationError("Item / NUPCO identity changed after validation. Validate the workbook again.")
            if row.get("upload_identity") is not None:
                identity = row["upload_identity"]
                if (line.order.external_po_number != identity["po_number"] or line.line_number != identity["line_number"]):
                    raise InvoiceValidationError("PO / Line identity changed after validation. Validate the workbook again.")
                if not line.item.is_active:
                    raise InvoiceValidationError("The uploaded Invoice Item is inactive. Nothing was imported.")
                problems=context_errors(row.get("uploaded_context") or {}, line, row["invoice_qty"])
                if problems:
                    raise InvoiceValidationError(problems[0][1])

    opening_map = _opening_states(line_map.keys(), lock=True)
    historical_requested = defaultdict(int)
    for group_rows in normalized_group_lines:
        for row in group_rows:
            line_id = row['operations_line_id']
            opening = opening_map.get(line_id)
            mode = _invoice_mode(row.get('invoice_mode'), opening, actor_user, row.get('reconciliation_reason'))
            row['invoice_mode'] = mode
            if mode == 'HISTORICAL':
                historical_requested[line_id] += row['invoice_qty']
            else:
                requested_by_line[line_id] += row['invoice_qty']
    for line_id, qty in historical_requested.items():
        if qty > opening_map[line_id].unmatched_qty:
            raise InvoiceValidationError(f'Historical Invoice Quantity {qty:,} exceeds unmatched opening Quantity {opening_map[line_id].unmatched_qty:,} for PO Line {line_id}.')
    # Price validation also applies to fully historical invoices with zero NEW delta.
    for line in line_map.values():
        canonical_unit_price(line)

    existing_qty = invoiced_qty_by_line(line_map.keys())
    tracking_map = tracking_quantity_snapshots_by_line_ids(line_map.keys())
    from .commitments import source_capacity_by_line_ids
    invoice_capacity = source_capacity_by_line_ids(actor_user, tracking_map, lock=True, financial=True if bulk else None)
    for line_id, requested in requested_by_line.items():
        line = line_map[line_id]
        effective = _effective_qty(line)
        current = existing_qty.get(line_id, 0)
        tracking = tracking_map.get(line_id)
        remaining = max(0, invoice_capacity.get(line_id, 0))
        if requested > remaining:
            raise InvoiceValidationError(
                f"PO {line.order.external_po_number} / Line {line.line_number}: Invoiceable Qty is {remaining:,}; requested Invoice Quantity is {requested:,}; exceeds by {requested - remaining:,}."
            )
        # Resolve/validate price before any Header is flushed.
        canonical_unit_price(line)

    created: list[Invoice] = []
    line_references = iter(reserve_serial_references("INL", sum(len(rows) for rows in normalized_group_lines)))
    pending_matches = []
    for header, rows in zip(normalized_headers, normalized_group_lines):
        invoice = Invoice(
            **header,
            created_by_user_id=int(actor_user.id),
            updated_by_user_id=int(actor_user.id),
        )
        db.session.add(invoice)
        db.session.flush()  # obtains BIGINT identity; still inside one transaction
        total = Decimal("0.000")
        for row in rows:
            line = line_map[row["operations_line_id"]]
            qty = int(row["invoice_qty"])
            snapshot = canonical_financial_snapshot(line, qty, currency=invoice.currency)
            if invoice.currency is None:invoice.currency=snapshot['currency']
            price = snapshot['unit_price']
            value = snapshot['total_value']
            total += value
            from .line_workflows import snapshot_values
            invoice_line = InvoiceLine(
                **snapshot_values(line),
                invoice_id=invoice.id,
                operations_order_id=line.operations_order_id,
                operations_order_line_id=line.id,
                item_id=line.item_id,
                # Procurement lineage intentionally remains NULL unless a real FK
                # exists; never infer it from the business PO string.
                purchase_order_id=None,
                purchase_order_line_id=None,
                invoice_qty=qty,
                line_ref=next(line_references),
                cancelled_qty=0,
                # This service creates manual, booking and bulk-entry invoices.
                # Explicit opening accounting does not make a new delivery old.
                delivery_classification='NEW',
                net_unit_price=snapshot['net_unit_price'],
                vat_rate=snapshot['vat_rate'],
                financial_review=False,
                unit_price=price,
                line_value=value,
                tender_snapshot=optional_text(line.tender, max_length=180),
                hospital_store_snapshot=optional_text(line.hospital, max_length=300),
                sales_rep_user_id=line.salesman_user_id,
                sales_rep_name_snapshot=optional_text(
                    line.med_rep or (line.salesman_user.username if line.salesman_user is not None else None),
                    max_length=200,
                ),
            )
            db.session.add(invoice_line)
            if row['invoice_mode'] == 'HISTORICAL':
                pending_matches.append((opening_map[int(line.id)].opening, invoice_line, qty, row['reconciliation_reason']))
        add_audit_event(
            module="INVOICES",
            action="INVOICE_CREATED",
            entity_type="Invoice",
            entity_id=invoice.id,
            reference=invoice.invoice_number,
            summary=f"Invoice {invoice.invoice_number} created with {len(rows)} line(s).",
            metadata={"line_count": len(rows), "e_inv_number": invoice.e_inv_number,
                      "total_value": f"{total.quantize(MONEY_QUANTUM):.3f}", "bulk": bool(bulk),
                      "invoice_classification": "NEW",
                      "opening_classifications": [{"operations_line_id": row["operations_line_id"],
                          "mode": row["invoice_mode"], "invoice_qty": row["invoice_qty"],
                          "reconciliation_reason": row.get("reconciliation_reason")} for row in rows]},
            actor_id=int(actor_user.id),
        )
        from .operations_services import ensure_workflow, record_history
        workflow = ensure_workflow(invoice, actor_user)
        from SIERRA_HEALTHCARE.app.core.timezone import utcnow
        if invoice.asn_number:workflow.asn_added_at=utcnow()
        if invoice.gr_number:workflow.gr_added_at=utcnow()
        if invoice.paid:workflow.payment_added_at=utcnow()
        workflow.pending_since = invoice.created_at
        workflow.last_status = 'gr_pending' if invoice.gr_status == 'NO' else 'review_required'
        if invoice.remarks:
            from .models import InvoiceRemark
            from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
            db.session.add(InvoiceRemark(remark_ref=next_serial_reference('IRM'), invoice_id=invoice.id, text=invoice.remarks,
                actor_user_id=actor_user.id, actor_name=actor_user.username))
        if invoice.paid:
            from .models import InvoicePayment
            from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
            db.session.add(InvoicePayment(payment_ref=next_serial_reference('IPY'), invoice_id=invoice.id, status='PAID',
                payment_date=invoice.payment_date, actor_user_id=actor_user.id, actor_name=actor_user.username))
        record_history(invoice, actor_user, 'INVOICE_CREATED', {}, {'invoice_number':invoice.invoice_number,
            'e_inv_number':invoice.e_inv_number,'line_count':len(rows),
            'delivery_classifications': [{'operations_line_id':str(row['operations_line_id']),
                'classification':'NEW'} for row in rows]})
        created.append(invoice)

    if bulk:
        add_audit_event(
            module="INVOICES",
            action="BULK_INVOICE_BATCH_CREATED",
            entity_type="InvoiceBatch",
            summary=f"Bulk Invoice batch created {len(created)} Invoice(s) with {sum(len(g.get('lines') or []) for g in groups)} line(s).",
            metadata={
                "invoice_count": len(created),
                "line_count": sum(len(g.get("lines") or []) for g in groups),
                "invoice_numbers": [row.invoice_number for row in created],
            },
            actor_id=int(actor_user.id),
        )
    if pending_matches:
        db.session.flush()  # real InvoiceLine BIGINT identities; still one transaction
        try:
            for opening, line, qty, reason in pending_matches:
                add_invoice_matches([(opening, line, qty)], actor=actor_user, reason=reason)
        except OpeningValidationError as exc:
            raise InvoiceValidationError(str(exc)) from exc
        add_audit_event(module='INVOICES', action='HISTORICAL_INVOICES_RECONCILED', entity_type='InvoiceBatch',
            summary='Real historical Invoice Lines reconciled without increasing effective invoiced Quantity.',
            actor_id=actor_user.id, metadata={'line_count':len(pending_matches), 'matched_qty':sum(r[2] for r in pending_matches)})
    return created


def _save_direct_customer_group(group, actor_user):
    """The same issued Invoice/InvoiceLine ledger, with actual Item identities."""
    from .manual import _normalize, _direct_metadata, _direct_selection
    from .operations_services import ensure_workflow, record_history
    from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
    from SIERRA_HEALTHCARE.app.core.timezone import utcnow
    authorize(actor_user, 'invoices', edit=True)
    number, norm, when, rows = _normalize(group)
    metadata = _direct_metadata(group)
    if not metadata or metadata['operations_order_id']:
        raise InvoiceValidationError('Direct item invoicing without a PO requires actual customer details.')
    if invoice_number_exists(number):
        raise InvoiceValidationError(f'Invoice number already exists: {number}.')
    items, finances = _direct_selection(actor_user, rows, lock=True)
    invoice = Invoice(invoice_number=number, invoice_number_norm=norm, invoice_date=when,
        e_inv_number=normalize_e_inv_number(group.get('e_inv_number')),
        currency='SAR', customer_name=metadata['customer_name'], city=metadata['city'],
        customer_reference=metadata['customer_reference'], status='ACTIVE', gr_status='NO', paid=False,
        created_by_user_id=actor_user.id, updated_by_user_id=actor_user.id)
    db.session.add(invoice); db.session.flush()
    workflow = ensure_workflow(invoice, actor_user)
    workflow.resolved_operation_type = 'direct_customers'
    workflow.classification_reason = 'Explicit reviewed Direct Customers invoice.'
    workflow.classified_by_user_id = actor_user.id; workflow.classified_at = utcnow()
    workflow.pending_since = invoice.created_at; workflow.last_status = 'pod_pending'
    references = iter(reserve_serial_references('INL', len(rows)))
    issued = []
    for row in rows:
        item = items[row['item_id']]; finance = finances[item.id]
        line = InvoiceLine(invoice_id=invoice.id, item_id=item.id, operations_order_id=None,
            operations_order_line_id=None, line_ref=next(references), invoice_qty=row['invoice_qty'],
            cancelled_qty=0, amendment_qty_delta=0, delivery_classification='NEW',
            net_unit_price=finance['net_unit_price'], vat_rate=finance['vat_rate'],
            unit_price=finance['unit_price'], line_value=finance['total_value'], financial_review=False,
            hospital_store_snapshot=metadata['customer_name'], sales_rep_user_id=actor_user.id,
            sales_rep_name_snapshot=optional_text(actor_user.username, max_length=200))
        db.session.add(line); issued.append(line)
    db.session.flush()
    details = {'invoice_number': number, 'e_inv_number': invoice.e_inv_number, 'operation_type': 'direct_customers',
        'customer_name': invoice.customer_name, 'city': invoice.city, 'customer_reference': invoice.customer_reference,
        'line_count': len(rows), 'currency': 'SAR', 'total_qty': str(invoice.total_qty),
        'lines': [{'invoice_line_id': str(line.id), 'line_ref': line.line_ref,
            'item_id': str(line.item_id), 'invoice_qty': str(line.invoice_qty),
            'net_unit_price': str(line.net_unit_price), 'vat_rate': str(line.vat_rate),
            'delivery_classification': 'NEW'} for line in issued]}
    add_audit_event(module='INVOICES', action='INVOICE_CREATED', entity_type='Invoice',
        entity_id=invoice.id, reference=invoice.invoice_number,
        summary=f'Invoice {invoice.invoice_number} created with {len(rows)} Direct Customers item(s).',
        metadata=details, actor_id=actor_user.id)
    record_history(invoice, actor_user, 'INVOICE_CREATED', {}, details)
    return invoice


def update_invoice_header(*, invoice_id: int, actor_id: int, payload: dict) -> Invoice:
    invoice = db.session.execute(select(Invoice).where(Invoice.id == invoice_id).with_for_update()).scalar_one_or_none()
    if invoice is None:
        raise InvoiceValidationError("Invoice was not found.")
    if invoice.is_deleted:
        raise InvoiceValidationError("Deleted Invoice is read-only.")
    if invoice.status != INVOICE_STATUS_ACTIVE:
        raise InvoiceValidationError("Cancelled Invoice is read-only.")
    try:
        reason = normalize_reason(payload.get("reason"), label="Reason for Edit")
    except ChangeReasonError as exc:
        raise InvoiceValidationError(str(exc)) from None
    paid = parse_bool(payload.get("paid"), default=invoice.paid)
    payment_date = optional_date(payload.get("payment_date"))
    if paid and payment_date is None:
        raise InvoiceValidationError("Payment Date is required when Paid is Yes.")
    if not paid:
        payment_date = None
    values = {
        "receipt": parse_bool(payload.get("receipt"), default=invoice.receipt),
        "asn_number": optional_text(payload.get("asn_number"), max_length=160),
        "gr_number": optional_text(payload.get("gr_number"), max_length=160),
        "sus_number": optional_text(payload.get("sus_number"), max_length=160),
        "paid": paid,
        "payment_date": payment_date,
        "remarks": optional_text(payload.get("remarks"), max_length=4000),
    }
    changes = {}
    for key, value in values.items():
        old = getattr(invoice, key)
        if old != value:
            changes[key] = {"old": old.isoformat() if isinstance(old, date) else old, "new": value.isoformat() if isinstance(value, date) else value}
            setattr(invoice, key, value)
    if not changes:
        raise InvoiceValidationError("No changes to save.")
    invoice.updated_by_user_id = actor_id
    add_audit_event(
        module="INVOICES", action="INVOICE_EDITED", entity_type="Invoice", entity_id=invoice.id,
        reference=invoice.invoice_number, summary=f"Invoice {invoice.invoice_number} header was edited.",
        metadata={"changes": changes, "reason": reason}, actor_id=actor_id,
    )
    return invoice


def _optional_bool(value):
    if value is None or str(value).strip() == "":
        return None
    return parse_bool(value)


def _raw_header_values(row: dict) -> dict:
    """Normalized optional bulk Header values; blank means unspecified."""
    return {
        "invoice_date": bulk_invoice_date(row.get("invoice_date")),
        "receipt": _optional_bool(row.get("receipt")),
        "asn_number": optional_text(row.get("asn_number"), max_length=160),
        "gr_number": optional_text(row.get("gr_number"), max_length=160),
        "sus_number": optional_text(row.get("sus_number"), max_length=160),
        "paid": _optional_bool(row.get("paid")),
        "payment_date": optional_date(row.get("payment_date")),
        "remarks": optional_text(row.get("remarks"), max_length=4000),
    }


def _merge_bulk_header(existing: dict, incoming: dict, invoice_number: str) -> dict:
    merged = dict(existing)
    for key, value in incoming.items():
        if value is None:
            continue
        current = merged.get(key)
        if current is not None and current != value:
            if key == 'invoice_date':
                raise InvoiceValidationError(f"Conflicting Invoice Dates for Invoice {invoice_number}. Use one Invoice Date for every line in the invoice.")
            raise InvoiceValidationError(f"Conflicting header values for Invoice {invoice_number}.")
        merged[key] = value
    return merged


def resolve_bulk_po_lines(rows: list[dict], *, actor_user, include_money: bool = True) -> dict:
    """Resolve only PO + Line in one batched committed lookup.

    This is the first phase of the high-speed bulk workflow. Invoice Number and
    Quantity are intentionally not required yet. No per-keystroke queries occur.
    """
    if not isinstance(rows, list) or not rows:
        raise InvoiceValidationError("Paste or enter at least one PO / Line row.")
    if len(rows) > MAX_BULK_ROWS:
        raise InvoiceValidationError(f"Bulk Entry supports up to {MAX_BULK_ROWS} rows per submission.")
    prepared = []
    pairs = set()
    results = {}
    for idx, raw in enumerate(rows, start=1):
        po = clean_text(raw.get("po_number"), max_length=120)
        line_no = clean_text(raw.get("line_number"), max_length=80)
        result = {"row": idx, "po_number": po, "line_number": line_no, "errors": []}
        results[idx] = result
        if not po:
            result["errors"].append("PO Number is required.")
        if not line_no:
            result["errors"].append("PO Line is required.")
        if not result["errors"]:
            prepared.append((idx, po, line_no))
            pairs.add((po, line_no))
    resolved = []
    if pairs:
        stmt = (
            select(OperationsOrderLine)
            .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
            .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.salesman_user))
            .where(tuple_(OperationsOrder.external_po_number, OperationsOrderLine.line_number).in_(sorted(pairs)))
        )
        scope_pred = operations_line_scope_predicate(actor_user)
        if scope_pred is not None:
            stmt = stmt.where(scope_pred)
        resolved = list(db.session.execute(stmt).unique().scalars())
    by_pair = {(row.order.external_po_number, row.line_number): row for row in resolved}
    invoice_map = invoiced_qty_by_line(row.id for row in resolved)
    tracking_map = tracking_quantity_snapshots_by_line_ids(row.id for row in resolved)
    opening_map = _opening_states(row.id for row in resolved)
    for idx, po, line_no in prepared:
        result = results[idx]
        line = by_pair.get((po, line_no))
        if line is None:
            result["errors"].append("PO / Line was not found in your authorized Operations scope.")
            continue
        if not line.is_active:
            result["errors"].append("PO Line is inactive.")
            continue
        if line.item_id is None or line.item is None:
            result["errors"].append("PO Line is not linked to Item Master.")
            continue
        try:
            from .destination import validate_destination
            validate_destination(line)
            state = line_state(line, invoiced_qty=invoice_map.get(int(line.id), 0), tracking_snapshot=tracking_map.get(int(line.id)), opening_state=opening_map.get(int(line.id)))
            result.update(serialize_line_state(state, include_money=include_money))
            result["resolved"] = True
        except InvoiceValidationError as exc:
            result["errors"].append(str(exc))
    row_results = [results[idx] for idx in sorted(results)]
    errors = [{"row": row["row"], "message": message} for row in row_results for message in row.get("errors", [])]
    return {"ok": not errors, "rows": row_results, "errors": errors, "line_count": len(rows)}


def resolve_bulk_rows(rows: list[dict], *, actor_user, include_money: bool = True, require_nupco: bool = False, max_rows: int = MAX_BULK_ROWS) -> dict:
    if not isinstance(rows, list) or not rows:
        raise InvoiceValidationError("Paste or enter at least one bulk row.")
    limit = min(MAX_XLSX_ROWS, int(max_rows))
    if len(rows) > limit:
        raise InvoiceValidationError(f"This import supports up to {limit:,} rows per submission.")

    prepared: list[dict] = []
    pair_keys: set[tuple[str, str]] = set()
    invoice_norms: set[str] = set()
    header_values_by_norm: dict[str, dict] = {}
    result_by_row: dict[int, dict] = {}

    # Parse every submitted row first, but do not stop at the first bad row.
    # This lets the UI preserve/enrich good rows and show all currently-known
    # errors in one validation pass while the final save remains all-or-nothing.
    for idx, raw in enumerate(rows, start=1):
        base = {
            "row": idx,
            "po_number": clean_text(raw.get("po_number"), max_length=120),
            "line_number": clean_text(raw.get("line_number"), max_length=80),
            "invoice_number": clean_text(raw.get("invoice_number"), max_length=160),
            "invoice_qty": str(raw.get("invoice_qty") or "").strip(),
            "invoice_date": str(raw.get("invoice_date") or "").strip(),
            "errors": [],
        }
        result_by_row[idx] = base
        try:
            po = base["po_number"]
            line_no = base["line_number"]
            display, norm = normalize_invoice_number(raw.get("invoice_number"))
            qty = parse_positive_qty(raw.get("invoice_qty"))
            if not po:
                raise InvoiceValidationError("PO Number is required.")
            if not line_no:
                raise InvoiceValidationError("PO Line is required.")
            values = _raw_header_values(raw)
            header_values_by_norm[norm] = _merge_bulk_header(header_values_by_norm.get(norm, {}), values, display)
            prepared.append({
                "row": idx, "raw": raw, "po_number": po, "line_number": line_no,
                "invoice_number": display, "invoice_number_norm": norm, "invoice_qty": qty,
                "header_values": header_values_by_norm[norm],
            })
            pair_keys.add((po, line_no))
            invoice_norms.add(norm)
            base["invoice_number"] = display
            base["invoice_qty"] = qty
        except InvoiceValidationError as exc:
            base["errors"].append(str(exc))

    resolved_lines: list[OperationsOrderLine] = []
    scope_pred = operations_line_scope_predicate(actor_user)
    for batch in chunks(sorted(pair_keys)):
        stmt = (select(OperationsOrderLine)
            .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
            .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.salesman_user))
            .where(tuple_(OperationsOrder.external_po_number, OperationsOrderLine.line_number).in_(batch)))
        if scope_pred is not None:
            stmt = stmt.where(scope_pred)
        resolved_lines.extend(db.session.execute(stmt).unique().scalars())
    by_pair = {}
    ambiguous_pairs = set()
    for line in resolved_lines:
        pair = (line.order.external_po_number, line.line_number)
        if pair in by_pair:
            ambiguous_pairs.add(pair)
        else:
            by_pair[pair] = line
    existing_numbers: set[str] = set()
    for batch in chunks(sorted(invoice_norms)):
        existing_numbers.update(db.session.execute(select(Invoice.invoice_number_norm)
            .where(Invoice.invoice_number_norm.in_(batch), Invoice.is_deleted.is_(False))).scalars())
    group_errors = {}
    for norm, values in header_values_by_norm.items():
        try:
            if values.get('invoice_date') is None:
                raise InvoiceValidationError(f'Invoice Date is required for Invoice {norm}. Enter the actual invoice date.')
            # Group-level Paid/Date validation uses exactly the manual Header contract.
            _header_from_payload(dict(values, invoice_number=norm))
            if require_nupco and values.get('payment_date') and not values.get('paid'):
                raise InvoiceValidationError('Payment Date must be blank when Paid is No.')
        except InvoiceValidationError as exc:
            group_errors[norm] = str(exc)
    invoice_map = invoiced_qty_by_line(line.id for line in resolved_lines)
    tracking_map = tracking_quantity_snapshots_by_line_ids(line.id for line in resolved_lines)
    opening_map = _opening_states(line.id for line in resolved_lines)

    aggregate_requested: dict[int, int] = defaultdict(int)
    historical_requested: dict[int, int] = defaultdict(int)
    for entry in prepared:
        result = result_by_row[entry["row"]]
        invoice_date = header_values_by_norm[entry['invoice_number_norm']].get('invoice_date')
        result['invoice_date'] = invoice_date.isoformat() if invoice_date is not None else None
        row_errors = result["errors"]
        pair=(entry["po_number"], entry["line_number"])
        line = by_pair.get(pair)
        if pair in ambiguous_pairs:
            row_errors.append("PO / Line is ambiguous; no Sales Orders line was chosen.")
        if entry["invoice_number_norm"] in group_errors:
            row_errors.append(group_errors[entry["invoice_number_norm"]])
        if entry["invoice_number_norm"] in existing_numbers:
            row_errors.append(f"Invoice {entry['invoice_number']} already exists.")
        if line is None:
            row_errors.append("PO / Line was not found in your authorized Operations scope.")
        elif not line.is_active:
            row_errors.append("PO Line is inactive.")
        elif line.item_id is None or line.item is None:
            row_errors.append("PO Line is not linked to Item Master.")

        if line is not None and line.item is not None and (require_nupco or "nupco_code" in entry["raw"]):
            try:
                uploaded_nupco = nupco_identifier(entry["raw"].get("nupco_code"))
                if require_nupco and not line.item.is_active:
                    raise ValueError("The matched Item Master record is inactive.")
                if uploaded_nupco not in (line.item.nupco_code,line.item.nupco_shared_code):
                    raise ValueError("NUPCO Code does not match the canonical Item linked to this PO / Line.")
            except ValueError as exc:
                row_errors.append(str(exc))

        state = None
        if line is not None and not row_errors:
            try:
                from .destination import validate_destination
                validate_destination(line)
                state = line_state(line, invoiced_qty=invoice_map.get(int(line.id), 0), tracking_snapshot=tracking_map.get(int(line.id)), opening_state=opening_map.get(int(line.id)))
                if require_nupco:
                    row_errors.extend(message for _,message in context_errors(entry['raw'], line, entry['invoice_qty']))
                mode = _invoice_mode(entry['raw'].get('invoice_mode'), opening_map.get(int(line.id)), actor_user, entry['raw'].get('reconciliation_reason'))
                result['invoice_mode'] = mode
                if mode == 'HISTORICAL':
                    historical_requested[int(line.id)] += entry['invoice_qty']
                else:
                    aggregate_requested[int(line.id)] += entry['invoice_qty']
            except InvoiceValidationError as exc:
                row_errors.append(str(exc))
        if state is not None:
            result.update(serialize_line_state(state, include_money=include_money))
            result["applied_defaults"] = "Receipt/paid: group value or No; optional references blank; context and Value from canonical PO line."
            result["line_value"] = (
                f"{canonical_line_amounts(line, entry['invoice_qty'])['total_value']:.3f}" if include_money else None
            )

    # Cross-row financial invoiceability by exact canonical Operations line ID.
    # Multiple Invoice Numbers against the same PO Line therefore consume one
    # shared draft balance and cannot collectively exceed Invoiceable Qty.
    aggregate_errors: dict[int, str] = {}
    from .commitments import source_capacity_by_line_ids
    invoice_capacity = source_capacity_by_line_ids(actor_user, tracking_map, financial=True)
    by_id = {int(candidate.id): candidate for candidate in by_pair.values()}
    for line_id, requested in aggregate_requested.items():
        line = by_id.get(int(line_id))
        if line is None:
            continue
        current = invoice_map.get(line_id, 0)
        tracking = tracking_map.get(line_id)
        remaining = max(0, invoice_capacity.get(line_id, 0))
        if requested > remaining:
            aggregate_errors[line_id] = (
                f"PO {line.order.external_po_number} / Line {line.line_number}: Invoiceable Qty {remaining:,}; "
                f"Bulk Invoice Quantity {requested:,}; exceeds by {requested - remaining:,}."
            )
    for line_id, requested in historical_requested.items():
        opening = opening_map[line_id]
        if requested > opening.unmatched_qty:
            aggregate_errors[line_id] = f'Historical Invoice Quantity {requested:,} exceeds unmatched opening Quantity {opening.unmatched_qty:,}.'
    if aggregate_errors:
        for result in result_by_row.values():
            line_id = result.get("operations_line_id")
            line_id = int(line_id) if line_id is not None else None
            if line_id in aggregate_errors:
                result["errors"].append(aggregate_errors[line_id])

    row_results = [result_by_row[idx] for idx in sorted(result_by_row)]
    errors = [
        {"row": result["row"], "message": message}
        for result in row_results for message in result.get("errors", [])
    ]
    unique_invoices = len({entry["invoice_number_norm"] for entry in prepared})
    total_value = Decimal("0.000")
    if include_money:
        for result in row_results:
            if result.get("line_value") and not result.get("errors"):
                total_value += Decimal(result["line_value"])
    return {
        "ok": not errors,
        "rows": row_results,
        "errors": errors,
        "invoice_count": unique_invoices,
        "line_count": len(rows),
        "total_value": f"{total_value:.3f}" if include_money else None,
    }


def groups_from_bulk_rows(rows: list[dict]) -> list[dict]:
    """Group repeated new invoice numbers into one Header while preserving row order.

    Invoice-level fields may be supplied once on any row in the group. Blanks on
    sibling rows inherit the explicit value; conflicting explicit values are rejected.
    """
    ordered_norms: list[str] = []
    groups: dict[str, dict] = {}
    merged_headers: dict[str, dict] = {}
    for raw in rows:
        display, norm = normalize_invoice_number(raw.get("invoice_number"))
        values = _raw_header_values(raw)
        merged_headers[norm] = _merge_bulk_header(merged_headers.get(norm, {}), values, display)
        if norm not in groups:
            ordered_norms.append(norm)
            groups[norm] = {"invoice_number": display, "lines": []}
        groups[norm]["lines"].append({
            "operations_line_id": raw.get("operations_line_id"),
            "invoice_qty": raw.get("invoice_qty"),
            "invoice_mode": raw.get("invoice_mode"),
            "reconciliation_reason": raw.get("reconciliation_reason"),
            **({"expected_item_id": raw["expected_item_id"], "expected_nupco_code": raw["expected_nupco_code"]}
               if raw.get("expected_nupco_code") is not None else {}),
            **({"upload_identity": raw["upload_identity"], "uploaded_context": raw.get("uploaded_context") or {}}
               if raw.get("upload_identity") is not None else {}),
        })
    result = []
    for norm in ordered_norms:
        group = groups[norm]
        header = merged_headers.get(norm, {})
        if header.get('invoice_date') is None:
            raise InvoiceValidationError(f"Invoice Date is required for Invoice {group['invoice_number']}. Enter the actual invoice date.")
        group.update({
            "invoice_date": header['invoice_date'],
            "receipt": header.get("receipt"),
            "asn_number": header.get("asn_number"),
            "gr_number": header.get("gr_number"),
            "sus_number": header.get("sus_number"),
            "paid": header.get("paid"),
            "payment_date": header.get("payment_date"),
            "remarks": header.get("remarks"),
        })
        result.append(group)
    return result
