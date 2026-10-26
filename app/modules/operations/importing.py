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

from app.core.audit import add_audit_event
from app.core.import_identifiers import nupco_identifier
from app.core.upload_contracts import (checked_xlsx, identifier, literal, excel_date, MAX_XLSX_ROWS, MAX_XLSX_COLUMNS)
from app.core.excel import configure_report_calculation
from app.modules.po_types.services import type_options, resolve_upload_types
from app.modules.po_types.presentation import normalize_name, POTypeValidationError
from app.core.references import next_reference
from app.extensions import db
from app.modules.items.models import Item
from app.modules.operations.columns import OPERATIONS_COLUMNS
from app.modules.operations.models import OperationsOrder, OperationsOrderLine
from app.modules.operations.services import MONEY_QUANTUM, OperationsValidationError, calculate_price_w_vat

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
DERIVED_INPUT_KEYS = {"product_description", "item_code", "price_w_vat", "invoiced_qty", "booked", "on_hold", "delivered", "remaining", "total_price", "total_price_on_hold", "total_price_booked", "total_price_delivered", "total_price_remaining", "update_date"}
OPTIONAL_HEADER_KEYS = {c.key for c in OPERATIONS_COLUMNS} - REQUIRED_HEADER_KEYS  # legacy/current compatibility; Update Date is system-controlled

TEXT_LENGTHS = {
    "po_number": 120, "line_number": 80, "nupco_code": 160, "item_code": 160, "product_description": 500,
    "item_type": 120, "area": 180, "type": 180, "po_type": 120, "hospital": 300, "moh_code": 160,
    "hospital_code": 160, "hospital_internal_po": 180, "tender": 180, "supervisor": 200, "med_rep": 200,
}


def _header_key(value) -> str:
    return " ".join(str(value or "").replace("*", "").strip().split()).casefold()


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
})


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
    """Validate optional old report totals; never import computed workflow balances."""
    qty = int(row.get("quantity") or 0)
    price = row.get("price_w_vat")
    expected = {"booked": 0, "on_hold": 0, "delivered": 0, "remaining": qty,
                "invoiced_qty": 0, "price_w_vat": price,
                "total_price": (price * qty).quantize(MONEY_QUANTUM) if price is not None else None,
                "total_price_remaining": (price * qty).quantize(MONEY_QUANTUM) if price is not None else None,
                "total_price_booked": Decimal("0.000"), "total_price_delivered": Decimal("0.000"),
                "total_price_on_hold": Decimal("0.000")}
    for key, actual in supplied.items():
        if actual is None or key not in expected:
            continue
        value = expected[key]
        if value is None or actual != value:
            label = next((c.label for c in OPERATIONS_COLUMNS if c.key == key), key)
            errors.append(ImportError(excel_row, label, str(actual),
                f"Derived value conflicts with the canonical new-line value ({value if value is not None else 'not calculable without unit price'}). Leave it blank; business balances are not imported."))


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
            parsed: dict = {"excel_row": excel_row}
            errors: list[ImportError] = []

            for column in OPERATIONS_COLUMNS:
                key, label = column.key, column.label
                if key == "update_date":
                    # Legacy files may contain this header/value. It is accepted
                    # structurally but never controls the system edit timestamp.
                    parsed[key] = None
                    continue
                if key not in mapping:
                    parsed[key] = None
                    continue
                cell = cell_for(key)
                try:
                    if getattr(cell, "data_type", "") == "f":
                        raise OperationsValidationError(f"{label} must be a literal value, not an Excel formula.")
                    if key == "nupco_code":
                        try:
                            value = nupco_identifier(cell)
                        except ValueError as exc:
                            raise OperationsValidationError(str(exc)) from exc
                    elif key in CODE_KEYS:
                        value = _text_with_limit(cell, label, TEXT_LENGTHS.get(key), identifier=True)
                    elif key in QUANTITY_KEYS:
                        value = _quantity_from_cell(cell, label)
                    elif key in PRICE_KEYS or key in TOTAL_KEYS:
                        value = _decimal_from_cell(cell, label)
                    elif key == "vat_rate":
                        value = _vat_from_cell(cell)
                    elif key in DATE_KEYS:
                        value = _date_from_cell(cell, label)
                    else:
                        value = _text_with_limit(cell, label, TEXT_LENGTHS.get(key))
                    parsed[key] = value
                except OperationsValidationError as exc:
                    errors.append(ImportError(excel_row, label, _display_value(cell.value), str(exc)))

            if not parsed.get("po_number"):
                errors.append(ImportError(excel_row, "PO Number", "", "PO Number is required."))
            if not parsed.get("line_number"):
                errors.append(ImportError(excel_row, "Line Number", "", "Line Number is required."))
            if not parsed.get("quantity") or int(parsed.get("quantity") or 0) <= 0:
                errors.append(ImportError(excel_row, "Quantity", _display_value(parsed.get("quantity")), "Quantity is required and must be greater than zero."))

            supplied_derived = {key: parsed.get(key) for key in DERIVED_INPUT_KEYS}
            # Booked / Delivered / Remaining are workflow-controlled. Older
            # workbook headers remain structurally accepted, but new Operations
            # rows always begin from the canonical state so ASN discovery cannot
            # be broken by blank/stale spreadsheet quantity-state cells.
            if parsed.get("quantity") and int(parsed.get("quantity") or 0) > 0:
                parsed["on_hold"] = 0
                parsed["booked"] = 0
                parsed["delivered"] = 0
                parsed["remaining"] = int(parsed["quantity"])

            _infer_or_validate_vat(parsed, excel_row, errors, "vat_rate" in mapping)

            _validate_derived_values(parsed, supplied_derived, excel_row, errors)
            for total_key in TOTAL_KEYS:
                parsed.pop(total_key, None)  # canonical totals remain derived in the ERP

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
        from app.modules.operations.upload_sales import resolve_sales_rows
        resolve_sales_rows(rows, row_errors, ImportError)
        candidate_pos = [row.get("po_number") for row in rows if row.get("po_number")]
        existing = _existing_line_keys(candidate_pos)
        for row in rows:
            key = (row.get("po_number"), row.get("line_number"))
            if key[0] and key[1] and key in existing:
                row_errors.setdefault(row["excel_row"], []).append(
                    ImportError(row["excel_row"], "PO Number + Line Number", f"{key[0]} / {key[1]}", "Already Exists in Operations Order Tracking.")
                )

    all_errors = [error for excel_row in sorted(row_errors) for error in row_errors[excel_row]]
    valid_rows = [row for row in rows if row["excel_row"] not in row_errors]
    if rows_found == 0:
        all_errors.append(ImportError(2, "Workbook", "", "No Operations data rows were found."))
    return ImportValidation(rows_found, valid_rows, all_errors)


