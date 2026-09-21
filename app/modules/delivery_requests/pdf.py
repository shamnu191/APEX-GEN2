from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from app.core.timezone import format_business_date

PAGE_W, PAGE_H = A4
GREEN = colors.HexColor('#0B3D35')
ORANGE = colors.HexColor('#F4A340')
TEXT = colors.HexColor('#172033')
MUTED = colors.HexColor('#66758C')
LINE = colors.HexColor('#D7E0E3')
PANEL = colors.HexColor('#F4F7F8')
LOGO_PATH = Path(__file__).resolve().parents[2] / 'static' / 'img' / 'sierra_healthcare_po_logo.png'


def _clean(value, fallback='-') -> str:
    text = str(value or '').strip() or fallback
    return text.replace('\u2014','-').replace('\u2013','-').replace('\u00a0',' ')


def delivery_request_summary_filename(request_ref: str, po_reference: str) -> str:
    raw = f'{_clean(request_ref, "DRQ")}_{_clean(po_reference, "PO")}_Summary'
    safe = re.sub(r'[^A-Za-z0-9_.-]+', '_', raw).strip('._') or 'Delivery_Request_Summary'
    return f'{safe}.pdf'


def _fit(c: canvas.Canvas, text: str, font: str, size: float, width: float) -> str:
    value = _clean(text)
    if stringWidth(value, font, size) <= width:
        return value
    ell = '...'
    while value and stringWidth(value + ell, font, size) > width:
        value = value[:-1]
    return (value + ell) if value else ell


def _header(c: canvas.Canvas, *, title: str, request_ref: str, po_ref: str, page_no: int, total_pages: int, meta: list[tuple[str,str]]) -> float:
    left = 38
    top = PAGE_H - 34
    if LOGO_PATH.is_file():
        try:
            c.drawImage(ImageReader(str(LOGO_PATH)), left, top - 48, width=100, height=58, preserveAspectRatio=True, mask='auto', anchor='sw')
        except Exception:
            pass
    c.setFillColor(GREEN)
    c.roundRect(PAGE_W - 238, top - 40, 200, 42, 8, fill=1, stroke=0)
    c.setFillColor(colors.white); c.setFont('Helvetica-Bold', 14)
    c.drawCentredString(PAGE_W - 138, top - 16, title)
    c.setFillColor(MUTED); c.setFont('Helvetica', 7)
    c.drawRightString(PAGE_W - 38, top - 55, f'Page {page_no} of {total_pages}')

    y = top - 82
    c.setStrokeColor(LINE); c.setFillColor(PANEL)
    c.roundRect(left, y - 50, PAGE_W - 76, 50, 7, fill=1, stroke=1)
    x = left + 12
    col_w = (PAGE_W - 100) / max(1, len(meta))
    for label, value in meta:
        c.setFillColor(MUTED); c.setFont('Helvetica-Bold', 6.6); c.drawString(x, y - 14, _clean(label).upper())
        c.setFillColor(TEXT); c.setFont('Helvetica-Bold', 8.2); c.drawString(x, y - 29, _fit(c, value, 'Helvetica-Bold', 8.2, col_w - 12))
        x += col_w
    return y - 72


def _table(c: canvas.Canvas, *, y_top: float, headers: list[str], rows: list[list[str]], widths: list[float], page_bottom: float=72):
    left = 38
    total_w = sum(widths)
    available_h = y_top - page_bottom
    count = max(1, len(rows))
    row_h = min(28, max(11, (available_h - 30) / count))
    head_h = 28
    font_size = 8 if row_h >= 20 else (7 if row_h >= 15 else 5.7)
    c.setFillColor(GREEN); c.roundRect(left, y_top - head_h, total_w, head_h, 4, fill=1, stroke=0)
    x = left
    c.setFillColor(colors.white); c.setFont('Helvetica-Bold', 7.2)
    for h,w in zip(headers,widths):
        c.drawString(x+6, y_top-18, _fit(c,h,'Helvetica-Bold',7.2,w-12)); x += w
    y = y_top - head_h
    body_rows = rows or [['-' for _ in headers]]
    for idx,row in enumerate(body_rows):
        y -= row_h
        c.setFillColor(colors.white if idx % 2 == 0 else PANEL); c.rect(left,y,total_w,row_h,fill=1,stroke=0)
        x = left
        for cell,w in zip(row,widths):
            c.setStrokeColor(LINE); c.line(x,y,x,y+row_h)
            c.setFillColor(TEXT); c.setFont('Helvetica',font_size)
            c.drawString(x+6,y+max(3,(row_h-font_size)/2),_fit(c,cell,'Helvetica',font_size,w-12)); x += w
        c.line(left+total_w,y,left+total_w,y+row_h)
        c.setStrokeColor(LINE); c.line(left,y,left+total_w,y)
    return y


