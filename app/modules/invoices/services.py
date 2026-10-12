from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import joinedload

from app.core.audit import add_audit_event
from app.core.change_control import ChangeReasonError, normalize_reason
from app.extensions import db
from app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine
from app.modules.invoices.aggregates import effective_invoiced_qty_by_operations_line_ids
from app.modules.operations.models import OperationsOrder, OperationsOrderLine
from app.modules.operations.sales_scope import operations_line_scope_predicate, scope_for_user
from app.modules.operations.services import calculate_price_w_vat
from app.modules.operations.tracking_quantities import TrackingQuantitySnapshot, tracking_quantity_snapshots_by_line_ids

MONEY_QUANTUM = Decimal("0.001")
MAX_BULK_ROWS = 500


class InvoiceValidationError(ValueError):
    def __init__(self, message: str, *, errors: list[dict] | None = None):
        super().__init__(message)
        self.errors = errors or []


@dataclass(frozen=True)
class InvoiceLineState:
    line: OperationsOrderLine
    invoiced_qty: int
    remaining_qty: int
    unit_price: Decimal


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


def normalize_invoice_number(value) -> tuple[str, str]:
    display = clean_text(value, max_length=160)
    if not display:
        raise InvoiceValidationError("Invoice Number is required.")
    return display, display.upper()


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
        raise InvoiceValidationError("Invoice Qty is required.")
    if not raw.isdigit():
        raise InvoiceValidationError("Invoice Qty must be a whole positive number.")
    qty = int(raw)
    if qty <= 0:
        raise InvoiceValidationError("Invoice Qty must be greater than zero.")
    return qty


def canonical_unit_price(line: OperationsOrderLine) -> Decimal:
    if line.price_w_vat is not None:
        return Decimal(line.price_w_vat).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
    if line.price_wo_vat is not None and line.vat_rate in {0, 15}:
        derived = calculate_price_w_vat(Decimal(line.price_wo_vat), int(line.vat_rate))
        if derived is not None:
            return Decimal(derived).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
    raise InvoiceValidationError(
        f"PO {line.order.external_po_number} / Line {line.line_number} has no canonical Price W VAT. Update Operations pricing before invoicing."
    )


def calculate_line_value(qty: int, unit_price: Decimal) -> Decimal:
    return (Decimal(qty) * Decimal(unit_price)).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _effective_qty(line: OperationsOrderLine) -> int:
    # Operations quantity is the current canonical business PO-line quantity.
    # Removed lines are never invoiceable.
    return max(0, int(line.quantity or 0)) if line.is_active else 0


def invoiced_qty_by_line(line_ids: Iterable[int]) -> dict[int, int]:
    # Shared canonical ACTIVE-Invoice aggregate used by Operations Order Tracking
    # and Invoice validation; exact BIGINT Operations-line lineage only.
    return effective_invoiced_qty_by_operations_line_ids(line_ids)


def canonical_invoiced_qty(operations_line_id: int) -> int:
    """Authoritative active Invoice quantity for one Operations PO Line."""
    return int(invoiced_qty_by_line([int(operations_line_id)]).get(int(operations_line_id), 0))


def remaining_to_invoice(line: OperationsOrderLine) -> int:
    """Current invoiceable balance using the final Operations Remaining rule."""
    snap = tracking_quantity_snapshots_by_line_ids([int(line.id)]).get(int(line.id))
    return max(0, int(snap.remaining_qty if snap is not None else 0))


def line_state(
    line: OperationsOrderLine,
    *,
    invoiced_qty: int = 0,
    tracking_snapshot: TrackingQuantitySnapshot | None = None,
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
    )


