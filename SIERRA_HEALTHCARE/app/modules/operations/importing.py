from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
import math
import re
from typing import Iterable

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.utils import get_column_letter
from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.import_identifiers import nupco_identifier
from SIERRA_HEALTHCARE.app.core.quantity_labels import quantity_header_key
from SIERRA_HEALTHCARE.app.core.upload_contracts import (checked_xlsx, identifier, literal, excel_date, MAX_XLSX_ROWS, MAX_XLSX_COLUMNS)
from SIERRA_HEALTHCARE.app.core.excel import configure_report_calculation
from SIERRA_HEALTHCARE.app.modules.po_types.services import type_options, resolve_upload_types
from SIERRA_HEALTHCARE.app.modules.po_types.presentation import normalize_name, POTypeValidationError
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.columns import OPERATIONS_COLUMNS, OperationsColumn
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.services import MONEY_QUANTUM, OperationsValidationError, calculate_price_w_vat

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_ERROR_ROWS_RETURNED = 200

TOTAL_KEYS = (
    "total_price", "total_price_on_hold", "total_price_booked", "total_price_delivered", "total_price_remaining",
)
QUANTITY_KEYS = ("quantity", "on_hold", "booked", "delivered", "remaining")
PRICE_KEYS = ("price_wo_vat", "price_w_vat")
DATE_KEYS = ("schedule_date",)
CODE_KEYS = ("po_number", "line_number", "nupco_code", "item_code", "moh_code", "hospital_code", "hospital_internal_po", "tender")
REQUIRED_HEADER_KEYS = {"po_number", "line_number", "nupco_code", "quantity", "vat_rate"}
DERIVED_INPUT_KEYS = {"doe_qty", "product_description", "item_code", "price_w_vat", "invoiced_qty", "booked", "on_hold", "delivered", "remaining", "total_price", "total_price_on_hold", "total_price_booked", "total_price_delivered", "total_price_remaining", "update_date"}
OPTIONAL_HEADER_KEYS = {c.key for c in OPERATIONS_COLUMNS} - REQUIRED_HEADER_KEYS  # legacy/current compatibility; Update Date is system-controlled

TEXT_LENGTHS = {
    "po_number": 120, "line_number": 80, "nupco_code": 160, "item_code": 160, "product_description": 500,
    "item_type": 120, "area": 180, "type": 180, "po_type": 120, "hospital": 300, "delivery_location": 300, "moh_code": 160,
    "hospital_code": 160, "hospital_internal_po": 180, "facility_name": 200, "tender": 180, "supervisor": 200, "med_rep": 200,
}


def _header_key(value) -> str:
    return quantity_header_key(str(value or "").replace("*", ""))


_HEADER_ALIASES: dict[str, str] = {_header_key(column.label): column.key for column in OPERATIONS_COLUMNS}
_HEADER_ALIASES.update({
    "po line number": "line_number", "po line": "line_number",
    "order quantity": "quantity", "quantity": "quantity", "unit price": "price_wo_vat",
    "sales representative": "med_rep", "sales rep": "med_rep",
    "type": "type",
    "po type": "po_type",
    "price with vat": "price_w_vat",
    "hospiytal": "hospital",
    "hospital": "hospital",
    "item type": "item_type",
    "supervisor": "supervisor",
    "product description": "product_description",
    "product name": "product_description",
    "item name": "product_description",
    "vat": "vat_rate",
    "vat %": "vat_rate",
    "vat rate": "vat_rate",
    "remaining": "remaining", "remaining quantity": "remaining",
    "po qty": "quantity", "po quantity": "quantity",
    "line type": "line_type", "adjustment type": "line_type",
    "value": "entry_value", "penalty value": "entry_value",
    "vat amount": "vat_amount",
    "description": "adjustment_description", "penalty description": "adjustment_description",
})
# The old Qty spelling and the displayed Quantity spelling resolve identically.
_HEADER_ALIASES = {_header_key(label): key for label, key in _HEADER_ALIASES.items()}


@dataclass(frozen=True)
class ImportError:
    excel_row: int
    column: str
    value: str
    reason: str

    def as_dict(self) -> dict:
        return {"row": self.excel_row, "column": self.column, "value": self.value, "reason": self.reason}


