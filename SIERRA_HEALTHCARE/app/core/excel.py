from __future__ import annotations

from datetime import date, datetime
from copy import copy
from dataclasses import dataclass
from decimal import Decimal
from numbers import Number
from io import BytesIO
from zipfile import ZipFile
from shutil import copyfileobj
from tempfile import SpooledTemporaryFile
import re
from typing import BinaryIO, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo
from apex_runtime.date_formats import EXCEL_DATE_FORMAT, EXCEL_DATETIME_FORMAT, DATE_INPUT_HELP, parse_date

from SIERRA_HEALTHCARE.app.core.quantity_labels import quantity_label

from flask import current_app, has_app_context
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.page import PageMargins

COMPANY_TITLE = "APEX GEN2"
TABLE_HEADER_ROW = 8
DATA_START_ROW = TABLE_HEADER_ROW + 1
XLSX_MAX_ROWS = 1_048_576
EXPORT_SPOOL_MEMORY_BYTES = 1 * 1024 * 1024


@dataclass(frozen=True)
class ExcelReportMeasure:
    """Deferred, backend-computed report KPI; never an Excel formula."""
    kind: str
    column: str = ""


EXCEL_RECORD_COUNT = ExcelReportMeasure("row_count")


def excel_total_metric(column: str) -> ExcelReportMeasure:
    """Return the sum of the exported data rows (excluding the total footer)."""
    return ExcelReportMeasure("sum", column)


def configure_report_calculation(workbook) -> None:
    """Normal automatic Excel mode, without opening-time full workbook recalc.

    For *read-only* exports only. Keep interactive Inventory/Hospital
    workbook lookup formula recalculation unchanged.
    """
    workbook.calculation.calcMode = "auto"
    workbook.calculation.fullCalcOnLoad = False
    workbook.calculation.forceFullCalc = False


def _new_metric_placeholder(replacements: dict[int, object], measure: ExcelReportMeasure) -> int:
    # 15 digits: exactly representable in Excel's numeric precision. These
    # temporary values are replaced inside OOXML before the ZIP is returned.
    sentinel = -(810_000_000_000_000 + len(replacements) + 1)
    replacements[sentinel] = measure
    return sentinel


def _resolved_metric(value: object, *, row_count: int, headers: list[str], sums: dict[int, object]):
    if not isinstance(value, ExcelReportMeasure):
        return value
    if value.kind == "row_count":
        return row_count
    if value.kind == "sum":
        try:
            col_index = headers.index(value.column)
        except ValueError as exc:
            raise ValueError(f"Unknown Excel total metric column: {value.column}") from exc
        return sums.get(col_index, 0)
    raise ValueError(f"Unknown Excel report measure: {value.kind}")


def _replace_metric_xml(source, destination, substitutions: dict[bytes, bytes]):
    """Patch only numeric KPI cells in sheet XML, with bounded memory.

    This avoids buffering the whole database export and avoids million-row
    Excel formulas. It keeps streaming/write-only worksheet data and all
    existing styles, print settings and charts intact.
    """
    overlap = max((len(x) for x in substitutions), default=0)
    carried = b""
    while True:
        chunk = source.read(1024 * 1024)
        if not chunk:
            for old, new in substitutions.items():
                carried = carried.replace(old, new)
            if carried:
                destination.write(carried)
            return
        data = carried + chunk
        # Retain enough bytes to protect substitutions crossing chunks.
        boundary = max(0, len(data) - overlap)
        # Never split a <v>...</v> element: a metric may cross chunks.
        last_value_tag = data.rfind(b"<v>", max(0, boundary - overlap), boundary)
        if last_value_tag >= 0:
            boundary = last_value_tag
        outgoing, carried = data[:boundary], data[boundary:]
        for old, new in substitutions.items():
            outgoing = outgoing.replace(old, new)
        destination.write(outgoing)


def _finalize_report_workbook(workbook, replacements: dict[int, object]):
    raw = SpooledTemporaryFile(max_size=EXPORT_SPOOL_MEMORY_BYTES, mode="w+b")
    try:
        workbook.save(raw)
        raw.seek(0)
        if not replacements:
            return raw
        patched = SpooledTemporaryFile(max_size=EXPORT_SPOOL_MEMORY_BYTES, mode="w+b")
        # Numeric placeholders were serialized as exact <v>negative-int</v>.
        # Apply only to worksheets; never rewrite XLSX relationships or styles.
        substitutions = {
            f"<v>{sentinel}</v>".encode(): f"<v>{value}</v>".encode()
            for sentinel, value in replacements.items()
        }
        try:
            with ZipFile(raw, "r") as zin, ZipFile(patched, "w") as zout:
                for member in zin.infolist():
                    with zin.open(member, "r") as incoming, zout.open(member, "w", force_zip64=False) as outgoing:
                        if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", member.filename):
                            _replace_metric_xml(incoming, outgoing, substitutions)
                        else:
                            copyfileobj(incoming, outgoing, length=1024 * 1024)
            patched.seek(0)
            raw.close()
            return patched
        except Exception:
            patched.close()
            raise
    except Exception:
        raw.close()
        raise


class ExcelExportError(RuntimeError):
    """Controlled user-facing Excel generation failure."""

NAVY = "17365D"
NAVY_DARK = "102A43"
BLUE = "2F6B9A"
BLUE_SOFT = "EAF2F8"
BLUE_PALE = "F5F9FC"
ALT_ROW = "F7FAFC"
BORDER = "D9E2EC"
TEXT = "243B53"
MUTED = "627D98"
WHITE = "FFFFFF"
TOTAL_FILL = "DCE6F1"
SUCCESS_FILL = "E4F4EA"
SUCCESS_TEXT = "216E39"
WARNING_FILL = "FFF2CC"
WARNING_TEXT = "8A5A00"
ERROR_FILL = "FCE8E6"
ERROR_TEXT = "A61B1B"
INFO_FILL = "E3F2FD"
INFO_TEXT = "1D5D8F"
NEUTRAL_FILL = "EEF2F6"
NEUTRAL_TEXT = "52606D"

THIN_SIDE = Side(style="thin", color=BORDER)
CELL_BORDER = Border(bottom=THIN_SIDE, right=THIN_SIDE)
HEADER_BORDER = Border(bottom=Side(style="medium", color=BLUE), right=THIN_SIDE)
TOTAL_BORDER = Border(top=Side(style="medium", color=BLUE), bottom=THIN_SIDE, right=THIN_SIDE)

FONT_BODY = Font(name="Aptos", size=10, color=TEXT)
FONT_TITLE = Font(name="Aptos Display", size=16, bold=True, color=WHITE)
FONT_REPORT = Font(name="Aptos Display", size=13, bold=True, color=NAVY_DARK)
FONT_META_LABEL = Font(name="Aptos", size=9, bold=True, color=MUTED)
FONT_META_VALUE = Font(name="Aptos", size=9, color=TEXT)
FONT_HEADER = Font(name="Aptos", size=10, bold=True, color=WHITE)
FONT_KPI_LABEL = Font(name="Aptos", size=8, bold=True, color=MUTED)
FONT_KPI_VALUE = Font(name="Aptos Display", size=12, bold=True, color=NAVY_DARK)
FONT_TOTAL = Font(name="Aptos", size=10, bold=True, color=NAVY_DARK)

FILL_NAVY = PatternFill("solid", fgColor=NAVY)
FILL_BLUE_SOFT = PatternFill("solid", fgColor=BLUE_SOFT)
FILL_BLUE_PALE = PatternFill("solid", fgColor=BLUE_PALE)
FILL_ALT = PatternFill("solid", fgColor=ALT_ROW)
FILL_WHITE = PatternFill("solid", fgColor=WHITE)
FILL_TOTAL = PatternFill("solid", fgColor=TOTAL_FILL)
FILL_SUCCESS = PatternFill("solid", fgColor=SUCCESS_FILL)
FILL_WARNING = PatternFill("solid", fgColor=WARNING_FILL)
FILL_ERROR = PatternFill("solid", fgColor=ERROR_FILL)
FILL_INFO = PatternFill("solid", fgColor=INFO_FILL)
FILL_NEUTRAL = PatternFill("solid", fgColor=NEUTRAL_FILL)