def serialize_line_state(state: InvoiceLineState, *, include_money: bool = True) -> dict:
    line = state.line
    item = line.item
    price = state.unit_price
    return {
        "operations_order_id": int(line.operations_order_id),
        "operations_line_id": int(line.id),
        "po_number": line.order.external_po_number,
        "line_number": line.line_number,
        "item_id": int(line.item_id) if line.item_id is not None else None,
        "item_code": item.item_code if item else (line.item_code or ""),
        "nupco_code": item.nupco_code if item else "",
        "item_name": item.item_name if item else (line.product_description or ""),
        "item_type": item.item_type if item else (line.item_type or ""),
        "effective_qty": _effective_qty(line),
        "already_invoiced": state.invoiced_qty,
        "remaining_qty": state.remaining_qty,
        "unit_price": f"{price:.3f}" if include_money else None,
        "tender": line.tender or "",
        "hospital_store": line.hospital or "",
        "sales_rep_user_id": int(line.salesman_user_id) if line.salesman_user_id else None,
        "sales_rep": line.med_rep or (line.salesman_user.username if line.salesman_user else ""),
        "invoiceable": bool(line.is_active and line.item_id and state.remaining_qty > 0),
    }


def invoice_number_exists(invoice_number) -> bool:
    _, norm = normalize_invoice_number(invoice_number)
    return db.session.execute(select(Invoice.id).where(Invoice.invoice_number_norm == norm).limit(1)).scalar_one_or_none() is not None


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
    states: list[InvoiceLineState] = []
    for line in lines:
        if line.item_id is None:
            continue
        try:
            states.append(line_state(line, invoiced_qty=invoice_map.get(int(line.id), 0), tracking_snapshot=tracking_map.get(int(line.id))))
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
    if not scope.restricted:
        return True
    if scope.sales_role == "SALESMAN":
        return int(line.salesman_user_id or 0) == int(scope.user_id or 0)
    if line.salesman_user_id is not None:
        return int(line.salesman_user_id) in set(scope.direct_report_ids)
    return int(line.supervisor_user_id or 0) == int(scope.user_id or 0)

def _load_locked_lines(line_ids: Iterable[int]) -> dict[int, OperationsOrderLine]:
    ids = sorted({int(value) for value in line_ids})
    if not ids:
        return {}
    # Lock the exact business lines in deterministic order to prevent concurrent
    # users from both consuming the same remaining invoice quantity.
    locked = list(db.session.execute(
        select(OperationsOrderLine)
        .where(OperationsOrderLine.id.in_(ids))
        .order_by(OperationsOrderLine.id.asc())
        .with_for_update(of=OperationsOrderLine)
    ).scalars())
    # Relationships are loaded after locks are acquired; this avoids PostgreSQL
    # outer-join FOR UPDATE issues while preserving exact row locks.
    rows = list(db.session.execute(
        select(OperationsOrderLine)
        .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.salesman_user))
        .where(OperationsOrderLine.id.in_(ids))
    ).unique().scalars())
    return {int(row.id): row for row in rows if int(row.id) in {int(x.id) for x in locked}}