@dataclass
class ImportValidation:
    rows_found: int
    rows: list[dict]
    errors: list[ImportError]

    @property
    def valid_count(self) -> int:
        return len(self.rows)

    @property
    def error_count(self) -> int:
        return len(self.errors)

    @property
    def is_valid(self) -> bool:
        return self.rows_found > 0 and not self.errors and self.valid_count == self.rows_found

    def response_payload(self) -> dict:
        shown = self.errors[:MAX_ERROR_ROWS_RETURNED]
        return {
            "ok": True,
            "valid": self.is_valid,
            "rows_found": self.rows_found,
            "valid_rows": self.valid_count if not self.errors else max(0, self.rows_found - len({e.excel_row for e in self.errors if e.excel_row > 1})),
            "error_count": self.error_count,
            "errors": [error.as_dict() for error in shown],
            "errors_truncated": len(shown) < len(self.errors),
            "preview": [{"row": row["excel_row"], "po_number": row.get("po_number"),
                         "line_number": row.get("line_number"), "po_type": row.get("po_type") or "Not Assigned",
                         "nupco_code": row.get("nupco_code"), "item_name": row.get("product_description"), "item_code": row.get("item_code"),
                         "price_wo_vat": str(row["price_wo_vat"]) if row.get("price_wo_vat") is not None else "",
                         "vat_rate": row.get("vat_rate"),
                         "price_w_vat": str(row["price_w_vat"]) if row.get("price_w_vat") is not None else ""}
                        for row in self.rows[:100]],
            "preview_truncated": len(self.rows) > 100,
        }


def _display_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _zero_pad_width(number_format: str | None) -> int | None:
    fmt = str(number_format or "").split(";", 1)[0].strip().replace("\\", "").replace('"', "")
    return len(fmt) if re.fullmatch(r"0+", fmt) else None


def _identifier_from_cell(cell, label: str) -> str | None:
    try:
        return identifier(cell, label)
    except ValueError as exc:
        raise OperationsValidationError(str(exc)) from exc


def _text_from_cell(cell) -> str | None:
    value = cell.value
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value).strip()
    return text or None


def _decimal_from_cell(cell, label: str) -> Decimal | None:
    value = cell.value
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise OperationsValidationError(f"{label} must be a valid number.")
    try:
        number = Decimal(str(value).strip().replace(",", ""))
    except (InvalidOperation, ValueError):
        raise OperationsValidationError(f"{label} must be a valid number.") from None
    if not number.is_finite() or number < 0:
        raise OperationsValidationError(f"{label} cannot be negative.")
    if number > Decimal("999999999999999.999"):
        raise OperationsValidationError(f"{label} is too large.")
    return number.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _quantity_from_cell(cell, label: str) -> int | None:
    value = cell.value
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise OperationsValidationError(f"{label} must be a whole number.")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise OperationsValidationError(f"{label} must be a whole number.")
        number = int(value)
    else:
        text = str(value).strip().replace(",", "")
        if not re.fullmatch(r"\d+", text):
            raise OperationsValidationError(f"{label} must be a whole number.")
        number = int(text)
    if number < 0:
        raise OperationsValidationError(f"{label} cannot be negative.")
    if number > 2147483647:
        raise OperationsValidationError(f"{label} exceeds the supported whole-number range.")
    return number


def _vat_from_cell(cell) -> int | None:
    value = cell.value
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = str(value).strip().replace("%", "")
    try:
        number = Decimal(text)
        if isinstance(value, (int, float, Decimal)) and "%" in str(cell.number_format):
            number *= 100
    except (InvalidOperation, ValueError):
        raise OperationsValidationError("VAT % must be either 15 or 0.") from None
    if number == Decimal("15"):
        return 15
    if number == Decimal("0"):
        return 0
    raise OperationsValidationError("VAT % must be either 15 or 0.")


def _date_from_cell(cell, label: str) -> date | None:
    try:
        return excel_date(cell, label)
    except ValueError as exc:
        raise OperationsValidationError(str(exc)) from exc


def _text_with_limit(cell, label: str, max_length: int | None = None, *, identifier: bool = False) -> str | None:
    value = _identifier_from_cell(cell, label) if identifier else _text_from_cell(cell)
    if value and max_length and len(value) > max_length:
        raise OperationsValidationError(f"{label} must be {max_length} characters or fewer.")
    return value


def _chunks(values: list, size: int = 500) -> Iterable[list]:
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _existing_line_keys(po_numbers: Iterable[str]) -> set[tuple[str, str]]:
    values = sorted(set(po_numbers))
    existing: set[tuple[str, str]] = set()
    for chunk in _chunks(values):
        rows = db.session.execute(
            select(OperationsOrder.external_po_number, OperationsOrderLine.line_number)
            .join(OperationsOrderLine, OperationsOrderLine.operations_order_id == OperationsOrder.id)
            .where(OperationsOrder.external_po_number.in_(chunk))
        ).all()
        existing.update((str(po), str(line)) for po, line in rows)
    return existing


