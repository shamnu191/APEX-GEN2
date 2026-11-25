"""Pure XLSX contract and export for Healthcare Auto Allocation Excel Booking.

The uploaded five cells are only business requests: no workbook-provided stock
source is ever trusted or used to commit a reservation.
"""
from __future__ import annotations
from io import BytesIO
from decimal import Decimal, InvalidOperation
from zipfile import BadZipFile, ZipFile
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

HEADERS = ("PO Number", "Line Number", "Item", "Open Qty", "Qty to Book")
SHEET_NAME = "Auto Allocation Booking"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 28 * 1024 * 1024
MAX_ROWS = 1000  # Matches the canonical Auto Allocation MAX_SELECTION.
MAX_ERRORS = 80


class ExcelBookingFileError(ValueError):
    pass


def _safe_text(value):
    # Excel text cells beginning with '=' are formulas. Keep anything from a
    # database as literal text when writing; never execute uploaded formulas.
    if value is None:
        return ""
    return str(value)


def _write_text(cell, value):
    cell.value = _safe_text(value)
    cell.data_type = "s"
    cell.number_format = "@"


def _decorate(ws, widths):
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(widths))}1"
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[1].height = 28
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="183A59")
        cell.alignment = Alignment(vertical="center", wrap_text=True)


def _bytes(wb):
    output = BytesIO()
    wb.save(output)
    return output.getvalue()


def template_bytes():
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_NAME
    ws.append(HEADERS)
    _decorate(ws, (23, 20, 52, 18, 20))
    for row in range(2, MAX_ROWS + 2):
        ws.cell(row, 1).number_format = "@"
        ws.cell(row, 2).number_format = "@"
        ws.cell(row, 3).number_format = "@"
        ws.cell(row, 4).number_format = "#,##0"
        ws.cell(row, 5).number_format = "#,##0"
    dv = DataValidation(type="whole", operator="greaterThan", formula1="0", allow_blank=True)
    dv.promptTitle = "Exact booking request"
    dv.prompt = "Enter the exact positive quantity you want to book."
    dv.error = "Qty to Book must be positive."
    dv.errorTitle = "Invalid quantity"
    dv.showInputMessage = True
    dv.showErrorMessage = True
    ws.add_data_validation(dv)
    dv.add(f"E2:E{MAX_ROWS + 1}")
    return _bytes(wb)


def _identifier(cell, label):
    if cell.data_type == "f":
        raise ExcelBookingFileError(f"{label} cannot be an Excel formula.")
    value = cell.value
    if value is None or str(value).strip() == "":
        raise ExcelBookingFileError(f"{label} is required.")
    if isinstance(value, bool):
        raise ExcelBookingFileError(f"{label} is not valid text.")
    if isinstance(value, (int, float, Decimal)):
        try:
            decimal = Decimal(str(value))
        except InvalidOperation:
            raise ExcelBookingFileError(f"{label} must be text or an integer identifier.") from None
        if decimal != decimal.to_integral_value() or decimal < 0:
            raise ExcelBookingFileError(f"{label} must be an exact integer identifier.")
        raw = str(int(decimal))
        if len(raw) > 15:
            raise ExcelBookingFileError(f"{label} is too long for Excel numeric precision; format the cell as Text to preserve leading zeros.")
        fmt = str(cell.number_format or "")
        # Excel numeric values with a simple zero-fill display format (00010)
        # are recoverable without guessing a PO/line number.
        if re.fullmatch(r"0{2,32}", fmt):
            raw = raw.zfill(len(fmt))
    elif isinstance(value, str):
        raw = value.strip()
    else:
        raise ExcelBookingFileError(f"{label} must be text.")
    if not raw or len(raw) > 120 or any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise ExcelBookingFileError(f"{label} contains invalid characters or is too long.")
    return raw


def _number(cell, label, *, required):
    if cell.data_type == "f":
        raise ExcelBookingFileError(f"{label} cannot be a formula.")
    value = cell.value
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ExcelBookingFileError(f"{label} must be a positive whole number.")
        return None
    if isinstance(value, bool) or isinstance(value, str) and not re.fullmatch(r"[0-9]{1,19}", value.strip()):
        raise ExcelBookingFileError(f"{label} must be a whole number without formulas or decimals.")
    try:
        number = Decimal(str(value))
    except (ValueError, InvalidOperation):
        raise ExcelBookingFileError(f"{label} must be a valid whole number.") from None
    if number != number.to_integral_value() or number < int(required) or number > 2**63 - 1:
        raise ExcelBookingFileError(f"{label} must be a {'positive' if required else 'nonnegative'} whole number.")
    return str(int(number))