def import_operations_rows(rows: list[dict], *, actor_id: int, filename: str) -> dict:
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
    from app.modules.operations.upload_sales import resolve_sales_rows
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
        "line_number", "item_id", "item_code", "product_description", "item_type", "area", "type", "po_type_id", "hospital",
        "schedule_date", "price_wo_vat", "vat_rate", "price_w_vat", "quantity", "on_hold", "booked", "delivered",
        "remaining", "moh_code", "hospital_code", "hospital_internal_po", "tender", "remarks",
        "supervisor", "med_rep", "supervisor_user_id", "salesman_user_id",
    }
    created_lines: list[OperationsOrderLine] = []
    for row in rows:
        order = existing_orders[str(row["po_number"])]
        values = {key: row.get(key) for key in allowed_line_fields}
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


def operations_template_bytes() -> BytesIO:
    wb = Workbook()
    configure_report_calculation(wb)
    ws = wb.active
    ws.title = "Operations Order Tracking"
    ws.sheet_view.showGridLines = False
    template_columns = [column for column in OPERATIONS_COLUMNS if column.importable and column.key not in DERIVED_INPUT_KEYS]
    # Import-only snapshot input; normal table Remaining remains derived/read-only.
    remaining_column = next(c for c in OPERATIONS_COLUMNS if c.key == "remaining")
    template_columns.insert(next(i for i,c in enumerate(template_columns) if c.key == "quantity") + 1, remaining_column)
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
        "area": 18, "type": 16, "hospital": 28, "schedule_date": 16, "price_wo_vat": 16, "vat_rate": 11,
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
        ws.cell(1,index).comment = Comment(('Required. ' if key in REQUIRED_HEADER_KEYS else 'Optional. ') +
            ('Historical snapshot: blank means no opening; 0 means fully invoiced. Historical invoiced = QTY minus Remaining Qty. Never a live Remaining override.' if key == 'remaining' else
             'Identifier: use Text and preserve leading zeros.' if key in CODE_KEYS else
             'Use an Excel date or YYYY-MM-DD; blank remains unset.' if key in DATE_KEYS else
             'Select an active canonical Sales account. Med Rep accepts Salesmen and Supervisors; the same Supervisor may fill both fields. When different, the reporting relationship must match. Blank remains unassigned or is inferred from the selected Med Rep.' if key in {'supervisor','med_rep'} else
             'Blank leaves PO Type unassigned; supplied name must match active PO Type Master.' if key=='po_type' else
             'Item Master controls Item Type; a supplied mismatch is rejected.' if key=='item_type' else
             'Use current ERP units and precision; derived values are not manual inputs.'), 'APEX')
        fmt = '@' if key in CODE_KEYS else 'yyyy-mm-dd' if key in DATE_KEYS else '0.000' if key=='price_wo_vat' else '0' if key in {'quantity','vat_rate','remaining'} else 'General'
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
    vat_validation = DataValidation(type="list", formula1='"0,15"', allow_blank=False)
    vat_validation.showErrorMessage = True; vat_validation.error = "Select the applicable supported VAT rate: 0 or 15."
    vat_validation.errorStyle = "stop"; vat_validation.showDropDown = False
    ws.add_data_validation(vat_validation); vat_validation.add(f"{vat_col}2:{vat_col}{100001}")
    metadata = wb.create_sheet("_APEXTemplate")
    metadata.append(["Template", "APEX_OPERATIONS_HISTORICAL_OPENING_V5"])
    metadata.append(["Price W VAT", "Calculated server-side as UNIT PRICE, using the explicitly supplied VAT % and existing Decimal rounding."])
    metadata.append(["Remaining Qty", "Optional historical opening snapshot. Blank is not zero. Server computes QTY minus Remaining; Invoice Mode prevents double counting."])
    metadata.append(["Capacity", "100,000 rows / 50 MB via the paginated Order Tracking upload workspace."])
    metadata.append(["Legacy Type", "Historical database values are preserved; new inputs use PO Type Master."])
    metadata.append(["VAT policy", "Current ERP supports only 0 and 15 percent. No exemption category or discount engine exists in this source."])
    metadata.append(["Required", "PO Number, Line Number, NUPCO Code, QTY and VAT %. Other entry fields are optional. No VAT rate is guessed."])
    metadata.append(["Item identity", "NUPCO only. Item Code/Name come from Item Master; ambiguity is rejected."])
    metadata.append(["Derived fields", "Price W VAT, totals and workflow counters are calculated, not upload inputs. Legacy supplied values must agree."])
    metadata.append(["Limits", "50 MB / 100,000 rows via the Order Tracking upload workspace. Final business import is all-or-nothing."])
    metadata.sheet_state = "hidden"
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output