def save_invoice_groups(*, groups: list[dict], actor_user, bulk: bool = False) -> list[Invoice]:
    """Validate and stage one or many invoices in the current DB transaction.

    The caller commits exactly once. Any exception must be followed by rollback,
    guaranteeing normal and bulk all-or-nothing behavior.
    """
    if not groups:
        raise InvoiceValidationError("Add at least one Invoice line.")

    normalized_headers: list[dict] = []
    all_line_ids: list[int] = []
    requested_by_line: dict[int, int] = defaultdict(int)
    normalized_group_lines: list[list[dict]] = []
    for group_index, group in enumerate(groups, start=1):
        header = _header_from_payload(group)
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
            normalized_lines.append({"operations_line_id": line_id, "invoice_qty": qty})
            all_line_ids.append(line_id)
            requested_by_line[line_id] += qty
        normalized_headers.append(header)
        normalized_group_lines.append(normalized_lines)

    # Batch duplicate check. Repeated numbers inside current groups were already
    # grouped by the caller; two group objects with the same normalized number are
    # rejected to guarantee one Header per Invoice Number.
    norms = [header["invoice_number_norm"] for header in normalized_headers]
    if len(set(norms)) != len(norms):
        raise InvoiceValidationError("Repeated Invoice Number groups must be combined into one Invoice Header.")
    existing = set(db.session.execute(select(Invoice.invoice_number_norm).where(Invoice.invoice_number_norm.in_(norms))).scalars())
    if existing:
        duplicate = next(header["invoice_number"] for header in normalized_headers if header["invoice_number_norm"] in existing)
        raise InvoiceValidationError(f"Invoice number already exists: {duplicate}.")

    line_map = _load_locked_lines(all_line_ids)
    missing = sorted(set(all_line_ids) - set(line_map))
    if missing:
        raise InvoiceValidationError(f"One or more PO Lines no longer exist or are unavailable: {', '.join(map(str, missing[:5]))}.")

    sales_scope = scope_for_user(actor_user)
    for line in line_map.values():
        if not _can_access_line_with_scope(sales_scope, line):
            raise InvoiceValidationError("One or more PO Lines are outside your authorized Sales scope.")
        if not line.is_active:
            raise InvoiceValidationError(f"PO {line.order.external_po_number} / Line {line.line_number} is inactive.")
        if line.item_id is None or line.item is None:
            raise InvoiceValidationError(f"PO {line.order.external_po_number} / Line {line.line_number} is not linked to Item Master.")

    existing_qty = invoiced_qty_by_line(line_map.keys())
    tracking_map = tracking_quantity_snapshots_by_line_ids(line_map.keys())
    for line_id, requested in requested_by_line.items():
        line = line_map[line_id]
        effective = _effective_qty(line)
        current = existing_qty.get(line_id, 0)
        tracking = tracking_map.get(line_id)
        remaining = max(0, int(tracking.remaining_qty if tracking is not None else (effective - current)))
        if requested > remaining:
            raise InvoiceValidationError(
                f"PO {line.order.external_po_number} / Line {line.line_number}: Remaining Qty is {remaining:,}; requested Invoice Qty is {requested:,}."
            )
        # Resolve/validate price before any Header is flushed.
        canonical_unit_price(line)

    created: list[Invoice] = []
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
            price = canonical_unit_price(line)
            value = calculate_line_value(qty, price)
            total += value
            db.session.add(InvoiceLine(
                invoice_id=invoice.id,
                operations_order_id=line.operations_order_id,
                operations_order_line_id=line.id,
                item_id=line.item_id,
                # Procurement lineage intentionally remains NULL unless a real FK
                # exists; never infer it from the business PO string.
                purchase_order_id=None,
                purchase_order_line_id=None,
                invoice_qty=qty,
                unit_price=price,
                line_value=value,
                tender_snapshot=optional_text(line.tender, max_length=180),
                hospital_store_snapshot=optional_text(line.hospital, max_length=300),
                sales_rep_user_id=line.salesman_user_id,
                sales_rep_name_snapshot=optional_text(
                    line.med_rep or (line.salesman_user.username if line.salesman_user is not None else None),
                    max_length=200,
                ),
            ))
        add_audit_event(
            module="INVOICES",
            action="INVOICE_CREATED",
            entity_type="Invoice",
            entity_id=invoice.id,
            reference=invoice.invoice_number,
            summary=f"Invoice {invoice.invoice_number} created with {len(rows)} line(s).",
            metadata={"line_count": len(rows), "total_value": f"{total.quantize(MONEY_QUANTUM):.3f}", "bulk": bool(bulk)},
            actor_id=int(actor_user.id),
        )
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
    return created


def update_invoice_header(*, invoice_id: int, actor_id: int, payload: dict) -> Invoice:
    invoice = db.session.execute(select(Invoice).where(Invoice.id == invoice_id).with_for_update()).scalar_one_or_none()
    if invoice is None:
        raise InvoiceValidationError("Invoice was not found.")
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
            raise InvoiceValidationError(f"Conflicting header values for Invoice {invoice_number}.")
        merged[key] = value
    return merged