def read_booking_rows(data):
    """Return row-aware inputs. No SQL and no mutations."""
    if not isinstance(data, bytes) or not data or len(data) > MAX_FILE_BYTES:
        raise ExcelBookingFileError("Upload an XLSX file smaller than 2 MB.")
    try:
        with ZipFile(BytesIO(data)) as archive:
            if len(archive.infolist()) > 1000 or sum(i.file_size for i in archive.infolist()) > MAX_UNCOMPRESSED_BYTES:
                raise ExcelBookingFileError("This Excel workbook is too large when expanded.")
            if "xl/workbook.xml" not in archive.namelist():
                raise ExcelBookingFileError("This is not a valid XLSX workbook.")
        wb = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, OSError, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, ExcelBookingFileError):
            raise
        raise ExcelBookingFileError("The uploaded file is not a valid readable XLSX workbook.") from None
    try:
        if SHEET_NAME not in wb.sheetnames:
            raise ExcelBookingFileError(f"Expected worksheet '{SHEET_NAME}'. Download the latest template.")
        ws = wb[SHEET_NAME]
        if ws.max_row is None:
            raise ExcelBookingFileError("The workbook row count is not available. Save the file using Excel and upload again.")
        if ws.max_row > MAX_ROWS + 1:
            raise ExcelBookingFileError(f"The Excel upload accepts at most {MAX_ROWS:,} PO lines. Split the file and retry.")
        if ws.max_column is None or ws.max_column > 5:
            raise ExcelBookingFileError("Only five Excel columns are supported. Remove additional columns and retry.")
        header = next(ws.iter_rows(min_row=1, max_row=1, max_col=6), ())
        names = [str(cell.value or "").strip() for cell in header]
        if tuple(names[:5]) != HEADERS or (len(names) > 5 and names[5]):
            raise ExcelBookingFileError("Use exactly these five columns: PO Number, Line Number, Item, Open Qty, Qty to Book.")
        rows, errors = [], []
        for row in ws.iter_rows(min_row=2, max_row=MAX_ROWS + 1, max_col=5):
            if all(cell.value in (None, "") for cell in row):
                continue
            excel_row = row[0].row
            try:
                po = _identifier(row[0], "PO Number")
                line = _identifier(row[1], "Line Number")
                if row[2].data_type == "f":
                    raise ExcelBookingFileError("Item cannot be an Excel formula.")
                item = str(row[2].value or "").strip()
                if len(item) > 320:
                    raise ExcelBookingFileError("Item text is too long.")
                open_qty = _number(row[3], "Open Qty", required=False)
                requested = _number(row[4], "Qty to Book", required=True)
                rows.append({"excel_row": excel_row, "po_number": po, "line_number": line,
                             "item": item, "excel_open_qty": open_qty, "qty_to_book": requested})
            except ExcelBookingFileError as exc:
                errors.append({"row": excel_row, "message": str(exc)})
                if len(errors) >= MAX_ERRORS:
                    errors.append({"row": excel_row, "message": "Too many invalid rows; resolve the errors and re-upload."})
                    break
        if not rows and not errors:
            raise ExcelBookingFileError("Excel contains no Sales PO lines. Enter at least one Qty to Book.")
        return rows, errors
    finally:
        wb.close()


def proposal_bytes(rows, entries):
    wb = Workbook()
    summary = wb.active
    summary.title = "PO Line Summary"
    header = ("PO Number", "Line Number", "Item", "Current Open Qty", "Qty to Book", "Proposed FEFO Allocation", "Shortfall", "Validation Status")
    summary.append(header)
    _decorate(summary, (23, 18, 43, 18, 18, 24, 18, 40))
    batch_ws = wb.create_sheet("Batch Allocation")
    b_header = ("PO Number", "Line Number", "Item", "Open Qty", "Qty to Book", "Batch", "MFG", "EXP", "Allocated Qty", "Status")
    batch_ws.append(b_header)
    _decorate(batch_ws, (23, 18, 43, 18, 18, 24, 18, 18, 20, 32))
    for row in rows:
        item = f"{row.get('item_name') or ''} - {row.get('item_code') or ''}".strip(" -")
        entry = [row.get("po_number"), row.get("line_number"), item, int(row.get("remaining") or 0),
                 int(row.get("requested_qty") or 0), int(row.get("qty") or 0),
                 int(row.get("shortfall") or 0), row.get("validation")]
        summary.append(entry)
        for i in (1, 2, 3, 8):
            _write_text(summary.cell(summary.max_row, i), entry[i - 1])
        groups = row.get("batch_rows") or []
        for index, batch in enumerate(groups):
            values = [row.get("po_number"), row.get("line_number"), item,
                      int(row.get("remaining") or 0) if index == 0 else None,
                      int(row.get("requested_qty") or 0) if index == 0 else None,
                      batch.get("batch"), batch.get("mfg_date"), batch.get("exp_date"),
                      int(batch.get("qty") or 0), row.get("validation")]
            batch_ws.append(values)
            for col in (1, 2, 3, 6, 7, 8, 10):
                _write_text(batch_ws.cell(batch_ws.max_row, col), values[col - 1])
    return _bytes(wb)