ALIGN_LEFT = Alignment(horizontal="left", vertical="center", indent=1)
ALIGN_LEFT_WRAP = Alignment(horizontal="left", vertical="top", wrap_text=True, indent=1)
ALIGN_RIGHT = Alignment(horizontal="right", vertical="center", indent=1)
ALIGN_HEADER_LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1)
ALIGN_HEADER_RIGHT = Alignment(horizontal="right", vertical="center", wrap_text=True, indent=1)

_QUANTITY_RE = re.compile(r"\b(qty|quantity|quantities)\b", re.I)
_LONG_TEXT_RE = re.compile(r"remarks?|reasons?|summary|details?|locations?|destination|description", re.I)
_DATE_RE = re.compile(r"date|eta|expiry|\bmfg\b|\bexp\b", re.I)
_REFERENCE_RE = re.compile(r"\b(id|ref|reference|po number|po id|shipment id|dispatch id|receipt id|item code|nupco|batch|rack)\b", re.I)


def _safe(value):
    if value is None:
        return ""
    if isinstance(value, (Number, Decimal, date, datetime)):
        return value
    text = str(value)
    if text.startswith(("=", "+", "-", "@")):
        text = "'" + text
    return ILLEGAL_CHARACTERS_RE.sub("", text)


def _business_date() -> date:
    timezone_name = "Asia/Riyadh"
    if has_app_context():
        timezone_name = current_app.config.get("APP_TIMEZONE", timezone_name)
    return datetime.now(ZoneInfo(timezone_name)).date()


def _clean_sheet_name(name: str) -> str:
    clean = re.sub(r"[\\/*?:\[\]]", " ", name or "Report").strip() or "Report"
    return clean[:31]


def excel_report_filename(report_name: str, *, generated_date: date | None = None) -> str:
    report_date = generated_date or _business_date()
    stem = re.sub(r"[^A-Za-z0-9]+", "_", report_name).strip("_") or "ERP_Report"
    return f"{stem}_{report_date.isoformat()}.xlsx"


def _filter_summary(filters: Mapping[str, object] | None) -> str:
    if not filters:
        return "All Records"
    parts: list[str] = []
    for key, value in filters.items():
        if value is None:
            continue
        text = str(value).strip()
        if not text or text.lower() in {"all", "none"}:
            continue
        parts.append(f"{key}: {text}")
    return "  |  ".join(parts) if parts else "All Records"


def _column_width(header: str) -> float:
    h = header.strip().lower()
    if _QUANTITY_RE.search(header):
        return 14
    if _DATE_RE.search(header):
        return 18 if "time" not in h else 23
    if "status" in h or h == "activity type":
        return 21
    if "email" in h:
        return 30
    if "supplier" in h or "manufacturer" in h:
        return 26
    if "item name" in h or h == "item":
        return 30
    if _LONG_TEXT_RE.search(header):
        return 34
    if _REFERENCE_RE.search(header):
        return 17
    if "user" in h or "actor" in h or "performed by" in h or "reported by" in h or "created by" in h:
        return 19
    return min(max(len(header) + 4, 13), 24)


def _is_quantity_header(header: str) -> bool:
    return bool(_QUANTITY_RE.search(header))


def _is_long_text_header(header: str) -> bool:
    return bool(_LONG_TEXT_RE.search(header))


def _is_date_header(header: str) -> bool:
    return bool(_DATE_RE.search(header))


def _is_status_header(header: str) -> bool:
    h = header.lower()
    return "status" in h or h == "activity type"


def _normalize_date_value(header: str, value):
    if isinstance(value, (datetime, date)):
        return value
    if not _is_date_header(header) or not isinstance(value, str):
        return value
    text = value.strip()
    try:
        return parse_date(text)
    except ValueError:
        return value


def _status_style(value: object):
    text = str(value or "").strip().lower()
    if not text:
        return None
    if any(k in text for k in ("cancel", "reject", "damage", "shortage", "missing", "removed", "failed", "error")):
        return FILL_ERROR, Font(name="Aptos", size=10, bold=True, color=ERROR_TEXT)
    if any(k in text for k in ("received in warehouse", "received", "allocated", "confirmed", "complete", "completed", "delivered", "active", "approved")):
        return FILL_SUCCESS, Font(name="Aptos", size=10, bold=True, color=SUCCESS_TEXT)
    if any(k in text for k in ("pending", "waiting", "awaiting", "arrived at port", "review", "hold", "partial")):
        return FILL_WARNING, Font(name="Aptos", size=10, bold=True, color=WARNING_TEXT)
    if any(k in text for k in ("in transit", "dispatched", "cleared from port", "open", "placed", "sent", "updated", "stock received")):
        return FILL_INFO, Font(name="Aptos", size=10, bold=True, color=INFO_TEXT)
    if any(k in text for k in ("inactive", "closed")):
        return FILL_NEUTRAL, Font(name="Aptos", size=10, bold=True, color=NEUTRAL_TEXT)
    return None


def _special_quantity_style(header: str, value: object):
    if not isinstance(value, Number):
        return None
    h = header.lower()
    if ("damage" in h or "shortage" in h or "shortfall" in h) and value > 0:
        return FILL_ERROR, Font(name="Aptos", size=10, bold=True, color=ERROR_TEXT)
    if "missing" in h and value > 0:
        return FILL_WARNING, Font(name="Aptos", size=10, bold=True, color=WARNING_TEXT)
    if "remaining" in h:
        if value < 0:
            return FILL_ERROR, Font(name="Aptos", size=10, bold=True, color=ERROR_TEXT)
        if value == 0:
            return FILL_SUCCESS, Font(name="Aptos", size=10, bold=True, color=SUCCESS_TEXT)
    return None


def _expiry_style(header: str, value: object, generated_date: date):
    h = header.strip().lower()
    if not (h in {"exp", "exp date", "expiry", "expiry date"} or "expiry" in h):
        return None
    expiry = None
    if isinstance(value, datetime):
        expiry = value.date()
    elif isinstance(value, date):
        expiry = value
    elif isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
        try:
            expiry = date.fromisoformat(value.strip())
        except ValueError:
            expiry = None
    if expiry is None:
        return None
    days = (expiry - generated_date).days
    if days < 0:
        return FILL_ERROR, Font(name="Aptos", size=10, bold=True, color=ERROR_TEXT)
    if days <= 90:
        return FILL_WARNING, Font(name="Aptos", size=10, bold=True, color=WARNING_TEXT)
    return None


def _styled_cell(ws, value, *, font=FONT_BODY, fill=FILL_WHITE, alignment=ALIGN_LEFT, border=CELL_BORDER, number_format=None):
    cell = WriteOnlyCell(ws, value=value)
    cell.font = font
    cell.fill = fill
    cell.alignment = alignment
    cell.border = border
    if number_format:
        cell.number_format = number_format
    return cell


def _band_row(ws, width: int, value: str, *, fill, font, height: float, row_number: int, alignment=ALIGN_LEFT):
    row = []
    for idx in range(width):
        row.append(_styled_cell(ws, value if idx == 0 else "", font=font, fill=fill, alignment=alignment, border=Border()))
    ws.append(row)
    ws.row_dimensions[row_number].height = height


def _column_letter(index: int) -> str:
    letters = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _cleanup_write_only_workbook(wb) -> None:
    """Best-effort cleanup for openpyxl write-only temp files after an aborted export."""
    for sheet in getattr(wb, "worksheets", ()):
        writer = getattr(sheet, "_writer", None)
        for stream in (getattr(sheet, "_rows", None), getattr(writer, "xf", None)):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        try:
            sheet._rows = None
        except Exception:
            pass
        if writer is not None:
            try:
                writer.cleanup()
            except Exception:
                pass
            try:
                writer.xf = None
            except Exception:
                pass