def _header_mapping(ws) -> tuple[int, dict[str, int], list[ImportError]]:
    required_keys = REQUIRED_HEADER_KEYS
    best_row = 1
    best_mapping: dict[str, int] = {}
    best_unknown: list[ImportError] = []
    for row_number, header_cells in enumerate(ws.iter_rows(min_row=1, max_row=min(ws.max_row or 1, 12)), start=1):
        mapping: dict[str, int] = {}
        unknown: list[ImportError] = []
        for index, cell in enumerate(header_cells):
            raw = str(cell.value or "").strip()
            if not raw:
                continue
            normalized_header = _header_key(raw)
            if normalized_header == "id":
                continue  # internal ID never controls import matching or persistence
            key = _HEADER_ALIASES.get(normalized_header)
            if key is None:
                unknown.append(ImportError(row_number, raw, raw, "Unexpected column. Use the supported Operations import format."))
                continue
            if key in mapping:
                label = next((c.label for c in OPERATIONS_COLUMNS if c.key == key), raw)
                unknown.append(ImportError(row_number, raw, raw, f"Duplicate header for {label}."))
                continue
            mapping[key] = index
        if len(mapping) > len(best_mapping):
            best_row, best_mapping, best_unknown = row_number, mapping, unknown
        if required_keys.issubset(mapping):
            best_row, best_mapping, best_unknown = row_number, mapping, unknown
            break

    errors: list[ImportError] = []
    if "type" in best_mapping:
        return best_row, best_mapping, [ImportError(best_row, "Template Version", "", 
            "Outdated Operations template. Download the current PO Type template: PO TYPE follows LINE NUMBER; TYPE and PRICE W VAT are not input columns. Existing records are unchanged.")]
    for column in OPERATIONS_COLUMNS:
        if column.key not in REQUIRED_HEADER_KEYS:
            continue
        if column.key not in best_mapping:
            errors.append(ImportError(best_row, column.label, "", f"Required header {column.label} is missing."))
    if required_keys.issubset(best_mapping):
        errors.extend(best_unknown)
    return best_row, best_mapping, errors


def _infer_or_validate_vat(parsed: dict, excel_row: int, errors: list[ImportError], vat_was_present: bool) -> None:
    """Keep the existing unit-price meaning and existing 3-decimal rounding."""
    price_wo = parsed.get("price_wo_vat")
    vat_rate = parsed.get("vat_rate") if vat_was_present else None
    if vat_rate is None:
        errors.append(ImportError(excel_row, "VAT %", "", "VAT % must be explicitly selected as 0 or 15. No VAT rate is assumed."))
        return
    parsed["price_w_vat"] = calculate_price_w_vat(price_wo, vat_rate)
    if parsed["price_w_vat"] is not None and parsed["price_w_vat"] > Decimal("999999999999999.999"):
        errors.append(ImportError(excel_row, "Price W VAT", "", "Calculated unit price exceeds the supported monetary precision."))


def _validate_derived_values(row, supplied, excel_row, errors):
    """Validate legacy report columns, never persist independent workflow totals."""
    qty = int(row.get("quantity") or 0)
    remaining = row.get("imported_remaining_qty")
    remaining = qty - int(row.get('opening_delivered_qty') or 0) if remaining is None else int(remaining)
    invoiced = row.get("historical_invoiced_qty")
    invoiced = 0 if invoiced is None else int(invoiced)
    price = row.get("price_w_vat")
    penalty = row.get('line_type') == 'PENALTY'
    total = row.get('adjustment_value') if penalty else (price * qty).quantize(MONEY_QUANTUM) if price is not None else None
    expected = {"doe_qty": 0, "booked": 0, "on_hold": 0, "delivered": int(row.get('opening_delivered_qty') or 0),
                "invoiced_qty": invoiced, "price_w_vat": price, "total_price": total,
                "total_price_remaining": (price * remaining).quantize(MONEY_QUANTUM) if price is not None else None,
                "total_price_booked": Decimal("0.000"),
                "total_price_delivered": (price * int(row.get('opening_delivered_qty') or 0)).quantize(MONEY_QUANTUM) if price is not None else None,
                "total_price_on_hold": Decimal("0.000")}
    # Remaining itself is the historical snapshot input, NOT a derived column.
    for key, actual in supplied.items():
        if actual is None or key not in expected:
            continue
        value = expected[key]
        if value is None or actual != value:
            label = next((c.label for c in OPERATIONS_COLUMNS if c.key == key), key)
            errors.append(ImportError(excel_row, label, str(actual),
                f"Read-only {label} conflicts with the calculated opening value ({value if value is not None else 'unit price missing'}). "
                "Use QUANTITY and REMAINING QUANTITY for the historical snapshot; workflow counters cannot be imported."))