def resolve_bulk_po_lines(rows: list[dict], *, actor_user, include_money: bool = True) -> dict:
    """Resolve only PO + Line in one batched committed lookup.

    This is the first phase of the high-speed bulk workflow. Invoice Number and
    Qty are intentionally not required yet. No per-keystroke queries occur.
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
            state = line_state(line, invoiced_qty=invoice_map.get(int(line.id), 0), tracking_snapshot=tracking_map.get(int(line.id)))
            result.update(serialize_line_state(state, include_money=include_money))
            result["resolved"] = True
        except InvoiceValidationError as exc:
            result["errors"].append(str(exc))
    row_results = [results[idx] for idx in sorted(results)]
    errors = [{"row": row["row"], "message": message} for row in row_results for message in row.get("errors", [])]
    return {"ok": not errors, "rows": row_results, "errors": errors, "line_count": len(rows)}


def resolve_bulk_rows(rows: list[dict], *, actor_user, include_money: bool = True) -> dict:
    if not isinstance(rows, list) or not rows:
        raise InvoiceValidationError("Paste or enter at least one bulk row.")
    if len(rows) > MAX_BULK_ROWS:
        raise InvoiceValidationError(f"Bulk Entry supports up to {MAX_BULK_ROWS} rows per submission.")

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
    if pair_keys:
        stmt = (
            select(OperationsOrderLine)
            .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
            .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.salesman_user))
            .where(tuple_(OperationsOrder.external_po_number, OperationsOrderLine.line_number).in_(sorted(pair_keys)))
        )
        scope_pred = operations_line_scope_predicate(actor_user)
        if scope_pred is not None:
            stmt = stmt.where(scope_pred)
        resolved_lines = list(db.session.execute(stmt).unique().scalars())

    by_pair = {(line.order.external_po_number, line.line_number): line for line in resolved_lines}
    existing_numbers: set[str] = set()
    if invoice_norms:
        existing_numbers = set(db.session.execute(
            select(Invoice.invoice_number_norm).where(Invoice.invoice_number_norm.in_(sorted(invoice_norms)))
        ).scalars())
    invoice_map = invoiced_qty_by_line(line.id for line in resolved_lines)
    tracking_map = tracking_quantity_snapshots_by_line_ids(line.id for line in resolved_lines)

    aggregate_requested: dict[int, int] = defaultdict(int)
    for entry in prepared:
        result = result_by_row[entry["row"]]
        row_errors = result["errors"]
        line = by_pair.get((entry["po_number"], entry["line_number"]))
        if entry["invoice_number_norm"] in existing_numbers:
            row_errors.append(f"Invoice {entry['invoice_number']} already exists.")
        if line is None:
            row_errors.append("PO / Line was not found in your authorized Operations scope.")
        elif not line.is_active:
            row_errors.append("PO Line is inactive.")
        elif line.item_id is None or line.item is None:
            row_errors.append("PO Line is not linked to Item Master.")

        state = None
        if line is not None and not row_errors:
            try:
                state = line_state(line, invoiced_qty=invoice_map.get(int(line.id), 0), tracking_snapshot=tracking_map.get(int(line.id)))
                aggregate_requested[int(line.id)] += entry["invoice_qty"]
            except InvoiceValidationError as exc:
                row_errors.append(str(exc))
        if state is not None:
            result.update(serialize_line_state(state, include_money=include_money))
            result["line_value"] = (
                f"{calculate_line_value(entry['invoice_qty'], state.unit_price):.3f}" if include_money else None
            )

    # Cross-row aggregate remaining check by exact canonical Operations line ID.
    # Multiple Invoice Numbers against the same PO Line therefore consume one
    # shared draft balance and cannot collectively exceed Remaining Qty.
    aggregate_errors: dict[int, str] = {}
    by_id = {int(candidate.id): candidate for candidate in by_pair.values()}
    for line_id, requested in aggregate_requested.items():
        line = by_id.get(int(line_id))
        if line is None:
            continue
        current = invoice_map.get(line_id, 0)
        tracking = tracking_map.get(line_id)
        remaining = max(0, int(tracking.remaining_qty if tracking is not None else (_effective_qty(line) - current)))
        if requested > remaining:
            aggregate_errors[line_id] = (
                f"PO {line.order.external_po_number} / Line {line.line_number}: Remaining Qty {remaining:,}; "
                f"Bulk Invoice Qty {requested:,}; exceeds by {requested - remaining:,}."
            )
    if aggregate_errors:
        for result in result_by_row.values():
            line_id = result.get("operations_line_id")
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
        })
    result = []
    for norm in ordered_norms:
        group = groups[norm]
        header = merged_headers.get(norm, {})
        group.update({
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