def build_delivery_request_summary_pdf(view) -> bytes:
    """Build the authorized Warehouse-response summary.

    Page count is determined only by replacement existence:
      * no replacement -> one-page CUSTOMER PO SUMMARY
      * any replacement -> two pages (REPLACEMENT SUMMARY + CUSTOMER PO SUMMARY)
    Exact-match / requester-approval status does not affect PDF page count.
    """
    request_row = view.request
    offer = request_row.offer
    if offer is None:
        raise ValueError('Warehouse response is required before generating the PO Summary PDF.')
    if not offer.has_stock_proposal:
        raise ValueError('PO Summary PDF is unavailable because Warehouse did not propose any stock.')

    offer_by_line = {int(row.delivery_request_line_id): row for row in offer.lines}
    lines = list(view.lines)
    po_refs = []
    areas = []
    hospitals = []
    for line in lines:
        op = line.operations_entry
        po = str(op.order.external_po_number if op and op.order else '').strip()
        if po and po not in po_refs:
            po_refs.append(po)
        area = str(getattr(op, 'area', '') or '').strip()
        if area and area not in areas:
            areas.append(area)
        hosp = str(getattr(op, 'hospital', '') or '').strip()
        if hosp and hosp not in hospitals:
            hospitals.append(hosp)
    po_ref = po_refs[0] if len(po_refs) == 1 else (f'{len(po_refs)} POs' if po_refs else '-')
    area = areas[0] if len(areas) == 1 else (f'{len(areas)} Areas' if areas else '-')
    hospital = hospitals[0] if len(hospitals) == 1 else (f'{len(hospitals)} Hospitals' if hospitals else '-')
    response_date = format_business_date(offer.created_at) if offer.created_at else '-'
    request_date = format_business_date(request_row.created_at) if request_row.created_at else '-'

    has_replacement = False
    page1_rows: list[list[str]] = []
    page2_rows: list[list[str]] = []
    for line in lines:
        off = offer_by_line.get(int(line.id))
        if off is None or getattr(off, 'is_unable_to_supply', False):
            continue
        original_name = line.item.item_name if line.item else '-'
        business_qty = int(off.original_qty_consumed or off.proposed_qty or 0)
        groups = list(off.fulfillment_groups)
        replacement_groups = [group for group in groups if int(group["item_id"]) != int(line.item_id)]
        if replacement_groups:
            has_replacement = True
            for group in replacement_groups:
                actual_item = group.get("item")
                actual_name = actual_item.item_name if actual_item is not None else f'Item #{int(group["item_id"])}'
                page1_rows.append([original_name, f'{business_qty:,}', actual_name, f'{int(group["quantity"]):,}'])
        if business_qty > 0:
            page2_rows.append([original_name, f'{business_qty:,}'])

    if not page2_rows:
        raise ValueError('PO Summary PDF is unavailable because Warehouse did not propose any positive stock quantity.')

    total_pages = 2 if has_replacement else 1
    out = BytesIO()
    c = canvas.Canvas(out, pagesize=A4, pageCompression=1)

    if has_replacement:
        meta = [
            ('PO Number', po_ref), ('Request Ref', request_row.request_ref), ('Hospital', hospital),
            ('Area', area), ('Request Date', request_date), ('Warehouse Response', response_date),
        ]
        y = _header(
            c, title='REPLACEMENT SUMMARY', request_ref=request_row.request_ref, po_ref=po_ref,
            page_no=1, total_pages=total_pages, meta=meta,
        )
        c.setFillColor(TEXT); c.setFont('Helvetica-Bold', 10); c.drawString(38, y, 'Original PO vs Actual Fulfillment')
        c.setFillColor(MUTED); c.setFont('Helvetica', 7); c.drawString(38, y-13, 'PO Qty is the original business quantity covered. Replacement Qty is the physical quantity proposed.')
        _table(
            c, y_top=y-28,
            headers=['ACTUAL PO ITEM', 'PO QTY', 'REPLACEMENT ITEM', 'REPLACEMENT QTY'],
            rows=page1_rows, widths=[170, 75, 189, 110],
        )
        c.setFillColor(MUTED); c.setFont('Helvetica', 6.5); c.drawString(38, 34, 'Internal replacement summary generated from the exact Warehouse response stored in the ERP.')
        c.showPage()

    customer_page_no = 2 if has_replacement else 1
    meta2 = [('PO Number', po_ref), ('Request Ref', request_row.request_ref), ('Hospital', hospital), ('Document Date', response_date)]
    y = _header(
        c, title='CUSTOMER PO SUMMARY', request_ref=request_row.request_ref, po_ref=po_ref,
        page_no=customer_page_no, total_pages=total_pages, meta=meta2,
    )
    c.setFillColor(TEXT); c.setFont('Helvetica-Bold', 10); c.drawString(38, y, 'Delivery Item Summary')
    c.setFillColor(MUTED); c.setFont('Helvetica', 7); c.drawString(38, y-13, 'Customer-facing PO item quantities only.')
    _table(c, y_top=y-28, headers=['ACTUAL PO ITEM', 'QTY'], rows=page2_rows, widths=[420, 124])
    c.setFillColor(MUTED); c.setFont('Helvetica', 6.5); c.drawString(38, 34, 'Generated from the ERP Warehouse response. No prices, VAT, replacement details or warehouse locations are shown on this page.')
    c.save()
    return out.getvalue()