def _resolve_po_types(rows: list[dict], row_errors: dict[int, list[ImportError]]) -> None:
    valid = []
    for row in rows:
        try:
            if row.get("po_type"):
                row["po_type"] = normalize_name(row["po_type"])
            valid.append(row)
        except POTypeValidationError as exc:
            row_errors.setdefault(row["excel_row"], []).append(ImportError(row["excel_row"], "PO Type", str(row.get("po_type") or ""), str(exc)))
    resolved, errors = resolve_upload_types(valid)
    for row in valid:
        key = str(row.get("po_type") or "").lower()
        if key in errors:
            row_errors.setdefault(row["excel_row"], []).append(ImportError(row["excel_row"], "PO Type", row["po_type"], errors[key]))
        else:
            po_type = resolved.get(key)
            row["po_type_id"] = po_type.id if po_type else None
            row["po_type"] = po_type.name if po_type else None
            # New-row legacy compatibility snapshot used by existing Booking code.
            row["type"] = po_type.name if po_type else None


def _resolve_items(rows: list[dict], row_errors: dict[int, list[ImportError]]) -> None:
    codes = sorted({str(row.get("nupco_code") or "").strip() for row in rows if row.get("nupco_code")})
    by_nupco: dict[str, list[Item]] = defaultdict(list)
    for chunk in _chunks(codes):
        for item in db.session.execute(select(Item).where(Item.nupco_code.in_(chunk))).scalars():
            by_nupco[str(item.nupco_code)].append(item)
    for row in rows:
        excel_row = row["excel_row"]
        try:
            nupco = nupco_identifier(row.get("nupco_code"))
            matches = by_nupco.get(nupco, [])
            if not matches:
                raise ValueError(f"NUPCO {nupco} is not registered in Item Master.")
            active = [item for item in matches if item.is_active]
            if not active:
                raise ValueError("The matching Item Master record is inactive.")
            if len(active) != 1:
                raise ValueError("NUPCO Code is ambiguous in Item Master. Resolve the canonical master conflict before importing; no Item is chosen arbitrarily.")
            item = active[0]
            supplied_type = ' '.join(str(row.get('item_type') or '').strip().casefold().split())
            canonical_type = ' '.join(str(item.item_type or '').strip().casefold().split())
            if supplied_type and supplied_type != canonical_type:
                raise ValueError('Item Type does not match the canonical NUPCO Item Master record. Leave Item Type blank to derive it.')
            # An optional legacy name is never an identifier and cannot override the master.
            row.update(item_id=int(item.id), nupco_code=str(item.nupco_code),
                       item_code=item.item_code, product_description=item.item_name, item_type=item.item_type)
        except ValueError as exc:
            row_errors.setdefault(excel_row, []).append(ImportError(excel_row, "NUPCO Code", str(row.get("nupco_code") or ""), str(exc)))