def _build_xlsx_response_bytes(
    headers: list[str],
    rows: Iterable[Iterable],
    *,
    report_name: str = "ERP Report",
    sheet_name: str | None = None,
    filters: Mapping[str, object] | None = None,
    summary_metrics: Sequence[tuple[str, object]] | None = None,
    total_columns: Sequence[str] | None = None,
    generated_date: date | None = None,
    company_title: str = COMPANY_TITLE,
    extra_sheets: Sequence[Mapping[str, object]] | None = None,
    text_columns: Iterable[str] | None = None,
    wrap_columns: Iterable[str] | None = None,
    column_widths: Mapping[str, float] | None = None,
) -> BinaryIO:
    report_date = generated_date or _business_date()
    headers = [str(h) for h in headers]
    column_count = len(headers)
    text_columns, wrap_columns = set(text_columns or ()), set(wrap_columns or ())
    if not column_count:
        raise ValueError("Excel report requires at least one column header.")

    wb = Workbook(write_only=True)
    configure_report_calculation(wb)
    ws = wb.create_sheet(_clean_sheet_name(sheet_name or report_name))
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = f"A{DATA_START_ROW}"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape" if column_count >= 7 else "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_margins = PageMargins(left=0.35, right=0.35, top=0.55, bottom=0.55, header=0.2, footer=0.25)
    ws.print_title_rows = f"{TABLE_HEADER_ROW}:{TABLE_HEADER_ROW}"
    ws.oddHeader.center.text = f"{company_title} | {report_name}"
    ws.oddHeader.center.size = 9
    ws.oddHeader.center.color = MUTED
    ws.oddFooter.left.text = report_name
    ws.oddFooter.right.text = "Page &P of &N"
    ws.oddFooter.left.size = 8
    ws.oddFooter.right.size = 8
    ws.oddFooter.left.color = MUTED
    ws.oddFooter.right.color = MUTED

    for idx, header in enumerate(headers, start=1):
        ws.column_dimensions[_column_letter(idx)].width = (column_widths or {}).get(header, _column_width(header))

    _band_row(ws, column_count, company_title, fill=FILL_NAVY, font=FONT_TITLE, height=25, row_number=1)
    _band_row(ws, column_count, report_name.upper(), fill=FILL_BLUE_PALE, font=FONT_REPORT, height=22, row_number=2)

    has_totals = bool(total_columns)
    substitutions = {}
    count_value = _new_metric_placeholder(substitutions, EXCEL_RECORD_COUNT)
    meta = ["" for _ in headers]
    meta[0] = "Generated Date"
    if column_count > 1:
        meta[1] = report_date
    if column_count > 2:
        meta[2] = "Total Records"
    if column_count > 3:
        meta[3] = count_value
    meta_row = []
    for idx, value in enumerate(meta):
        if idx in {0, 2}:
            meta_row.append(_styled_cell(ws, value, font=FONT_META_LABEL, fill=FILL_WHITE, alignment=ALIGN_LEFT, border=Border()))
        elif idx == 1:
            meta_row.append(_styled_cell(ws, value, font=FONT_META_VALUE, fill=FILL_WHITE, alignment=ALIGN_LEFT, border=Border(), number_format=EXCEL_DATE_FORMAT))
        elif idx == 3:
            meta_row.append(_styled_cell(ws, value, font=FONT_KPI_VALUE, fill=FILL_WHITE, alignment=ALIGN_LEFT, border=Border(), number_format="#,##0"))
        else:
            meta_row.append(_styled_cell(ws, value, font=FONT_META_VALUE, fill=FILL_WHITE, alignment=ALIGN_LEFT, border=Border()))
    ws.append(meta_row)
    ws.row_dimensions[3].height = 19

    filter_text = _filter_summary(filters)
    filter_row = []
    for idx in range(column_count):
        if idx == 0:
            filter_row.append(_styled_cell(ws, "REPORT FILTERS", font=FONT_META_LABEL, fill=FILL_BLUE_SOFT, alignment=ALIGN_LEFT, border=Border()))
        elif idx == 1:
            filter_row.append(_styled_cell(ws, filter_text, font=FONT_META_VALUE, fill=FILL_BLUE_SOFT, alignment=ALIGN_LEFT_WRAP, border=Border()))
        else:
            filter_row.append(_styled_cell(ws, "", font=FONT_META_VALUE, fill=FILL_BLUE_SOFT, alignment=ALIGN_LEFT, border=Border()))
    ws.append(filter_row)
    ws.row_dimensions[4].height = 26 if len(filter_text) > 80 else 20

    metrics = list(summary_metrics or [])
    if not metrics:
        metrics = [("MATCHING RECORDS", EXCEL_RECORD_COUNT)]
    metrics = metrics[: max(1, min(3, column_count // 2))]
    requested_sum_columns = {m.column for _, m in metrics if isinstance(m, ExcelReportMeasure) and m.kind == "sum"}
    for column in requested_sum_columns:
        if column not in headers:
            raise ValueError(f"Unknown Excel total metric column: {column}")
    sums_by_index = {index: 0 for index, header in enumerate(headers) if header in requested_sum_columns}
    kpi_row = []
    metric_index = 0
    col_index = 0
    while col_index < column_count:
        if metric_index < len(metrics):
            label, value = metrics[metric_index]
            kpi_row.append(_styled_cell(ws, str(label).upper(), font=FONT_KPI_LABEL, fill=FILL_BLUE_PALE, alignment=ALIGN_LEFT, border=Border()))
            col_index += 1
            if col_index < column_count:
                if isinstance(value, ExcelReportMeasure):
                    value = _new_metric_placeholder(substitutions, value)
                number_format = "#,##0" if isinstance(value, Number) or (isinstance(value, str) and value.startswith("=")) else None
                kpi_row.append(_styled_cell(ws, value, font=FONT_KPI_VALUE, fill=FILL_BLUE_PALE, alignment=ALIGN_RIGHT if number_format else ALIGN_LEFT, border=Border(), number_format=number_format))
                col_index += 1
            metric_index += 1
        else:
            kpi_row.append(_styled_cell(ws, "", fill=FILL_BLUE_PALE, border=Border()))
            col_index += 1
    ws.append(kpi_row)
    ws.row_dimensions[5].height = 24

    ws.append([_styled_cell(ws, "", fill=FILL_WHITE, border=Border()) for _ in headers])
    ws.append([_styled_cell(ws, "", fill=FILL_WHITE, border=Border()) for _ in headers])

    header_row = []
    for header in headers:
        alignment = ALIGN_HEADER_RIGHT if _is_quantity_header(header) else ALIGN_HEADER_LEFT
        header_row.append(_styled_cell(ws, quantity_label(header), font=FONT_HEADER, fill=FILL_NAVY, alignment=alignment, border=HEADER_BORDER))
    ws.append(header_row)
    ws.row_dimensions[TABLE_HEADER_ROW].height = 30

    totals_by_index: dict[int, float] = {}
    total_headers = {str(h) for h in (total_columns or [])}
    for idx, header in enumerate(headers):
        if header in total_headers:
            totals_by_index[idx] = 0

    row_count = 0
    record_count = 0
    max_data_rows = XLSX_MAX_ROWS - TABLE_HEADER_ROW - (1 if totals_by_index else 0)
    row_style_cache = {}
    row_iterator = iter(rows)
    while True:
        try:
            raw_row = next(row_iterator)
        except StopIteration:
            break
        except Exception:
            _cleanup_write_only_workbook(wb)
            raise
        if row_count >= max_data_rows:
            _cleanup_write_only_workbook(wb)
            raise ExcelExportError(f"The requested export exceeds the XLSX worksheet row limit of {XLSX_MAX_ROWS:,} rows. Narrow the filters or use a smaller authorized dataset.")
        values = list(raw_row)
        if len(values) < column_count:
            values += [""] * (column_count - len(values))
        elif len(values) > column_count:
            values = values[:column_count]

        row_count += 1
        if not getattr(raw_row, "excel_is_continuation", False):
            record_count += 1
        base_fill = FILL_ALT if row_count % 2 == 0 else FILL_WHITE
        base_font = FONT_BODY
        row_color = getattr(raw_row, "excel_background", None)
        row_text = getattr(raw_row, "excel_foreground", None)
        typed_color = bool(isinstance(row_color, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", row_color)
                           and row_text in {"#000000", "#FFFFFF"})
        if typed_color:
            style_key = (row_color, row_text)
            if style_key not in row_style_cache:
                colored_font = copy(FONT_BODY); colored_font.color = row_text[1:]
                row_style_cache[style_key] = (PatternFill("solid", fgColor=row_color[1:]), colored_font)
            base_fill, base_font = row_style_cache[style_key]
        rendered = []
        row_needs_wrap = False
        for idx, (header, raw_value) in enumerate(zip(headers, values)):
            normalized = _normalize_date_value(header, _safe(raw_value))
            fill = base_fill
            font = base_font
            number_format = None
            alignment = ALIGN_LEFT

            if header in text_columns:
                normalized = _safe(str(raw_value)) if raw_value is not None else ""
                number_format = "@"
            if header in wrap_columns:
                alignment = ALIGN_LEFT_WRAP
                row_needs_wrap = row_needs_wrap or bool(str(normalized))
            elif header in ("Pallet Capacity", "Product Net Weight") and sheet_name == "Items":
                alignment = ALIGN_RIGHT
                number_format = "General" if isinstance(normalized, Number) else "@"
            elif _is_quantity_header(header):
                alignment = ALIGN_RIGHT
                if isinstance(normalized, Number):
                    number_format = "#,##0"
            elif isinstance(normalized, Decimal) or any(token in header.lower() for token in ("price", "amount", "value")):
                alignment = ALIGN_RIGHT
                if isinstance(normalized, Number):
                    number_format = "#,##0.000"
            elif _is_long_text_header(header) or header in {"PO Comments", "Line Comments"}:
                alignment = ALIGN_LEFT_WRAP
                row_needs_wrap = row_needs_wrap or bool(str(normalized))
            elif isinstance(normalized, (date, datetime)):
                number_format = EXCEL_DATE_FORMAT if not isinstance(normalized, datetime) else EXCEL_DATETIME_FORMAT

            status_style = _status_style(normalized) if _is_status_header(header) else None
            quantity_style = _special_quantity_style(header, normalized) if _is_quantity_header(header) else None
            expiry_style = _expiry_style(header, normalized, report_date)
            special = quantity_style or expiry_style or status_style
            if special and not typed_color:
                fill, font = special

            if idx in totals_by_index and isinstance(normalized, Number):
                totals_by_index[idx] += normalized
            if idx in sums_by_index and isinstance(normalized, Number):
                sums_by_index[idx] += normalized

            rendered.append(_styled_cell(ws, normalized, font=font, fill=fill, alignment=alignment, border=CELL_BORDER, number_format=number_format))
        # Write-only worksheets serialize a row when it is appended. Set the
        # opt-in Procurement height first so wrapped comments are not clipped.
        explicit_height = getattr(raw_row, "excel_row_height", None)
        if explicit_height is not None:
            ws.row_dimensions[TABLE_HEADER_ROW + row_count].height = min(409, max(15, float(explicit_height)))
        ws.append(rendered)
        if explicit_height is None and row_needs_wrap:
            ws.row_dimensions[TABLE_HEADER_ROW + row_count].height = 30

    last_data_row = TABLE_HEADER_ROW + row_count
    if totals_by_index:
        total_row = []
        for idx, header in enumerate(headers):
            if idx == 0:
                value, alignment, number_format = "TOTAL", ALIGN_LEFT, None
            elif idx in totals_by_index:
                value, alignment, number_format = totals_by_index[idx], ALIGN_RIGHT, "#,##0"
            else:
                value, alignment, number_format = "", ALIGN_LEFT, None
            total_row.append(_styled_cell(ws, value, font=FONT_TOTAL, fill=FILL_TOTAL, alignment=alignment, border=TOTAL_BORDER, number_format=number_format))
        ws.append(total_row)
        ws.row_dimensions[last_data_row + 1].height = 23

    filter_end_row = last_data_row if row_count else TABLE_HEADER_ROW
    ws.auto_filter.ref = f"A{TABLE_HEADER_ROW}:{_column_letter(column_count)}{filter_end_row}"
    print_end = last_data_row + (1 if totals_by_index else 0)
    if print_end < TABLE_HEADER_ROW:
        print_end = TABLE_HEADER_ROW
    ws.print_area = f"A1:{_column_letter(column_count)}{print_end}"

    final_replacements = {
        sentinel: _resolved_metric(measure, row_count=record_count, headers=headers, sums=sums_by_index)
        for sentinel, measure in substitutions.items()
    }
    for spec in extra_sheets or ():
        append_report_detail_sheet(wb, spec, company_title=company_title)
    return _finalize_report_workbook(wb, final_replacements)


def append_report_detail_sheet(workbook, spec, *, company_title=COMPANY_TITLE):
    """Append read-only detail history without rebuilding the main report or totals."""
    headers = [str(value) for value in spec["headers"]]
    ws = workbook.create_sheet(_clean_sheet_name(str(spec["name"])))
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "A5"
    ws.print_title_rows = "4:4"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins = PageMargins(left=.3, right=.3, top=.4, bottom=.4)
    text_columns = set(spec.get("text_columns", ()))
    wrap_columns = set(spec.get("wrap_columns", ()))
    for index, header in enumerate(headers, 1):
        ws.column_dimensions[_column_letter(index)].width = (spec.get("widths") or {}).get(header, _column_width(header))
    # Merge the title/note across the report width, including write-only exports.
    # A long explanatory note must not be clipped into the first identifier cell.
    last_column = _column_letter(len(headers))
    for row_number in (1, 2, 3):
        ws.merged_cells.add(f"A{row_number}:{last_column}{row_number}")
    ws.row_dimensions[1].height = 25
    ws.row_dimensions[2].height = 23
    ws.row_dimensions[3].height = 31
    ws.row_dimensions[4].height = 32
    ws.append([_styled_cell(ws, company_title if i == 0 else None, font=FONT_TITLE, fill=FILL_NAVY) for i in range(len(headers))])
    ws.append([_styled_cell(ws, str(spec["name"]), font=FONT_REPORT)])
    ws.append([_styled_cell(ws, spec.get("note", "Read-only detail records; summary totals are not additive across repeated report rows."), alignment=ALIGN_LEFT_WRAP)])
    ws.append([_styled_cell(ws, quantity_label(h), font=FONT_HEADER, fill=FILL_NAVY, alignment=ALIGN_HEADER_RIGHT if _is_quantity_header(h) else ALIGN_HEADER_LEFT) for h in headers])
    count = 0
    for row in spec["rows"]:
        count += 1
        if count > XLSX_MAX_ROWS - 4:
            raise ExcelExportError("Report detail history exceeds the Excel sheet limit. Narrow the report filters.")
        cells = []
        for header, value in zip(headers, row):
            value = _safe(value)
            fmt = None
            alignment = ALIGN_LEFT_WRAP if header in wrap_columns else ALIGN_LEFT
            if header in text_columns:
                value, fmt = str(value or ""), "@"
            elif isinstance(value, datetime):
                # All application timestamps are explicitly converted by the caller.
                value = value.replace(tzinfo=None)
                fmt = EXCEL_DATETIME_FORMAT
            elif isinstance(value, date):
                fmt = EXCEL_DATE_FORMAT
            elif isinstance(value, Number):
                alignment, fmt = ALIGN_RIGHT, "#,##0" if value == int(value) else "#,##0.###"
            cells.append(_styled_cell(ws, value, fill=FILL_ALT if count % 2 == 0 else FILL_WHITE,
                                      alignment=alignment, number_format=fmt))
        ws.append(cells)
    end = count + 4
    ws.auto_filter.ref = f"A4:{_column_letter(len(headers))}{end}"
    ws.print_area = f"A1:{_column_letter(len(headers))}{end}"
    return ws


def xlsx_response_bytes(
    headers: list[str],
    rows: Iterable[Iterable],
    *,
    report_name: str = "ERP Report",
    sheet_name: str | None = None,
    filters: Mapping[str, object] | None = None,
    summary_metrics: Sequence[tuple[str, object]] | None = None,
    total_columns: Sequence[str] | None = None,
    generated_date: date | None = None,
    company_title: str = COMPANY_TITLE,
    extra_sheets: Sequence[Mapping[str, object]] | None = None,
    text_columns: Iterable[str] | None = None,
    wrap_columns: Iterable[str] | None = None,
    column_widths: Mapping[str, float] | None = None,
) -> BinaryIO:
    try:
        return _build_xlsx_response_bytes(
            headers,
            rows,
            report_name=report_name,
            sheet_name=sheet_name,
            filters=filters,
            summary_metrics=summary_metrics,
            total_columns=total_columns,
            generated_date=generated_date,
            company_title=company_title,
            extra_sheets=extra_sheets,
            text_columns=text_columns, wrap_columns=wrap_columns, column_widths=column_widths,
        )
    except ExcelExportError:
        raise
    except Exception as exc:
        if has_app_context():
            current_app.logger.exception("Excel report generation failed: %s", report_name)
        raise ExcelExportError("Unable to generate Excel report.") from exc


def xlsx_multi_sheet_response_bytes(
    sheets: Sequence[Mapping[str, object]],
    *,
    report_name: str = "ERP Report",
    filters: Mapping[str, object] | None = None,
    generated_date: date | None = None,
    company_title: str = COMPANY_TITLE,
) -> BinaryIO:
    """Generate a professional APEX multi-sheet workbook without loading datasets into memory.

    Multi-sheet reports use the same shared APEX report identity, header palette,
    typography, widths, filters, number/date formats and print conventions as the
    single-sheet ``xlsx_response_bytes`` helper. Data rows are still streamed to a
    spooled write-only workbook. Lightweight conditional-formatting rules provide
    banding/borders without allocating a unique style object for every text cell.
    """

    from openpyxl.formatting.rule import FormulaRule

    report_date = generated_date or _business_date()
    wb = Workbook(write_only=True)
    configure_report_calculation(wb)
    created = 0
    output = None
    substitutions: dict[int, object] = {}

    try:
        for spec in sheets:
            headers = [str(value) for value in (spec.get("headers") or [])]
            if not headers:
                raise ValueError("Excel sheet requires at least one header.")

            report_metadata = spec.get("report_metadata") or {}
            sheet_name = _clean_sheet_name(str(spec.get("name") or f"Sheet {created + 1}"))
            sheet_report_name = str(spec.get("report_name") or f"{report_name} — {sheet_name}")
            sheet_filters = spec.get("filters")
            if sheet_filters is None:
                sheet_filters = filters

            ws = wb.create_sheet(sheet_name)
            created += 1
            ws.sheet_view.showGridLines = False
            ws.freeze_panes = f"A{DATA_START_ROW}"
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.page_setup.orientation = "landscape" if len(headers) >= 7 else "portrait"
            ws.page_setup.fitToWidth = 1
            ws.page_setup.fitToHeight = 0
            ws.page_margins = PageMargins(
                left=0.35, right=0.35, top=0.55, bottom=0.55, header=0.2, footer=0.25
            )
            ws.print_title_rows = f"{TABLE_HEADER_ROW}:{TABLE_HEADER_ROW}"
            ws.oddHeader.center.text = f"{company_title} | {sheet_report_name}"
            ws.oddHeader.center.size = 9
            ws.oddHeader.center.color = MUTED
            ws.oddFooter.left.text = sheet_report_name
            ws.oddFooter.right.text = "Page &P of &N"
            ws.oddFooter.left.size = 8
            ws.oddFooter.right.size = 8
            ws.oddFooter.left.color = MUTED
            ws.oddFooter.right.color = MUTED

            for idx, header in enumerate(headers, start=1):
                dimension = ws.column_dimensions[_column_letter(idx)]
                dimension.width = float((spec.get("column_widths") or {}).get(header, _column_width(header)))
                # Column defaults keep streamed raw cells in the same Aptos/APEX
                # report family without allocating one Python style object per
                # ordinary text cell. Explicit header/status/date styles still
                # override these defaults where needed.
                dimension.font = FONT_BODY
                dimension.alignment = ALIGN_RIGHT if _is_quantity_header(header) else ALIGN_LEFT
                if _is_quantity_header(header):
                    dimension.number_format = "#,##0"
                elif _is_date_header(header):
                    dimension.number_format = EXCEL_DATE_FORMAT
                if header in (spec.get("text_columns") or ()):
                    dimension.number_format = "@"

            _band_row(
                ws, len(headers), company_title, fill=FILL_NAVY, font=FONT_TITLE, height=25, row_number=1
            )
            _band_row(
                ws, len(headers), sheet_report_name.upper(), fill=FILL_BLUE_PALE,
                font=FONT_REPORT, height=22, row_number=2
            )

            count_value = _new_metric_placeholder(substitutions, EXCEL_RECORD_COUNT)
            meta = ["" for _ in headers]
            meta[0] = "Generated Date"
            if len(headers) > 1:
                meta[1] = report_date
            if len(headers) > 2:
                meta[2] = "Total Records"
            if len(headers) > 3:
                meta[3] = count_value

            meta_row = []
            for idx, value in enumerate(meta):
                if idx in {0, 2}:
                    meta_row.append(_styled_cell(ws, value, font=FONT_META_LABEL, fill=FILL_WHITE, alignment=ALIGN_LEFT, border=Border()))
                elif idx == 1:
                    meta_row.append(_styled_cell(ws, value, font=FONT_META_VALUE, fill=FILL_WHITE, alignment=ALIGN_LEFT, border=Border(), number_format=EXCEL_DATE_FORMAT))
                elif idx == 3:
                    meta_row.append(_styled_cell(ws, value, font=FONT_KPI_VALUE, fill=FILL_WHITE, alignment=ALIGN_LEFT, border=Border(), number_format="#,##0"))
                else:
                    meta_row.append(_styled_cell(ws, value, font=FONT_META_VALUE, fill=FILL_WHITE, alignment=ALIGN_LEFT, border=Border()))
            ws.append(meta_row)
            ws.row_dimensions[3].height = 19

            filter_text = _filter_summary(sheet_filters)
            if report_metadata and not sheet_filters:
                filter_text = "No item filters applied — exporting all authorized Items."
            filter_row = []
            for idx in range(len(headers)):
                if idx == 0:
                    filter_row.append(_styled_cell(ws, "APPLIED ITEM FILTERS" if report_metadata else "REPORT FILTERS", font=FONT_META_LABEL, fill=FILL_BLUE_SOFT, alignment=ALIGN_LEFT, border=Border()))
                elif idx == 1:
                    filter_row.append(_styled_cell(ws, filter_text, font=FONT_META_VALUE, fill=FILL_BLUE_SOFT, alignment=ALIGN_LEFT_WRAP, border=Border()))
                else:
                    filter_row.append(_styled_cell(ws, "", font=FONT_META_VALUE, fill=FILL_BLUE_SOFT, alignment=ALIGN_LEFT, border=Border()))
            ws.append(filter_row)
            ws.row_dimensions[4].height = 26 if len(filter_text) > 80 else 20
            if report_metadata and len(headers) > 2:
                # This report's filter summary may describe several row filters.
                # Give it the existing metadata band, not a narrow NUPCO cell.
                ws.merged_cells.add(f"B4:{_column_letter(len(headers))}4")
                ws.row_dimensions[4].height = 30

            kpi_row = []
            for idx in range(len(headers)):
                if idx == 0:
                    kpi_row.append(_styled_cell(ws, "AUTHORIZED ITEM COUNT" if report_metadata else "MATCHING RECORDS", font=FONT_KPI_LABEL, fill=FILL_BLUE_PALE, alignment=ALIGN_LEFT, border=Border()))
                elif idx == 1:
                    kpi_row.append(_styled_cell(ws, count_value, font=FONT_KPI_VALUE, fill=FILL_BLUE_PALE, alignment=ALIGN_RIGHT, border=Border(), number_format="#,##0"))
                elif report_metadata and idx in {2, 3, 4, 5}:
                    value = {2: "EXPORT TYPE", 3: report_metadata.get("export_type", ""),
                             4: "SORT", 5: report_metadata.get("sort", "")}[idx]
                    kpi_row.append(_styled_cell(ws, _safe(value), font=FONT_META_LABEL if idx in {2, 4} else FONT_META_VALUE,
                                                fill=FILL_BLUE_PALE, alignment=ALIGN_LEFT, border=Border()))
                else:
                    kpi_row.append(_styled_cell(ws, "", fill=FILL_BLUE_PALE, border=Border()))
            ws.append(kpi_row)
            ws.row_dimensions[5].height = 24

            if report_metadata:
                # Existing two blank metadata rows; bounded text, no formulas,
                # expanded body formatting or table-header/pane changes.
                metadata_rows = (
                    (6, "INCLUDED OPTIONAL COLUMNS", str(report_metadata.get("optional_columns") or "None")),
                    (7, "REPORT SCOPE / GENERATED AT", str(report_metadata.get("scope_note") or "")
                         + " | Generated at: " + str(report_metadata.get("generated_at") or "")),
                )
                for row_number, label, text_value in metadata_rows:
                    cells = []
                    for idx in range(len(headers)):
                        value = label if idx == 0 else (text_value if idx == 1 else "")
                        cells.append(_styled_cell(ws, _safe(value), font=FONT_META_LABEL if idx == 0 else FONT_META_VALUE,
                                                  fill=FILL_WHITE, alignment=ALIGN_LEFT_WRAP, border=Border()))
                    ws.append(cells)
                    ws.row_dimensions[row_number].height = 30
                    if len(headers) > 2:
                        ws.merged_cells.add(f"B{row_number}:{_column_letter(len(headers))}{row_number}")
            else:
                ws.append([_styled_cell(ws, "", fill=FILL_WHITE, border=Border()) for _ in headers])
                ws.append([_styled_cell(ws, "", fill=FILL_WHITE, border=Border()) for _ in headers])

            header_row = []
            for header in headers:
                alignment = ALIGN_HEADER_RIGHT if _is_quantity_header(header) else ALIGN_HEADER_LEFT
                header_row.append(_styled_cell(ws, quantity_label(header), font=FONT_HEADER, fill=FILL_NAVY, alignment=alignment, border=HEADER_BORDER))
            ws.append(header_row)
            ws.row_dimensions[TABLE_HEADER_ROW].height = 30

            row_count = 0
            max_data_rows = XLSX_MAX_ROWS - TABLE_HEADER_ROW
            for raw_row in iter(spec.get("rows") or ()):
                if row_count >= max_data_rows:
                    raise ExcelExportError(
                        f"The requested export exceeds the XLSX worksheet row limit of {XLSX_MAX_ROWS:,} rows. "
                        "Narrow the filters or use a smaller authorized dataset."
                    )
                values = list(raw_row)
                if len(values) < len(headers):
                    values += [""] * (len(headers) - len(values))
                elif len(values) > len(headers):
                    values = values[: len(headers)]

                rendered = []
                for header, raw_value in zip(headers, values):
                    # Body values stay streaming-friendly. Shared column defaults
                    # carry Aptos typography/alignment/number formats, while a
                    # small fixed set of worksheet rules below supplies APEX row
                    # borders/banding. Avoid per-cell style allocation here so
                    # 100k+/200k row exports retain the existing scale profile.
                    value = _normalize_date_value(header, _safe(raw_value))
                    explicit_format = (spec.get("number_formats") or {}).get(header)
                    if explicit_format and isinstance(value, (Number, Decimal)) and not isinstance(value, bool):
                        value = _styled_cell(ws, value, number_format=explicit_format, alignment=ALIGN_RIGHT, border=Border())
                    elif isinstance(value, (date, datetime)):
                        value = _styled_cell(ws, value,
                            number_format=EXCEL_DATETIME_FORMAT if isinstance(value, datetime) else EXCEL_DATE_FORMAT,
                            alignment=ALIGN_LEFT, border=Border())
                    elif spec.get("typed_value_formats"):
                        fmt = EXCEL_DATE_FORMAT if isinstance(value, (date, datetime)) else "#,##0.###" if isinstance(value, (Decimal, float)) else "#,##0" if isinstance(value, int) and not isinstance(value, bool) else "@" if isinstance(value, str) and header in (spec.get("text_columns") or ()) else None
                        wrap = header in (spec.get("wrap_columns") or ())
                        if fmt or wrap:
                            value = _styled_cell(ws, value, number_format=fmt,
                                alignment=ALIGN_LEFT_WRAP if wrap and fmt in (None, "@") else ALIGN_RIGHT if fmt and fmt != "@" else ALIGN_LEFT,
                                border=Border())
                    rendered.append(value)
                ws.append(rendered)
                row_count += 1

            substitutions[count_value] = row_count
            last_data_row = TABLE_HEADER_ROW + row_count
            filter_end_row = last_data_row if row_count else TABLE_HEADER_ROW
            last_col = _column_letter(len(headers))
            ws.auto_filter.ref = f"A{TABLE_HEADER_ROW}:{last_col}{filter_end_row}"
            ws.print_area = f"A1:{last_col}{filter_end_row}"

            if row_count:
                data_range = f"A{DATA_START_ROW}:{last_col}{last_data_row}"
                # One always-on rule provides the restrained cell grid. Alternate
                # row fill is applied only to non-status columns so semantic
                # SFDA/Flag status fills remain visible instead of being painted
                # over by zebra banding.
                ws.conditional_formatting.add(
                    data_range, FormulaRule(formula=["TRUE"], border=CELL_BORDER)
                )
                non_status_segments = []
                segment_start = None
                for col_index, header in enumerate(headers, start=1):
                    if _is_status_header(header):
                        if segment_start is not None:
                            non_status_segments.append((segment_start, col_index - 1))
                            segment_start = None
                    elif segment_start is None:
                        segment_start = col_index
                if segment_start is not None:
                    non_status_segments.append((segment_start, len(headers)))
                for start_col, end_col in non_status_segments:
                    band_range = (
                        f"{_column_letter(start_col)}{DATA_START_ROW}:"
                        f"{_column_letter(end_col)}{last_data_row}"
                    )
                    ws.conditional_formatting.add(
                        band_range, FormulaRule(formula=["MOD(ROW(),2)=0"], fill=FILL_ALT)
                    )
                for header, palette in (spec.get("status_colors") or {}).items():
                    if header not in headers:
                        continue
                    letter = _column_letter(headers.index(header) + 1)
                    for label, color in palette.items():
                        escaped = str(label).replace('"', '""')
                        ws.conditional_formatting.add(
                            f"{letter}{DATA_START_ROW}:{letter}{last_data_row}",
                            FormulaRule(formula=[f'${letter}{DATA_START_ROW}="{escaped}"'],
                                        fill=PatternFill('solid', fgColor=str(color))))

        if not created:
            raise ValueError("Excel workbook requires at least one sheet.")

        return _finalize_report_workbook(wb, substitutions)
    except Exception as exc:
        if output is not None:
            try:
                output.close()
            except Exception:
                pass
        _cleanup_write_only_workbook(wb)
        if isinstance(exc, ExcelExportError):
            raise
        if has_app_context():
            current_app.logger.exception("Multi-sheet Excel report generation failed")
        raise ExcelExportError("Unable to generate Excel report.") from exc


# Upload templates are generated dynamically from the current PostgreSQL master-data snapshot.
# The workbook remains macro-free; hidden helper sheets and named ranges provide scalable
# validation lists while the backend revalidates every relationship at upload time.
TEMPLATE_INPUT_ROWS = 1000
TEMPLATE_INPUT_FILL = PatternFill("solid", fgColor="FFFDF5")
TEMPLATE_CALCULATED_FILL = PatternFill("solid", fgColor="EEF2F6")


def _template_header(ws, headers: Sequence[str]) -> None:
    ws.append(list(headers))
    for cell in ws[1]:
        cell.font = Font(name="Aptos", size=10, bold=True, color=WHITE)
        cell.fill = FILL_NAVY
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 28
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{chr(64 + len(headers))}1" if len(headers) <= 26 else None


def _helper_sheet(wb, title: str, headers: Sequence[str], rows: Sequence[Sequence[object]]):
    ws = wb.create_sheet(title)
    ws.append(list(headers))
    for row in rows:
        ws.append([_safe(value) for value in row])
    # Named ranges need at least one target cell even when a master currently has no active rows.
    if ws.max_row < 2:
        ws.append([""] * len(headers))
    ws.sheet_state = "veryHidden"
    ws.protection.sheet = True
    return ws


def _named_range(wb, name: str, sheet_name: str, column_letter: str, last_row: int) -> None:
    last = max(2, int(last_row))
    escaped = sheet_name.replace("'", "''")
    wb.defined_names.add(DefinedName(name, attr_text=f"'{escaped}'!${column_letter}$2:${column_letter}${last}"))


def _list_validation(ws, target: str, formula1: str, *, title: str, message: str, allow_blank: bool = False) -> None:
    validation = DataValidation(type="list", formula1=formula1, allow_blank=allow_blank)
    validation.errorTitle = title
    validation.error = message
    validation.promptTitle = title
    validation.prompt = message
    validation.showErrorMessage = True
    validation.showInputMessage = True
    ws.add_data_validation(validation)
    validation.add(target)




def _date_validation(ws, target: str, *, operator: str, formula1: str, title: str, message: str) -> None:
    cell = target.split(":", 1)[0]
    comparator = {"lessThan": "<", "greaterThan": ">"}[operator]
    text_date = (f'AND(ISTEXT({cell}),OR(LEN({cell})=8,LEN({cell})=10),'
                 f'MID({cell},3,1)="-",MID({cell},6,1)="-")')
    check = f'OR(AND(ISNUMBER({cell}),{cell}{comparator}{formula1}),{text_date})'
    validation = DataValidation(type="custom", formula1=check, allow_blank=False)
    validation.errorTitle = title
    validation.error = message
    validation.promptTitle = title
    validation.prompt = message
    validation.showErrorMessage = True
    validation.showInputMessage = True
    ws.add_data_validation(validation)
    validation.add(target)


def _positive_integer_validation(ws, target: str, *, title: str, message: str) -> None:
    validation = DataValidation(type="whole", operator="greaterThan", formula1="0", allow_blank=False)
    validation.errorTitle = title
    validation.error = message
    validation.promptTitle = title
    validation.prompt = message
    validation.showErrorMessage = True
    validation.showInputMessage = True
    ws.add_data_validation(validation)
    validation.add(target)

def item_template_bytes(*, suppliers: Sequence[Mapping[str, object]] = (), item_types: Sequence[Mapping[str, object]] = ()) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Items"
    wb.properties.identifier = 'APEX-ITEMS-0400'
    headers = ["Item Code","NUPCO Code","NUPCO Trade Code","Item Name","Item Type","Supplier",
               "Pack Size","Pallet Capacity","Product Net Weight","Stock UOM","Barcode","SFDA","Shelf Life (days)",
               "Item ID","Factory Order UOM","Status","Parent Item ID","Flavour ID","Flavour Name"]
    _template_header(ws, headers)

    supplier_rows = [
        [row.get("supplier_id", ""), row.get("company_name", "")]
        for row in suppliers
        if str(row.get("company_name", "") or "").strip()
    ]
    item_type_rows = [
        [
            row.get("item_type_id", ""),
            row.get("code", ""),
            row.get("name", ""),
            row.get("display") or f"{row.get('code', '')} — {row.get('name', '')}".strip(" —"),
        ]
        for row in item_types
        if str(row.get("code", "") or "").strip()
    ]
    suppliers_ws = _helper_sheet(wb, "_SUPPLIERS", ["Supplier ID", "Company Name"], supplier_rows)
    types_ws = _helper_sheet(wb, "_ITEM_TYPES", ["Item Type ID", "Code", "Name", "Display"], item_type_rows)
    _named_range(wb, "ACTIVE_SUPPLIERS", suppliers_ws.title, "B", len(supplier_rows) + 1)
    _named_range(wb, "ACTIVE_ITEM_TYPES", types_ws.title, "D", len(item_type_rows) + 1)

    from apex_runtime.stock_units import catalog
    from SIERRA_HEALTHCARE.app.modules.items.excel_units import display
    options = [[display(code), name, code]
               for code,(name,_) in catalog()[0].items()]
    units=_helper_sheet(wb,"_STOCK_UNITS",["Entry","Unit","Code"],options)
    _named_range(wb,"STOCK_UNITS",units.title,"A",len(options)+1)
    _list_validation(ws,f"J2:J{TEMPLATE_INPUT_ROWS+1}","=STOCK_UNITS",title="Stock UOM",message="Select or type a unit name or catalogue code. Leave blank to retain the current unit.",allow_blank=True)
    ws.data_validations.dataValidation[-1].showErrorMessage = False
    from openpyxl.comments import Comment
    for col, note in {
        "A":"Unique Item Code. Enter as text to retain leading zeros.",
        "B":"Optional shared NUPCO Code. Never used to match an Item Master update.",
        "C":"Unique NUPCO Trade Code. Digits only. Optional for raw materials.",
        "E":"Leave blank for unassigned new items or to keep the current classification.",
        "H":"Optional units per pallet for the parent item. Use whole pieces for PCS. A blank retains the saved capacity.",
        "I":"Product Net Weight is independent of Pallet Capacity.",
        "J":"Select a Stock UOM for new raw materials. A blank preserves existing stock units.",
        "K":"Use text to preserve leading zeros.",
        "M":"Shelf life in whole days.",
        "N":"Permanent Item ID from export. Use it when changing both unique codes.",
        "O":"Sierra Life order packaging only. Blank keeps the existing unit.",
        "Q":"For a flavour row enter its parent Item ID, fill Item Code with the flavour code, and add the Flavour Name.",
        "R":"Keep the exported ID to amend this flavour. Leave blank for new flavours.",
        "S":"Enter only the flavour on its own row, e.g. Vanilla. Leave these three columns blank for parent products."
    }.items():
        ws[col+"1"].comment=Comment(note,"APEX GEN2")
    widths=dict(zip("ABCDEFGHIJKLMNOPQRS",(22,22,25,40,27,38,18,26,26,24,24,22,22,22,25,15,24,24,36)))
    for col, width in widths.items():
        ws.column_dimensions[col].width = width
    # Resolve the two input styles once, rather than looking up the same
    # fill, format and font in the workbook registry for every cell.
    text_columns = {1,2,3,7,10,11,12,14,15,17,18,19}
    for col in range(1,len(headers)+1):
        cell = ws.cell(2,col)
        cell.fill = TEMPLATE_INPUT_FILL
        if col in text_columns:
            cell.number_format = "@"
        style = cell._style
        for row in range(3,TEMPLATE_INPUT_ROWS+2):
            ws.cell(row,col)._style = style

    _list_validation(
        ws, f"F2:F{TEMPLATE_INPUT_ROWS + 1}", "=ACTIVE_SUPPLIERS",
        title="Supplier", allow_blank=True, message="Select an active Supplier from Supplier Master.",
    )
    _list_validation(
        ws, f"E2:E{TEMPLATE_INPUT_ROWS + 1}", "=ACTIVE_ITEM_TYPES",
        title="Item Type", allow_blank=True, message="Select an active Item Type from Item Type Master.",
    )

    # The server resolves omitted UOMs and Item Types against the live parent.
    last = TEMPLATE_INPUT_ROWS + 1
    validation = DataValidation(type="custom", allow_blank=True,
        formula1='OR(H2="",AND(Q2="",R2="",S2="",ISNUMBER(H2),H2>0,H2<1E15,ROUND(H2,9)=H2,OR(AND(J2<>"PCS",J2<>"H87"),INT(H2)=H2)))')
    validation.errorTitle = "Invalid Pallet Capacity"
    validation.error = "Use a positive parent item quantity with up to 9 decimal places. PCS must be whole."
    validation.promptTitle = "Pallet Capacity"
    validation.prompt = "Optional units per pallet. Leave blank to preserve the saved value."
    validation.showErrorMessage = validation.showInputMessage = True
    ws.add_data_validation(validation)
    validation.add(f"H2:H{last}")
    shelf = DataValidation(type="whole",operator="between",formula1="1",formula2="2147483647",allow_blank=True)
    shelf.error = "Shelf life must be a positive whole number of days."
    shelf.showErrorMessage = True
    ws.add_data_validation(shelf)
    shelf.add(f"M2:M{last}")
    _list_validation(ws, f"P2:P{last}", '"Active,Inactive"', title="Status", message="Choose Active or Inactive.", allow_blank=True)
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def inventory_template_bytes(*, items: Sequence[Mapping[str, object]] = (), locations: Sequence[Mapping[str, object]] = ()) -> BytesIO:
    wb = Workbook()
    wb.calculation.calcMode = "auto"
    wb.calculation.fullCalcOnLoad = True
    wb.calculation.forceFullCalc = True
    ws = wb.active
    ws.title = "Inventory Upload"
    headers = [
        "Select Item By", "Select Item", "Item Code", "NUPCO Trade Code", "Item Name",
        "Batch", "MFG Date", "EXP Date", "Location", "Location Quantity",
    ]
    _template_header(ws, headers)

    item_rows = [
        [
            row.get("item_id", ""), row.get("item_code", ""), row.get("nupco_code", ""), row.get("item_name", ""),
            row.get("supplier", ""), row.get("item_type", ""), row.get("nupco_shared_code") or "", row.get("flavour_id") or "",
        ]
        for row in items
        if str(row.get("item_code", "") or "").strip()
    ]
    location_rows = [
        [
            row.get("location_id", ""), row.get("main_location", ""), row.get("rack", ""), row.get("level", ""), row.get("display", ""),
        ]
        for row in locations
        if str(row.get("display", "") or "").strip()
    ]
    item_ws = _helper_sheet(
        wb, "_ITEM_MASTER", ["Item ID", "Item Code", "NUPCO Trade Code", "Item Name", "Supplier", "Item Type", "NUPCO Code","Flavour ID"], item_rows
    )
    location_ws = _helper_sheet(
        wb, "_LOCATIONS", ["Location ID", "Main Location", "Rack", "Level", "Display"], location_rows
    )
    empty_ws = _helper_sheet(wb, "_EMPTY", ["Value"], [[""]])

    _named_range(wb, "ITEM_CODES", item_ws.title, "B", len(item_rows) + 1)
    _named_range(wb, "ITEM_SHARED", item_ws.title, "G", len(item_rows) + 1)
    _named_range(wb, "ITEM_NUPCOS", item_ws.title, "C", len(item_rows) + 1)
    _named_range(wb, "ITEM_NAMES", item_ws.title, "D", len(item_rows) + 1)
    _named_range(wb, "ACTIVE_LOCATIONS", location_ws.title, "E", len(location_rows) + 1)
    _named_range(wb, "EMPTY_VALUES", empty_ws.title, "A", 2)

    widths = {
        "A": 18, "B": 30, "C": 20, "D": 20, "E": 38,
        "F": 20, "G": 16, "H": 16, "I": 32, "J": 18,
    }
    for col, width in widths.items():
        ws.column_dimensions[col].width = width

    select_formula = '=INDIRECT(IF($A2="Item Code","ITEM_CODES",IF($A2="NUPCO Trade Code","ITEM_NUPCOS",IF($A2="NUPCO Code","ITEM_SHARED",IF($A2="Item Name","ITEM_NAMES","EMPTY_VALUES")))))'
    _list_validation(
        ws, f"A2:A{TEMPLATE_INPUT_ROWS + 1}", '"Item Code,NUPCO Code,NUPCO Trade Code,Item Name"',
        title="Select Item By", message="Choose an identifier. For a shared number, use the exact Item Code or NUPCO Trade Code.",
    )
    _list_validation(
        ws, f"B2:B{TEMPLATE_INPUT_ROWS + 1}", select_formula,
        title="Select Item", message="For a product with flavours, choose the flavour Item Code or the full name including its flavour.",
    )
    _list_validation(
        ws, f"I2:I{TEMPLATE_INPUT_ROWS + 1}", "=ACTIVE_LOCATIONS",
        title="Location", message="Select a current active Location from Location Master.",
    )
    _date_validation(
        ws, f"G2:G{TEMPLATE_INPUT_ROWS + 1}", operator="lessThan", formula1="TODAY()",
        title="MFG Date", message="MFG must be before today. Use DD-MM-YYYY or DD-MM-YY (20YY), or a real Excel date. Text dates are checked on upload.",
    )
    _date_validation(
        ws, f"H2:H{TEMPLATE_INPUT_ROWS + 1}", operator="greaterThan", formula1="IF(ISNUMBER(G2),G2,0)",
        title="EXP Date", message="EXP must follow MFG. Inventory requires future EXP. Expired Stock requires past EXP. APEX checks Saudi dates on upload.",
    )
    _positive_integer_validation(
        ws, f"J2:J{TEMPLATE_INPUT_ROWS + 1}",
        title="Location Quantity", message="Enter a whole number greater than zero.",
    )

    last_item_row = max(2, len(item_rows) + 1)
    for row in range(2, TEMPLATE_INPUT_ROWS + 2):
        # User-entry cells.
        for col in (1, 2, 6, 7, 8, 9, 10):
            ws.cell(row=row, column=col).fill = TEMPLATE_INPUT_FILL
        # Formula-driven canonical identifiers are visually read-only.
        for col in (3, 4, 5):
            ws.cell(row=row, column=col).fill = TEMPLATE_CALCULATED_FILL

        ws.cell(row=row, column=1).number_format = "@"
        ws.cell(row=row, column=2).number_format = "@"
        ws.cell(row=row, column=3).number_format = "@"
        ws.cell(row=row, column=4).number_format = "@"
        ws.cell(row=row, column=6).number_format = "@"
        ws.cell(row=row, column=7).number_format = EXCEL_DATE_FORMAT
        ws.cell(row=row, column=8).number_format = EXCEL_DATE_FORMAT

        # Only a unique, exact match may prefill an identifier. Validate again on upload.
        def identifier_formula(result):
            expr = '""'
            for mode, col in (('Item Code','B'),('NUPCO Code','G'),('NUPCO Trade Code','C'),('Item Name','D')):
                source = f'_ITEM_MASTER!${col}$2:${col}${last_item_row}'
                values = f'_ITEM_MASTER!${result}$2:${result}${last_item_row}'
                match = f'INDEX({values},MATCH(SUBSTITUTE(SUBSTITUTE(SUBSTITUTE($B{row},"~","~~"),"*","~*"),"?","~?"),{source},0))'
                pick = f'IF(SUMPRODUCT(--({source}=$B{row}))=1,IFERROR({match}&"",""),"")'
                if col in ('C','G'):
                    # NUPCO identifies a parent even when it has just one child.
                    child = f'_ITEM_MASTER!$H$2:$H${last_item_row}'
                    pick = f'IF(SUMPRODUCT(--({source}=$B{row}),--({child}<>""))=0,{pick},"")'
                expr = f'IF($A{row}="{mode}",{pick},{expr})'
            return f'=IF($B{row}="","",{expr})'
        code_formula, nupco_formula, name_formula = map(identifier_formula, "BCD")
        ws.cell(row=row, column=3, value=code_formula)
        ws.cell(row=row, column=4, value=nupco_formula)
        ws.cell(row=row, column=5, value=name_formula)

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output

def location_template_bytes(*, warehouses: Sequence[Mapping[str, object]] = ()) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Locations"
    headers = ["Warehouse", "Rack", "Level"]
    _template_header(ws, headers)

    warehouse_rows = [
        [
            row.get("warehouse_id", ""), row.get("warehouse_code", ""), row.get("warehouse_name", ""),
            "YES" if row.get("is_rack_based") else "NO",
            f"{row.get('warehouse_code', '')} — {row.get('warehouse_name', '')}".strip(" —"),
        ]
        for row in warehouses
        if str(row.get("warehouse_code", "") or "").strip()
    ]
    helper = _helper_sheet(wb, "_WAREHOUSES", ["Warehouse ID", "Code", "Name", "Rack Based", "Display"], warehouse_rows)
    _named_range(wb, "ACTIVE_WAREHOUSE_CODES", helper.title, "B", len(warehouse_rows) + 1)
    _list_validation(
        ws, f"A2:A{TEMPLATE_INPUT_ROWS + 1}", "=ACTIVE_WAREHOUSE_CODES",
        title="Warehouse", message="Select a current active Warehouse code from Warehouse Master.",
    )
    ws.freeze_panes = "A2"
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 22
    ws.column_dimensions["C"].width = 16
    for row in range(2, TEMPLATE_INPUT_ROWS + 2):
        for col in range(1, 4):
            ws.cell(row=row, column=col).fill = TEMPLATE_INPUT_FILL
            ws.cell(row=row, column=col).number_format = "@"
    output = BytesIO(); wb.save(output); output.seek(0); return output


