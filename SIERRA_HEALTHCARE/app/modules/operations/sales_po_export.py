"""The Sales PO workbook with separate operational and financial balances.

This report reads the same quantities used by Sales/Booking/Delivery Requests.
It deliberately does not reuse the generic decorated report envelope: the
customer's data contract starts with the actual headers in row 1, data in row 2.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from itertools import islice
from tempfile import SpooledTemporaryFile

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import func, select, union_all

from SIERRA_HEALTHCARE.app.core.excel import (
    ExcelExportError, EXPORT_SPOOL_MEMORY_BYTES, XLSX_MAX_ROWS,
    configure_report_calculation, _cleanup_write_only_workbook,
)
from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.columns import line_value
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids


from SIERRA_HEALTHCARE.app.modules.operations.sales_po_template_contract import HEADERS as UPLOAD_HEADERS

# Export-only headings: upload and partial-update contracts remain unchanged.
_REMAINING_COLUMN = UPLOAD_HEADERS.index('REMAINING QTY')
HEADERS = (*UPLOAD_HEADERS[:_REMAINING_COLUMN], 'Operational Remaining Qty',
    'Actual Remaining Qty', *UPLOAD_HEADERS[_REMAINING_COLUMN + 1:])

def _cols(*headings):
    return frozenset(HEADERS.index(name) + 1 for name in headings)

MONEY_COLUMNS = _cols("Price", "Price With VAT", "DOE Unit Price Difference", "DOE Value",
    "Total PO Price", "Total Delivered Price", "Total Remaining Price")
QUANTITY_COLUMNS = _cols("QTY", "Operational Remaining Qty", "Actual Remaining Qty", "ON HOLD QTY", "BOOKED QTY",
    "INVOICED QTY", "DOE Quantity")
DATE_COLUMNS = _cols("Schedule Date", "Update Date")
VAT_COLUMN = HEADERS.index("VAT %") + 1
UPDATE_DATE_COLUMN = HEADERS.index("Update Date") + 1
FINANCIAL_COLUMNS = MONEY_COLUMNS | {VAT_COLUMN}
TEXT_COLUMNS = frozenset(set(range(1, len(HEADERS) + 1)) - MONEY_COLUMNS - QUANTITY_COLUMNS - DATE_COLUMNS - {VAT_COLUMN})
WIDTHS = (20, 14, 20, 23, 17, 23, 18, 44, 20, 20, 18, 28, 22, 17, 16, 12, 18, 16,
          23, 21, 18, 18, 19, 18, 25, 19, 32, 21, 23, 23, 18, 18, 23, 48, 24, 24, 54, 18, 15)
assert len(WIDTHS) == len(HEADERS) == 39


def business_update_timestamps(line_ids):
    """One bounded grouped query for actual related business updates.

    Cancelled invoices and superseded offers remain relevant changes. These are
    timestamps of persisted business records, never the time of this download.
    No receipt/stock-refresh timestamp is substituted for a Sales PO update.
    """
    from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutReturn
    from SIERRA_HEALTHCARE.app.modules.historical_openings.models import HistoricalOpening

    ids = tuple(sorted({int(value) for value in line_ids}))
    if not ids:
        return {}
    q_invoice = select(
        InvoiceLine.operations_order_line_id.label("line_id"),
        func.greatest(InvoiceLine.updated_at, Invoice.updated_at).label("changed_at"),
    ).join(Invoice, Invoice.id == InvoiceLine.invoice_id).where(InvoiceLine.operations_order_line_id.in_(ids))
    q_booking = select(
        OperationsBooking.operations_entry_id.label("line_id"),
        func.greatest(OperationsBooking.updated_at, TransferOut.updated_at, TransferOutReturn.created_at).label("changed_at"),
    ).outerjoin(TransferOut, TransferOut.id == OperationsBooking.transfer_out_id).outerjoin(
        TransferOutReturn, TransferOutReturn.transfer_out_id == TransferOut.id,
    ).where(OperationsBooking.operations_entry_id.in_(ids))
    q_request = select(
        DeliveryRequestLine.operations_entry_id.label("line_id"),
        func.greatest(DeliveryRequestLine.updated_at, DeliveryRequest.updated_at, DeliveryRequestOffer.updated_at).label("changed_at"),
    ).join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestLine.delivery_request_id).outerjoin(
        DeliveryRequestOffer, DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id,
    ).where(DeliveryRequestLine.operations_entry_id.in_(ids))
    q_opening = select(
        HistoricalOpening.operations_line_id.label("line_id"),
        func.coalesce(HistoricalOpening.updated_at, HistoricalOpening.created_at).label("changed_at"),
    ).where(HistoricalOpening.operations_line_id.in_(ids))
    changes = union_all(q_invoice, q_booking, q_request, q_opening).subquery("sales_po_export_updates")
    return {int(row.line_id): row.updated_at for row in db.session.execute(
        select(changes.c.line_id, func.max(changes.c.changed_at).label("updated_at")).group_by(changes.c.line_id)
    )}


def latest_business_update(line, *, related_at=None, fulfillment_at=None):
    values = [line.updated_at, getattr(line.order, "updated_at", None), related_at, fulfillment_at]
    timestamps = [value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
                  for value in values if isinstance(value, datetime)]
    if timestamps:
        return to_business_tz(max(timestamps)).replace(tzinfo=None)
    # A genuinely missing historical timestamp remains its saved legacy date.
    return getattr(line, "update_date", None)


def sales_po_row(line, snapshot, fulfillment, *, related_at=None, financial_visible=True):
    """Exactly one row for one canonical line; related entries are pre-aggregated."""
    value = lambda key: line_value(line, key, quantity_snapshot=snapshot)
    facility = getattr(line, "facility_type", None)
    vat = getattr(line, "vat_rate", None)
    penalties = fulfillment.penalty_descriptions or ""
    if line.line_type == "PENALTY" and line.adjustment_description:
        penalties = "\n".join(part for part in (line.adjustment_description, penalties) if part)
    row = [
        value("po_number"), line.line_number, line.tender, line.hospital_internal_po,
        value("item_type"), value("nupco_code"), value("item_code"), value("product_description"),
        line.area, value("po_type"), getattr(line, "delivery_mode", None), line.facility_name, facility.name if facility else None,
        line.schedule_date, line.price_wo_vat, Decimal(vat) / Decimal(100) if vat is not None else None,
        line.price_w_vat, snapshot.quantity, snapshot.remaining_qty,
        int(snapshot.quantity) - int(snapshot.invoiced_qty),
        snapshot.on_hold_qty, snapshot.booked_qty, snapshot.invoiced_qty, fulfillment.doe_qty,
        fulfillment.doe_unit_price_difference, fulfillment.doe_value, value("stock_availability_qty"),
        value("total_price"), value("total_price_delivered"), value("total_price_remaining"),
        line.moh_code, line.hospital_code,
        latest_business_update(line, related_at=related_at, fulfillment_at=fulfillment.updated_at),
        line.remarks, line.supervisor, line.med_rep, penalties or None,
        'Cancelled' if line.is_cancelled else 'Active',
        getattr(line.order, 'po_status', 'Active'),
    ]
    if not financial_visible:
        for column in FINANCIAL_COLUMNS:
            row[column - 1] = None
    return row


def iter_sales_po_rows(lines, *, financial_visible=True, chunk_size=250):
    """Bounded batches preserve all authorized filtered rows beyond pagination."""
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import attach_stock_availability
    from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_services import fulfillment_summaries_by_line_ids

    iterator = iter(lines)
    while chunk := list(islice(iterator, chunk_size)):
        ids = [int(line.id) for line in chunk]
        from .register_queries import prepare_display_quantities
        quantities = prepare_display_quantities(chunk)
        attach_stock_availability(chunk)
        fulfillment = fulfillment_summaries_by_line_ids(ids)
        changed = business_update_timestamps(ids)
        for line in chunk:
            yield sales_po_row(line, quantities[int(line.id)], fulfillment[int(line.id)],
                               related_at=changed.get(int(line.id)), financial_visible=financial_visible)


def sales_po_workbook(rows):
    """Stream typed values to one PO sheet without instruction rows or footers."""
    wb = Workbook(write_only=True)
    configure_report_calculation(wb)
    ws = wb.create_sheet("PO")
    ws.freeze_panes = "A2"
    ws.sheet_view.showGridLines = False
    ws.print_title_rows = "1:1"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = Worksheet.PAPERSIZE_A3
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.row_dimensions[1].height = 32
    for index, width in enumerate(WIDTHS, 1):
        ws.column_dimensions[get_column_letter(index)].width = width
    border = Border(left=Side(style="thin", color="D9E2EC"), right=Side(style="thin", color="D9E2EC"),
                    top=Side(style="thin", color="D9E2EC"), bottom=Side(style="thin", color="D9E2EC"))
    body_font = Font(name="Aptos", size=10, color="243B53")
    header_font = Font(name="Aptos", size=10, bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="17365D")
    fills = (PatternFill("solid", fgColor="FFFFFF"), PatternFill("solid", fgColor="F7FAFC"))
    left = Alignment(horizontal="left", vertical="top", wrap_text=True)
    right = Alignment(horizontal="right", vertical="top")
    header_alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    header = []
    for title in HEADERS:
        cell = WriteOnlyCell(ws, title)
        cell.font, cell.fill, cell.border, cell.alignment = header_font, header_fill, border, header_alignment
        header.append(cell)
    ws.append(header)
    count = 0
    output = None
    try:
        for count, values in enumerate(rows, 1):
            if count >= XLSX_MAX_ROWS:
                raise ExcelExportError("This export exceeds Excel's row limit. Narrow the Sales PO filters and export again.")
            if len(values) != len(HEADERS):
                raise ExcelExportError("The Sales PO export row does not match its column headings.")
            cells = []
            for column, raw in enumerate(values, 1):
                cell = WriteOnlyCell(ws)
                cell.font, cell.border, cell.fill = body_font, border, fills[count % 2]
                cell.alignment = right if column in MONEY_COLUMNS | QUANTITY_COLUMNS | {VAT_COLUMN} else left
                if raw is not None and column in TEXT_COLUMNS:
                    raw = ILLEGAL_CHARACTERS_RE.sub("", str(raw))
                    if len(raw) > 32767:
                        raise ExcelExportError(f"PO export row {count + 1}: {HEADERS[column - 1]} exceeds Excel's cell text limit.")
                    cell.value, cell.data_type, cell.number_format = raw, "s", "@"
                else:
                    cell.value = raw
                    if column in MONEY_COLUMNS:
                        cell.number_format = '#,##0.000;[Red](#,##0.000);0.000'
                    elif column in QUANTITY_COLUMNS:
                        cell.number_format = '#,##0;[Red](#,##0);0'
                    elif column == VAT_COLUMN:
                        cell.number_format = '0%'
                    elif column == UPDATE_DATE_COLUMN and isinstance(raw, datetime):
                        cell.number_format = 'dd-mm-yyyy hh:mm'
                    elif column in DATE_COLUMNS:
                        cell.number_format = 'dd-mm-yyyy'
                cells.append(cell)
            ws.append(cells)
        ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{count + 1}"
        output = SpooledTemporaryFile(max_size=EXPORT_SPOOL_MEMORY_BYTES, mode="w+b")
        wb.save(output)
        output.seek(0)
        return output
    except Exception:
        if output is not None:
            output.close()
        _cleanup_write_only_workbook(wb)
        raise