def validate_operations_workbook(file_bytes: bytes, *, check_database: bool = True) -> ImportValidation:
    try:
        wb = load_workbook(BytesIO(checked_xlsx(file_bytes)), read_only=True, data_only=False, keep_links=False)
    except Exception as exc:
        return ImportValidation(0, [], [ImportError(1, "Workbook", "", f"Unable to read the .xlsx file: {exc}")])

    try:
        ws = wb.active
        if (ws.max_column or 0) > MAX_XLSX_COLUMNS or (ws.max_row or 0) > MAX_XLSX_ROWS + 12:
            return ImportValidation(0, [], [ImportError(1, "Workbook", "", "Upload at most 10,000 data rows and 64 columns per workbook.")])
        header_row, mapping, header_errors = _header_mapping(ws)
        if header_errors:
            return ImportValidation(0, [], header_errors)

        rows: list[dict] = []
        row_errors: dict[int, list[ImportError]] = {}
        row_keys: list[tuple[int, tuple[str, str]]] = []
        rows_found = 0

        for excel_row, cells in enumerate(ws.iter_rows(min_row=header_row + 1), start=header_row + 1):
            def cell_for(key: str):
                index = mapping[key]
                return cells[index] if index < len(cells) else ws.cell(row=excel_row, column=index + 1)

            if all((cells[index].value if index < len(cells) else None) in (None, "") for index in mapping.values()):
                continue
            po_cell = cell_for("po_number")
            line_cell = cell_for("line_number")
            if header_row > 1 and str(po_cell.value or "").strip().upper() == "TOTAL" and line_cell.value in (None, ""):
                continue

            rows_found += 1
            if rows_found > MAX_XLSX_ROWS:
                return ImportValidation(rows_found, [], [ImportError(excel_row, "Workbook", "", "Upload at most 10,000 rows per workbook.")])
            from SIERRA_HEALTHCARE.app.modules.historical_openings.importing import parse_cells
            parsed, messages = parse_cells(cells, mapping, excel_row)
            errors = [ImportError(e['row'], e['column'], e['value'], e['reason']) for e in messages]

            if parsed.get("po_number") and parsed.get("line_number"):
                row_keys.append((excel_row, (parsed["po_number"], parsed["line_number"])))
            if errors:
                row_errors[excel_row] = errors
            rows.append(parsed)
    finally:
        wb.close()

    counts = Counter(key for _, key in row_keys)
    for excel_row, key in row_keys:
        if counts[key] > 1:
            row_errors.setdefault(excel_row, []).append(
                ImportError(excel_row, "PO Number + Line Number", f"{key[0]} / {key[1]}", "Duplicate PO Number + Line Number in this workbook.")
            )

    _resolve_items(rows, row_errors)
    _resolve_po_types(rows, row_errors)

    if check_database:
        from SIERRA_HEALTHCARE.app.modules.operations.upload_sales import resolve_sales_rows
        resolve_sales_rows(rows, row_errors, ImportError)
        candidate_pos = [row.get("po_number") for row in rows if row.get("po_number")]
        existing = _existing_line_keys(candidate_pos)
        for row in rows:
            key = (row.get("po_number"), row.get("line_number"))
            if key[0] and key[1] and key in existing:
                row_errors.setdefault(row["excel_row"], []).append(
                    ImportError(row["excel_row"], "PO Number + Line Number", f"{key[0]} / {key[1]}", "Already Exists in Operations Sales Orders.")
                )

    all_errors = [error for excel_row in sorted(row_errors) for error in row_errors[excel_row]]
    valid_rows = [row for row in rows if row["excel_row"] not in row_errors]
    if rows_found == 0:
        all_errors.append(ImportError(2, "Workbook", "", "No Operations data rows were found."))
    return ImportValidation(rows_found, valid_rows, all_errors)


