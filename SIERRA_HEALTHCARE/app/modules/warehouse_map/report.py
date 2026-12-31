from __future__ import annotations

from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

NAVY = "17365D"
BLUE = "2F6B9A"
PALE = "F5F9FC"
ALT = "F7FAFC"
BORDER = "D9E2EC"
TEXT = "243B53"
MUTED = "627D98"
WHITE = "FFFFFF"
SUCCESS = "E4F4EA"
WARNING = "FFF2CC"
ERROR = "FCE8E6"


def _safe(value):
    if value is None:
        return ""
    text = str(value)
    # Excel numeric cells cannot retain more than 15 significant digits.
    # Preserve PostgreSQL BIGINT quantities and identities as exact text.
    if isinstance(value, int) and abs(value) >= 10**15:
        return text
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return value


def _title(ws, title: str, subtitle: str, last_col: int):
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_col)
    c = ws.cell(1, 1, title)
    c.fill = PatternFill("solid", fgColor=NAVY)
    c.font = Font(name="Aptos Display", size=16, bold=True, color=WHITE)
    c.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 30
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=last_col)
    c = ws.cell(2, 1, subtitle)
    c.font = Font(name="Aptos", size=9, color=MUTED)
    c.alignment = Alignment(vertical="center")


def _headers(ws, row: int, headers: list[str]):
    for col, header in enumerate(headers, 1):
        c = ws.cell(row, col, header)
        c.fill = PatternFill("solid", fgColor=BLUE)
        c.font = Font(name="Aptos", size=10, bold=True, color=WHITE)
        c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        c.border = Border(bottom=Side(style="medium", color=BLUE))
    ws.row_dimensions[row].height = 24


def _body_rows(ws, start_row: int, headers: list[str], rows: list[dict]):
    thin = Side(style="thin", color=BORDER)
    for offset, data in enumerate(rows):
        r = start_row + offset
        fill = PatternFill("solid", fgColor=ALT if offset % 2 else WHITE)
        for col, header in enumerate(headers, 1):
            value = _safe(data.get(header))
            c = ws.cell(r, col, value)
            c.fill = fill
            c.font = Font(name="Aptos", size=10, color=TEXT)
            c.border = Border(bottom=thin)
            c.alignment = Alignment(horizontal="right" if "Quantity" in header or "Locations" in header or "Levels" in header else "left", vertical="center", wrap_text=True)
            if isinstance(value, (int, float)):
                c.number_format = '#,##0'
            if header in {"Rack Status", "Location Status"}:
                label = str(value or "")
                if label in {"Free"}:
                    c.fill = PatternFill("solid", fgColor=SUCCESS)
                elif label == "Partially Occupied":
                    c.fill = PatternFill("solid", fgColor=WARNING)
                elif label in {"Fully Occupied", "Occupied"}:
                    c.fill = PatternFill("solid", fgColor=ERROR)
    return start_row + len(rows) - 1


def _widths(ws, widths: list[float]):
    for idx, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(idx)].width = width


def warehouse_location_report_bytes(*, warehouse: str, generated_date: date, summary: dict, rack_rows: list[dict], detail_rows: list[dict]) -> bytes:
    wb = Workbook()
    from SIERRA_HEALTHCARE.app.core.excel import configure_report_calculation
    configure_report_calculation(wb)
    ws = wb.active
    ws.title = "Location Overview"
    _title(ws, "WAREHOUSE LOCATION REPORT", f"Warehouse: {warehouse}   |   Generated: {generated_date.isoformat()}", 6)

    metrics = [
        ("Total Active Locations", summary["total_active_locations"]),
        ("Free Locations", summary["free_locations"]),
        ("Occupied Locations", summary["occupied_locations"]),
        ("Completely Free Rack Groups", summary["free_racks"]),
        ("Partially Occupied Rack Groups", summary["partial_racks"]),
        ("Fully Occupied Rack Groups", summary["full_racks"]),
        ("Total Current Stock Quantity", summary["total_current_qty"]),
    ]
    for idx, (label, value) in enumerate(metrics):
        r = 4 + idx // 3 * 2
        cidx = 1 + (idx % 3) * 2
        ws.cell(r, cidx, label).font = Font(name="Aptos", size=8, bold=True, color=MUTED)
        ws.cell(r + 1, cidx, _safe(value)).font = Font(name="Aptos Display", size=12, bold=True, color=NAVY)
        ws.cell(r + 1, cidx).number_format = '#,##0'

    headers = ["Main Location", "Rack", "Total Active Levels / Locations", "Occupied Locations", "Free Locations", "Rack Status"]
    header_row = 10
    _headers(ws, header_row, headers)
    last_row = _body_rows(ws, header_row + 1, headers, rack_rows)
    ws.freeze_panes = f"A{header_row + 1}"
    if rack_rows:
        ws.auto_filter.ref = f"A{header_row}:F{last_row}"
    _widths(ws, [18, 16, 28, 20, 18, 22])
    ws.sheet_view.showGridLines = False

    detail = wb.create_sheet("Location Stock Details")
    detail_headers = ["Main Location", "Rack", "Level", "Combined Location", "Location Reference", "Location ID", "Location Type",
                      "Location Status", "Item Code", "NUPCO Code", "Item Name", "Batch", "Current Quantity", "MFG", "EXP",
                      "Available Quantity", "Booked Quantity", "Sales On Hold Quantity", "Warehouse Held Quantity",
                      "Direct Allocation Quantity", "Expired Quantity", "Pending Damage", "Samples Set Aside"]
    _title(detail, "LOCATION STOCK DETAILS", f"Physical stock by actual location; classifications may overlap and are not additional stock   |   {warehouse}", len(detail_headers))
    detail_header_row = 4
    _headers(detail, detail_header_row, detail_headers)
    detail_last = _body_rows(detail, detail_header_row + 1, detail_headers, detail_rows)
    detail.freeze_panes = f"A{detail_header_row + 1}"
    if detail_rows:
        detail.auto_filter.ref = f"A{detail_header_row}:{get_column_letter(len(detail_headers))}{detail_last}"
    _widths(detail, [16, 14, 12, 24, 22, 22, 22, 18, 16, 20, 34, 18, 18, 16, 16, 18, 18, 20, 20, 22, 18, 18, 22])
    detail.sheet_view.showGridLines = False
    for row in detail.iter_rows(min_row=detail_header_row + 1, min_col=14, max_col=15):
        for cell in row:
            if hasattr(cell.value, 'year'):
                cell.number_format = 'dd-mm-yyyy'

    out = BytesIO()
    wb.save(out)
    return out.getvalue()
