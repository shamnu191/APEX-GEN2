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
from openpyxl.utils import get_column_letter
from sqlalchemy import func, select

from app.core.audit import add_audit_event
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
OPTIONAL_HEADER_KEYS = {"vat_rate", "nupco_code", "update_date"}  # legacy/current compatibility; Update Date is system-controlled

TEXT_LENGTHS = {
    "po_number": 120, "line_number": 80, "nupco_code": 160, "item_code": 160, "product_description": 500,
    "item_type": 120, "area": 180, "type": 180, "hospital": 300, "moh_code": 160,
    "hospital_code": 160, "hospital_internal_po": 180, "tender": 180, "supervisor": 200, "med_rep": 200,
}


def _header_key(value) -> str:
    return " ".join(str(value or "").strip().split()).casefold()


_HEADER_ALIASES: dict[str, str] = {_header_key(column.label): column.key for column in OPERATIONS_COLUMNS}
_HEADER_ALIASES.update({
    "hospiytal": "hospital",
    "hospital": "hospital",
    "item type": "item_type",
    "supervisor": "supervisor",
    "product description": "product_description",
    "product name": "product_description",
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
    value = cell.value
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        raise OperationsValidationError(f"{label} must be text or a whole-number identifier.")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise OperationsValidationError(f"{label} must be text or a whole-number identifier.")
        number = int(value)
    else:
        return str(value).strip() or None
    width = _zero_pad_width(cell.number_format)
    return f"{number:0{width}d}" if width else str(number)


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
    return number


def _vat_from_cell(cell) -> int | None:
    value = cell.value
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = str(value).strip().replace("%", "")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        raise OperationsValidationError("VAT % must be either 15 or 0.") from None
    if number == Decimal("15"):
        return 15
    if number == Decimal("0"):
        return 0
    raise OperationsValidationError("VAT % must be either 15 or 0.")


def _date_from_cell(cell, label: str) -> date | None:
    value = cell.value
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    raise OperationsValidationError(f"{label} must be a valid Excel date.")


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
    required_keys = {column.key for column in OPERATIONS_COLUMNS if column.importable and column.key not in OPTIONAL_HEADER_KEYS}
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
                label = next(c.label for c in OPERATIONS_COLUMNS if c.key == key)
                unknown.append(ImportError(row_number, raw, raw, f"Duplicate header for {label}."))
                continue
            mapping[key] = index
        if len(mapping) > len(best_mapping):
            best_row, best_mapping, best_unknown = row_number, mapping, unknown
        if required_keys.issubset(mapping):
            best_row, best_mapping, best_unknown = row_number, mapping, unknown
            break

    errors: list[ImportError] = []
    for column in OPERATIONS_COLUMNS:
        if not column.importable or column.key in OPTIONAL_HEADER_KEYS:
            continue
        if column.key not in best_mapping:
            errors.append(ImportError(best_row, column.label, "", f"Required header {column.label} is missing."))
    if required_keys.issubset(best_mapping):
        errors.extend(best_unknown)
    return best_row, best_mapping, errors


def _infer_or_validate_vat(parsed: dict, excel_row: int, errors: list[ImportError], vat_was_present: bool) -> None:
    price_wo = parsed.get("price_wo_vat")
    supplied_price_w = parsed.get("price_w_vat")
    vat_rate = parsed.get("vat_rate") if vat_was_present else None

    if vat_rate is None:
        if price_wo is None and supplied_price_w is None:
            parsed["vat_rate"] = None
            return
        if price_wo is None or supplied_price_w is None:
            errors.append(ImportError(excel_row, "VAT %", "", "VAT % is required unless legacy prices clearly identify 15% or 0% VAT."))
            return
        if abs(supplied_price_w - price_wo) <= MONEY_QUANTUM:
            vat_rate = 0
        elif abs(supplied_price_w - calculate_price_w_vat(price_wo, 15)) <= MONEY_QUANTUM:
            vat_rate = 15
        else:
            errors.append(ImportError(excel_row, "VAT %", "", "VAT cannot be inferred safely from Price W/O VAT and Price W VAT. Add VAT % as 15 or 0."))
            return

    parsed["vat_rate"] = vat_rate
    if price_wo is None:
        parsed["price_w_vat"] = None
        return
    expected = calculate_price_w_vat(price_wo, vat_rate)
    if supplied_price_w is not None and abs(supplied_price_w - expected) > MONEY_QUANTUM:
        errors.append(ImportError(excel_row, "Price W VAT", _display_value(supplied_price_w), f"Price W VAT does not match {vat_rate}% VAT. Expected {expected:.3f}."))
        return
    parsed["price_w_vat"] = expected


def _resolve_items(rows: list[dict], row_errors: dict[int, list[ImportError]]) -> None:
    nupcos = sorted({str(row.get("nupco_code") or "").strip() for row in rows if row.get("nupco_code")})
    codes = sorted({str(row.get("item_code") or "").strip() for row in rows if row.get("item_code")})
    names = sorted({str(row.get("product_description") or "").strip() for row in rows if row.get("product_description")})
    by_nupco: dict[str, list[Item]] = defaultdict(list)
    by_code: dict[str, Item] = {}
    by_name: dict[str, list[Item]] = defaultdict(list)

    for chunk in _chunks(nupcos):
        for item in db.session.execute(select(Item).where(Item.nupco_code.in_(chunk))).scalars():
            if item.nupco_code:
                by_nupco[str(item.nupco_code)].append(item)
    for chunk in _chunks(codes):
        for item in db.session.execute(select(Item).where(Item.item_code.in_(chunk))).scalars():
            by_code[item.item_code] = item
    normalized_names = sorted({name.casefold() for name in names})
    for chunk in _chunks(normalized_names):
        for item in db.session.execute(select(Item).where(func.lower(Item.item_name).in_(chunk))).scalars():
            by_name[item.item_name.casefold()].append(item)

    for row in rows:
        excel_row = row["excel_row"]
        nupco = str(row.get("nupco_code") or "").strip()
        code = str(row.get("item_code") or "").strip()
        name = str(row.get("product_description") or "").strip()
        item = None

        if nupco:
            matches = by_nupco.get(nupco, [])
            if len(matches) == 1:
                item = matches[0]
            elif len(matches) > 1:
                row_errors.setdefault(excel_row, []).append(ImportError(excel_row, "NUPCO Code", nupco, "NUPCO Code is not unique in Item Master. Use the exact Item Code/Product Name to resolve the Item."))
                continue
            else:
                row_errors.setdefault(excel_row, []).append(ImportError(excel_row, "NUPCO Code", nupco, "No Item Master record matches this NUPCO Code."))
                continue

        if item is None and code:
            item = by_code.get(code)
        if item is None and name:
            matches = by_name.get(name.casefold(), [])
            if len(matches) == 1:
                item = matches[0]
            elif len(matches) > 1:
                row_errors.setdefault(excel_row, []).append(ImportError(excel_row, "Product Name", name, "Product Name is not unique in Item Master. Provide NUPCO Code or the exact Item Code."))
                continue
        if item is None:
            row_errors.setdefault(excel_row, []).append(ImportError(excel_row, "NUPCO / Item Code / Product Name", nupco or code or name, "No unambiguous Item Master match was found."))
            continue
        if not item.is_active:
            row_errors.setdefault(excel_row, []).append(ImportError(excel_row, "Item Master", nupco or code or name, "The matching Item Master record is inactive."))
            continue
        if nupco and str(item.nupco_code or "") != nupco:
            row_errors.setdefault(excel_row, []).append(ImportError(excel_row, "NUPCO Code", nupco, f"NUPCO Code does not match the resolved Item Master record ({item.nupco_code or 'blank'})."))
            continue
        if code and code != item.item_code:
            row_errors.setdefault(excel_row, []).append(ImportError(excel_row, "Item Code", code, "Item Code does not match the resolved Item Master record."))
            continue
        if name and name.casefold() != item.item_name.casefold():
            row_errors.setdefault(excel_row, []).append(ImportError(excel_row, "Product Name", name, f"Product Name does not match Item Master ({item.item_name})."))
            continue
        row["item_id"] = int(item.id)
        row["nupco_code"] = item.nupco_code
        row["item_code"] = item.item_code
        row["product_description"] = item.item_name
        row["item_type"] = item.item_type


def validate_operations_workbook(file_bytes: bytes, *, check_database: bool = True) -> ImportValidation:
    try:
        wb = load_workbook(BytesIO(file_bytes), read_only=True, data_only=True)
    except Exception as exc:
        return ImportValidation(0, [], [ImportError(1, "Workbook", "", f"Unable to read the .xlsx file: {exc}")])

    try:
        ws = wb.active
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
                    if key in CODE_KEYS:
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

    if check_database:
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

    po_numbers = sorted({str(row["po_number"]) for row in rows})
    existing_orders: dict[str, OperationsOrder] = {}
    for chunk in _chunks(po_numbers):
        for order in db.session.execute(select(OperationsOrder).where(OperationsOrder.external_po_number.in_(chunk)).with_for_update()).scalars():
            existing_orders[order.external_po_number] = order

    existing_keys = _existing_line_keys(po_numbers)
    requested_keys = {(str(row["po_number"]), str(row["line_number"])) for row in rows}
    collision = existing_keys.intersection(requested_keys)
    if collision:
        po, line = sorted(collision)[0]
        raise OperationsValidationError(f"PO {po} / Line {line} already exists. Revalidate the workbook before importing.")

    item_ids = sorted({int(row["item_id"]) for row in rows})
    active_item_ids = set(db.session.execute(select(Item.id).where(Item.id.in_(item_ids), Item.is_active.is_(True))).scalars())
    missing = set(item_ids) - active_item_ids
    if missing:
        raise OperationsValidationError("One or more Item Master records changed after validation. Validate the workbook again.")

    new_parent_count = 0
    for po_number in po_numbers:
        if po_number not in existing_orders:
            order = OperationsOrder(operations_ref=next_reference("OPS"), external_po_number=po_number, created_by=actor_id, updated_by=actor_id)
            db.session.add(order)
            existing_orders[po_number] = order
            new_parent_count += 1
    db.session.flush()

    allowed_line_fields = {
        "line_number", "item_id", "item_code", "product_description", "item_type", "area", "type", "hospital",
        "schedule_date", "price_wo_vat", "vat_rate", "price_w_vat", "quantity", "on_hold", "booked", "delivered",
        "remaining", "moh_code", "hospital_code", "hospital_internal_po", "tender", "remarks",
        "supervisor", "med_rep",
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
    ws = wb.active
    ws.title = "Operations Order Tracking"
    ws.sheet_view.showGridLines = False
    template_columns = [column for column in OPERATIONS_COLUMNS if column.importable]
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
        "po_number": 18, "line_number": 14, "nupco_code": 18, "item_code": 18, "product_description": 34, "item_type": 14,
        "area": 18, "type": 16, "hospital": 28, "schedule_date": 16, "price_wo_vat": 16, "vat_rate": 11,
        "price_w_vat": 16, "quantity": 13, "on_hold": 13, "booked": 13, "delivered": 13, "remaining": 13,
        "total_price": 18, "total_price_on_hold": 20, "total_price_booked": 20, "total_price_delivered": 21,
        "total_price_remaining": 21, "moh_code": 17, "hospital_code": 18, "hospital_internal_po": 22,
        "tender": 18, "update_date": 16, "remarks": 34, "supervisor": 20, "med_rep": 20,
    }
    for index, column in enumerate(template_columns, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width_by_key.get(column.key, 16)

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output