def import_operations_rows(rows: list[dict], *, actor_id: int, filename: str) -> dict:
    if any(row.get(field) not in (None, '') for row in rows for field in ('delivery_mode', 'facility_type', 'facility_type_id')):
        raise OperationsValidationError('Delivery Mode and Facility Type must be assigned through Sales PO details, not this Excel import.')
    if any(row.get('imported_remaining_qty') is not None or row.get('line_type') == 'PENALTY' for row in rows):
        raise OperationsValidationError('Historical/penalty entries require the durable Sales Orders preview and confirmation workflow.')
    if not rows:
        raise OperationsValidationError("No valid Operations rows are available to import.")

    # Final service boundary rejects duplicate/invalid canonical line identities.
    if len(rows) > MAX_XLSX_ROWS:
        raise OperationsValidationError('Upload at most 10,000 rows per workbook.')
    seen = set()
    for row in rows:
        key = (str(row.get('po_number') or ''), str(row.get('line_number') or ''))
        qty = row.get('quantity')
        if not all(key) or key in seen or type(qty) is not int or qty <= 0 or qty > 2147483647:
            raise OperationsValidationError('Invalid or duplicate PO / Line identity or quantity. Validate the workbook again.')
        seen.add(key)
    # Reject direct service use that bypasses workbook identity/quantity rules.
    from SIERRA_HEALTHCARE.app.modules.operations.upload_sales import resolve_sales_rows
    sales_errors = {}
    resolve_sales_rows(rows, sales_errors, ImportError, lock=True)
    if sales_errors:
        raise OperationsValidationError(next(iter(sales_errors.values()))[0].reason)
    resolved_types, type_errors = resolve_upload_types(rows, lock=True)
    if type_errors:
        raise OperationsValidationError("PO Type selections changed. Validate the workbook again: " + next(iter(type_errors.values())))
    for row in rows:
        selected = resolved_types.get(str(row.get("po_type") or "").lower())
        if (selected.id if selected else None) != row.get("po_type_id"):
            raise OperationsValidationError("PO Type identity changed. Validate the workbook again.")
        # Recompute inside commit boundary; never trust a posted derived price.
        row["price_w_vat"] = calculate_price_w_vat(row.get("price_wo_vat"), row.get("vat_rate"))
        row["type"] = selected.name if selected else None
    po_numbers = sorted({str(row["po_number"]) for row in rows})
    existing_orders: dict[str, OperationsOrder] = {}
    for chunk in _chunks(po_numbers):
        for order in db.session.execute(select(OperationsOrder).where(OperationsOrder.external_po_number.in_(chunk)).order_by(OperationsOrder.id).with_for_update().execution_options(populate_existing=True)).scalars():
            existing_orders[order.external_po_number] = order

    existing_keys = _existing_line_keys(po_numbers)
    requested_keys = {(str(row["po_number"]), str(row["line_number"])) for row in rows}
    collision = existing_keys.intersection(requested_keys)
    if collision:
        po, line = sorted(collision)[0]
        raise OperationsValidationError(f"PO {po} / Line {line} already exists. Revalidate the workbook before importing.")

    item_ids = sorted({int(row["item_id"]) for row in rows})
    current_items = {}
    for chunk in _chunks(item_ids):
        for item in db.session.execute(select(Item).where(Item.id.in_(chunk))
                .order_by(Item.id).with_for_update().execution_options(populate_existing=True)).scalars():
            current_items[int(item.id)] = item
    for row in rows:
        item = current_items.get(int(row["item_id"]))
        if (not item or not item.is_active or str(item.nupco_code or "") != str(row.get("nupco_code") or "")
                or item.item_code != row.get("item_code")):
            raise OperationsValidationError("Item identity changed after validation. Validate the workbook again.")
        row["product_description"] = item.item_name
        row["item_type"] = item.item_type

    new_parent_count = 0
    for po_number in po_numbers:
        if po_number not in existing_orders:
            order = OperationsOrder(operations_ref=next_reference("OPS"), external_po_number=po_number, created_by=actor_id, updated_by=actor_id)
            db.session.add(order)
            existing_orders[po_number] = order
            new_parent_count += 1
    db.session.flush()

    allowed_line_fields = {
        "line_number", "item_id", "item_code", "product_description", "item_type", "area", "type", "po_type_id", "hospital", "delivery_location",
        "schedule_date", "price_wo_vat", "vat_rate", "price_w_vat", "quantity", "on_hold", "booked", "delivered",
        "remaining", "moh_code", "hospital_code", "hospital_internal_po", "tender", "remarks",
        "supervisor", "med_rep", "supervisor_user_id", "salesman_user_id",
    }
    created_lines: list[OperationsOrderLine] = []
    for row in rows:
        order = existing_orders[str(row["po_number"])]
        values = {key: row.get(key) for key in allowed_line_fields}
        opening = int(row.get('opening_delivered_qty') or 0)
        if opening > int(row.get('quantity') or 0):
            raise OperationsValidationError('Delivered Quantity cannot exceed ordered QTY.')
        values.update(delivered=opening, opening_delivered_qty=opening, remaining=int(row['quantity']) - opening)
        line = OperationsOrderLine(operations_order_id=order.id, **values)
        order.updated_by = actor_id
        db.session.add(line)
        created_lines.append(line)

    db.session.flush()
    add_audit_event(
        module="operations",
        action="operations_excel_import",
        summary=f"Imported {len(created_lines)} Operations line(s) from Excel.",
        entity_type="operations_excel_import",
        metadata={"file_name": filename, "rows_imported": len(created_lines), "po_count": len(po_numbers), "new_parent_count": new_parent_count},
        actor_id=actor_id,
    )
    return {"rows_imported": len(created_lines), "po_count": len(po_numbers), "new_parent_count": new_parent_count}


def operations_template_columns():
    """The official upload headings, shared by the template and patch parser."""
    template_columns = [column for column in OPERATIONS_COLUMNS if column.importable and column.key not in DERIVED_INPUT_KEYS]
    # Import-only snapshot input; normal table Remaining remains derived/read-only.
    remaining_column = next(c for c in OPERATIONS_COLUMNS if c.key == "remaining")
    template_columns.insert(next(i for i,c in enumerate(template_columns) if c.key == "quantity") + 1, remaining_column)
    # Independent adjustment VALUE and description are input-only; normal rows do
    # not need them. Existing columns stay in their established order.
    template_columns.extend([
        OperationsColumn('entry_value', 'VALUE', numeric=True, money=True),
        OperationsColumn('vat_amount', 'VAT AMOUNT', numeric=True, money=True),
        OperationsColumn('adjustment_description', 'PENALTY DESCRIPTION', long_text=True),
    ])
    return tuple(template_columns)


def operations_template_bytes() -> BytesIO:
    wb = Workbook()
    configure_report_calculation(wb)
    ws = wb.active
    ws.title = "Operations Sales Orders"
    ws.sheet_view.showGridLines = False
    template_columns = operations_template_columns()
    headers = [column.label for column in template_columns]
    ws.append(headers)

    header_fill = PatternFill("solid", fgColor="1F2A44")
    for cell in ws[1]:
        cell.font = Font(color="FFFFFF", bold=True, size=10)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 32
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}1"

    width_by_key = {
        "po_number": 18, "line_number": 14, "po_type": 24, "nupco_code": 18, "item_code": 18, "product_description": 34, "item_type": 14,
        "area": 18, "type": 16, "hospital": 28, "delivery_location": 32, "schedule_date": 16, "price_wo_vat": 16, "vat_rate": 11,
        "price_w_vat": 16, "quantity": 13, "on_hold": 13, "booked": 13, "delivered": 13, "remaining": 13,
        "total_price": 18, "total_price_on_hold": 20, "total_price_booked": 20, "total_price_delivered": 21,
        "total_price_remaining": 21, "moh_code": 17, "hospital_code": 18, "hospital_internal_po": 22,
        "tender": 18, "update_date": 16, "remarks": 34, "supervisor": 20, "med_rep": 20,
    }
    for index, column in enumerate(template_columns, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width_by_key.get(column.key, 16)
        if column.key in CODE_KEYS:
            ws.column_dimensions[get_column_letter(index)].number_format = "@"

    from openpyxl.comments import Comment
    for index, column in enumerate(template_columns, 1):
        key = column.key
        requirement = ('Required identification header. ' if key in {'po_number','line_number','nupco_code'} else
                       'Optional for existing-line updates; required for new NORMAL rows. ' if key in {'quantity','vat_rate'} else
                       'Optional. ')
        ws.cell(1,index).comment = Comment(requirement +
            ('Existing line: requested live Remaining target. The preview shows any necessary QUANTITY adjustment; both supplied QUANTITY and Remaining must agree with current commitments. New line: historical opening snapshot; blank means no opening, zero is a value, negative records historical over-invoicing. Never a direct calculated-column overwrite.' if key == 'remaining' else
             'NORMAL by default. Select PENALTY explicitly for a negative financial adjustment with zero quantity and zero VAT.' if key == 'line_type' else
             'For PENALTY: required negative signed adjustment, entered independently. For NORMAL: optional verification of QUANTITY × Unit Price With VAT.' if key == 'entry_value' else
             'PENALTY: blank means zero VAT. NORMAL: optional verification of calculated line VAT amount.' if key == 'vat_amount' else
             'Required for PENALTY, up to 500 characters. Leave blank for NORMAL.' if key == 'adjustment_description' else
             'Delivery Type preserves the former Hospital field. Older official Hospital headings remain accepted; include only one of Hospital or Delivery Type. Blank means no change for an existing line; [CLEAR] deliberately clears it.' if key == 'hospital' else
             'Optional delivery destination, up to 300 characters, independent of Delivery Type. Existing-line omitted/blank means no change; [CLEAR] deliberately clears it. Historical blanks are not copied from another field.' if key == 'delivery_location' else
             'Identifier: use Text and preserve leading zeros.' if key in CODE_KEYS else
             'Use an Excel date or YYYY-MM-DD. Existing-line blank means no change; [CLEAR] deliberately clears it.' if key in DATE_KEYS else
             'Select an active canonical Sales account. Med Rep accepts Salesmen and Supervisors; the relationship must match. For existing lines, omitted/blank counterparts retain their canonical IDs; include both columns to change teams. [CLEAR] is deliberate and must leave a valid pair. New-line assignment inference remains supported.' if key in {'supervisor','med_rep'} else
             'Existing-line blank means no change; [CLEAR] removes the assignment. New-line blank leaves PO Type unassigned. Supplied names must match active PO Type Master.' if key=='po_type' else
             'Item Master controls Item Type; a supplied mismatch is rejected.' if key=='item_type' else
             'Signed unit prices are permitted, with existing Decimal precision and normal VAT calculation.' if key == 'price_wo_vat' else
             'Use current ERP units and precision; derived values are not manual inputs.'), 'APEX')
        fmt = '@' if key in CODE_KEYS else 'yyyy-mm-dd' if key in DATE_KEYS else '0.000' if key in {'price_wo_vat','entry_value','vat_amount'} else '0' if key in {'quantity','vat_rate','remaining'} else 'General'
        for r in range(2,102): ws.cell(r,index).number_format = fmt
    lookup = wb.create_sheet("_POTypeLookups")
    lookup.append(["Active PO Type Names"])
    choices = type_options()
    for row in choices:
        cell = lookup.cell(lookup.max_row + 1, 1, row.name)
        cell.data_type = "s"  # names beginning with = are literal labels, never formulas
    end_row = max(2, lookup.max_row)
    wb.defined_names.add(DefinedName("APEX_PO_TYPES", attr_text=f"'_POTypeLookups'!$A$2:$A${end_row}"))
    lookup.sheet_state = "hidden"
    validation = DataValidation(type="list", formula1="=APEX_PO_TYPES", allow_blank=True)
    validation.errorTitle = "Select an active PO Type"
    validation.error = "Choose a PO Type from the dropdown or leave it unassigned. Download a fresh template after master changes."
    validation.errorStyle = "stop"; validation.showErrorMessage = True; validation.showDropDown = False
    validation.showInputMessage = True; validation.promptTitle = "PO Type Master"
    validation.prompt = "Active names at download time. Server validates again on upload."
    ws.add_data_validation(validation)
    col = get_column_letter(next(i for i,c in enumerate(template_columns, 1) if c.key == "po_type"))
    validation.add(f"{col}2:{col}{100001}")
    vat_col = get_column_letter(next(i for i,c in enumerate(template_columns, 1) if c.key == "vat_rate"))
    vat_validation = DataValidation(type="list", formula1='"0,15"', allow_blank=True)
    vat_validation.showErrorMessage = True; vat_validation.error = "Select the applicable supported VAT rate: 0 or 15."
    vat_validation.errorStyle = "stop"; vat_validation.showDropDown = False
    ws.add_data_validation(vat_validation); vat_validation.add(f"{vat_col}2:{vat_col}{100001}")
    type_col = get_column_letter(next(i for i,c in enumerate(template_columns,1) if c.key == 'line_type'))
    line_validation = DataValidation(type='list', formula1='"NORMAL,PENALTY"', allow_blank=True)
    line_validation.errorStyle = 'stop'; line_validation.showErrorMessage = True
    line_validation.error = 'Choose NORMAL or PENALTY; blank means NORMAL.'
    ws.add_data_validation(line_validation); line_validation.add(f'{type_col}2:{type_col}100001')
    ws.column_dimensions[get_column_letter(len(template_columns))].width = 36
    metadata = wb.create_sheet("_APEXTemplate")
    metadata.append(["Template", "APEX_OPERATIONS_PARTIAL_UPDATE_V8_0115"])
    metadata.append(["Price W VAT", "Calculated server-side as UNIT PRICE, using the explicitly supplied VAT % and existing Decimal rounding."])
    metadata.append(["Remaining Quantity", "Existing lines: a live Remaining target, achieved only by a previewed safe QUANTITY adjustment. New lines: existing historical opening snapshot rules. Blank is not zero."])
    metadata.append(["Capacity", "100,000 rows / 50 MB via the paginated Sales Orders upload workspace."])
    metadata.append(["Legacy Type", "Historical database values are preserved; new inputs use PO Type Master."])
    metadata.append(["VAT policy", "Existing line: omit or leave blank to preserve VAT. New NORMAL: explicit 0 or 15 percent. Explicit PENALTY: zero VAT; blank defaults zero only for this type."])
    metadata.append(["Required", "Existing-line updates require only PO Number, Line Number and NUPCO Code headers/identifiers; every other column is optional. New NORMAL lines also need QUANTITY and explicit VAT %. Full-template PENALTY rules remain: QUANTITY zero, VALUE, PENALTY DESCRIPTION, VAT blank/zero; canonical itemless penalties retain blank NUPCO."])
    metadata.append(["Item identity", "NUPCO only. Item Code/Name come from Item Master; ambiguity is rejected."])
    metadata.append(["Derived fields", "Price W VAT and workflow counters remain calculated. Existing-line Remaining targets preview the necessary QUANTITY and calculated effects; no invoices/bookings/holds are rewritten. VALUE is independent only for PENALTY."])
    metadata.append(["Partial columns", "Keep the three identification headings plus any selected official optional headings, in any order. Absent columns and blank optional cells mean no change. Zero is an actual value. [CLEAR] deliberately clears supported nullable fields after preview and confirmation."])
    metadata.append(["Limits", "50 MB / 100,000 rows via the Sales Orders upload workspace. Final business import is all-or-nothing."])
    metadata.append(['Negative/zero', 'QUANTITY 1000 / Remaining -100 creates historical 1100. QUANTITY 0 / Remaining 0 creates zero. Live Remaining uses invoices, bookings and Operations On Hold without clamping.'])
    metadata.append(['Execution', 'Workbook is parsed once into PostgreSQL staging. The current browser interaction advances short validation requests. Explicit Confirm uses one atomic business transaction. No import worker or queue.'])
    metadata.append(['Signed prices', 'Signed NORMAL unit prices are allowed. VALUE and VAT AMOUNT must match the signed quantity/price/VAT calculation. Independent zero-quantity negative values require explicit PENALTY.'])
    metadata.sheet_state = "hidden"
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output
