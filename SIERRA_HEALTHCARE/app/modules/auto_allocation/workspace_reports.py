"""Read-only reports from the authorized, complete allocation snapshot.

Exports never follow the visible browser page and never create reservations.
Confirmed GL rows must come from the actual canonical booking allocations.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import json
import re
import unicodedata
from xml.sax.saxutils import escape

from flask import current_app
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from SIERRA_HEALTHCARE.app.core.timezone import business_today
from . import guarantee_pdf as gl, workspace_rules as rules

TEMPLATE_HEADERS = ('PO Number', 'PO Line', 'Item (Optional)',
                    'Ordered Qty (Optional)', 'Qty to Allocate')
HEADER_FILL = PatternFill('solid', fgColor='24675B')
HEADER_FONT = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
INTEGER = re.compile(r'^-?[0-9]+$')


def template_xlsx() -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = 'Allocation Upload'
    sheet.append(TEMPLATE_HEADERS)
    comments = (
        'Required. Enter the exact existing Sales PO Number. This column is text to preserve leading zeros.',
        'Required. Enter the exact existing PO Line reference. This column is text to preserve leading zeros.',
        'Optional. Leave blank to use the actual item on the PO Line; otherwise enter its Item Code or Item Name.',
        'Optional. Leave blank to use the actual ordered quantity. A supplied value must match the PO Line.',
        'Required. Positive whole units. Repeated PO Lines are combined and checked against current operational remaining quantity.',
    )
    for cell, width, comment in zip(sheet[1], (27, 18, 48, 27, 23), comments):
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical='center', wrap_text=True)
        cell.comment = Comment(comment, 'APEX GEN2')
        sheet.column_dimensions[cell.column_letter].width = width
        sheet.column_dimensions[cell.column_letter].number_format = '@' if cell.column <= 3 else '0'
    sheet.row_dimensions[1].height = 34
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = 'A1:E1'
    validation = DataValidation(type='whole', operator='greaterThan', formula1='0', allow_blank=False)
    validation.errorTitle = 'Positive whole quantity required'
    validation.error = 'Enter the number of units to allocate.'
    validation.showErrorMessage = True
    sheet.add_data_validation(validation)
    validation.add('E2:E1048576')
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def _plain(value):
    if value is None:
        return ''
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return str(value)


def _cell(sheet, value, *, header=False):
    # IDs, references and source text remain text, including formula-like data.
    # Excel cannot represent a 19-digit BIGINT as an exact numeric cell.
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) < 10**15:
        cell = WriteOnlyCell(sheet, value=value)
        cell.number_format = '#,##0'
    elif isinstance(value, (Decimal, float)):
        cell = WriteOnlyCell(sheet, value=float(value))
        cell.number_format = '#,##0.00'
    else:
        text = _plain(value)
        if len(text) > 32767:
            raise gl.GuaranteeLetterError('A report field exceeds the Excel cell limit. Correct the source field before exporting.')
        cell = WriteOnlyCell(sheet, value=text)
        cell.data_type = 's'
        cell.number_format = '@'
    cell.alignment = Alignment(vertical='top', wrap_text=True)
    if header:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    return cell


def _quantity(value):
    text = _plain(value)
    return int(text) if INTEGER.fullmatch(text) else text


def _sheet(book, name, headers, widths):
    sheet = book.create_sheet(name)
    sheet.freeze_panes = 'A2'
    for index, width in enumerate(widths, 1):
        from openpyxl.utils import get_column_letter
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.append([_cell(sheet, value, header=True) for value in headers])
    return sheet


def _append(sheet, values):
    sheet.append([_cell(sheet, value) for value in values])


def export_xlsx(snapshot) -> bytes:
    """Stream every applicable plan row, including confirmed booking history."""
    plan = snapshot['plan']
    rows = snapshot['rows']
    book = Workbook(write_only=True)
    headers = (
        'Allocation Reference', 'Allocation Name', 'Method', 'Plan Line ID', 'PO ID', 'PO Number', 'PO Line',
        'Item ID', 'Item Code', 'Item Name', 'Facility', 'Area', 'Schedule Date', 'Original Open Qty',
        'Current Open Qty', 'Ordered Qty', 'Existing Coverage', 'Requested Qty', 'Allocated Qty',
        'Unfulfilled Qty', 'PO Coverage %', 'Allocation Status', 'Booking ID', 'Booking Reference',
        'Booking Status', 'ASN ID', 'ASN Number', 'ASN Status', 'Delivery Date')
    widths = (24, 30, 20, 20, 18, 25, 16, 18, 22, 52, 34, 22, 18, 19, 19, 18, 19, 19, 19, 19, 18, 22, 18, 25, 22, 18, 25, 18, 18)
    sheet = _sheet(book, 'Allocation Report', headers, widths)
    unallocated = None
    for row in rows:
        if row['state'] == 'REMOVED':
            continue
        asn = row.get('asn') or {}
        destination = sheet
        if row['state'] == 'UNALLOCATED':
            if unallocated is None:unallocated = _sheet(book, 'Unallocated Review History', headers, widths)
            destination = unallocated
        _append(destination, (plan['reference'], plan.get('name'), plan['method'], row['id'], row['po_id'],
            row['po_number'], row['line_number'], row['item_id'], row.get('item_code'), row['item_name'],
            row.get('facility'), row.get('area'), row.get('schedule_date'),
            *(_quantity(row.get(key)) for key in ('original_open_qty', 'open_qty', 'ordered_qty', 'existing_coverage',
                'requested_qty', 'allocated_qty', 'unfulfilled_qty')),
            Decimal(rules.reporting_coverage(row.get('allocated_qty'), row.get('open_qty'))),
            row['state'], row.get('booking_id'), row.get('booking_reference'), row.get('booking_status'),
            asn.get('id'), asn.get('number'), asn.get('status'), row.get('delivery_date')))
    batch_sheet = _sheet(book, 'Batch Details', (
        'Allocation Reference', 'Plan Line ID', 'PO Number', 'PO Line', 'Item ID', 'Item Code', 'Item Name',
        'Allocation Status', 'Booking Reference', 'Plan Batch ID', 'Stock Position ID', 'Inventory Receipt ID',
        'Batch Number', 'Warehouse ID', 'Warehouse', 'Location ID', 'Location', 'MFG', 'EXP', 'Shelf Life %',
        'Allocated Qty', 'ASN Number', 'Delivery Date'),
        (24, 20, 25, 16, 18, 22, 48, 22, 25, 20, 22, 24, 27, 20, 26, 20, 27, 18, 18, 18, 19, 25, 18))
    for row in rows:
        if row['state'] in ('REMOVED', 'UNALLOCATED'):
            continue
        for batch in row.get('batches') or []:
            _append(batch_sheet, (plan['reference'], row['id'], row['po_number'], row['line_number'], row['item_id'],
                row.get('item_code'), row['item_name'], row['state'], row.get('booking_reference'), batch.get('id'),
                batch['allocation_id'], batch['inventory_id'], batch['batch'], batch.get('warehouse_id'),
                batch.get('warehouse'), batch.get('location_id'), batch.get('location'), batch.get('mfg_date'),
                batch.get('exp_date'), _quantity(batch.get('shelf_life')), _quantity(batch['qty']),
                (row.get('asn') or {}).get('number'), row.get('delivery_date')))
    totals = _sheet(book, 'Item Totals', (
        'Item ID', 'Item Code', 'Item Name', 'Plan Eligible Stock', 'Plan Allocation Limit', 'Active Planned Qty',
        'Plan Remaining Stock', 'Plan Remaining Limit', 'Applicable Lines', 'Allocated Lines',
        'Latest Calculated Eligible Stock', 'Current Available Stock'),
        (18, 22, 52, 23, 23, 23, 23, 23, 20, 20, 30, 26))
    for item in snapshot.get('item_totals') or []:
        _append(totals, (item['id'], item.get('code'), item['name'],
            *(_quantity(item.get(key)) for key in ('eligible_stock', 'effective_limit', 'allocated_qty',
                'remaining_stock', 'remaining_limit', 'line_count', 'allocated_line_count')),
            _quantity(item.get('calculated_eligible_stock', item.get('eligible_stock'))),
            _quantity(item.get('current_available'))))
    settings = _sheet(book, 'Allocation Rules', ('Setting', 'Value'), (36, 100))
    for key in ('id', 'reference', 'name', 'version', 'method', 'status', 'saved', 'created_at', 'created_by',
                'pending_count', 'confirmed_count', 'removed_count', 'unallocated_count'):
        _append(settings, (key.replace('_', ' ').title(), plan.get(key)))
    _append(settings, ('Balance basis', 'Plan balances use the saved eligibility snapshot. Current available stock is a separate live value. Removed rows and saved zero-quantity review rows are excluded from active planned totals.'))
    _append(settings, ('PO Coverage % basis', 'Current allocated qty / displayed operational open qty × 100. Pending saved lines use live open qty; confirmed history uses the recorded open qty. Zero open or zero allocation gives 0%. The PO Coverage Target rule is separate.'))
    schedule_filters = plan.get('filters') or {}
    start, end = schedule_filters.get('date_from'), schedule_filters.get('date_to')
    schedule = (start if start == end else f'{start} – {end}') if start and end else (
        f'On or after {start}' if start else f'On or before {end}' if end else 'Any')
    _append(settings, ('Schedule Date', schedule))
    for section in ('rules', 'filters', 'item_limits'):
        value = plan.get(section) or {}
        for key, entry in value.items() if isinstance(value, dict) else []:
            if section == 'filters' and key in ('date_from', 'date_to'):
                continue
            if isinstance(entry, (list, tuple)):
                for index, element in enumerate(entry, 1):
                    _append(settings, (section.replace('_', ' ').title() + ': ' + str(key) + ' / ' + str(index), element))
            else:
                _append(settings, (section.replace('_', ' ').title() + ': ' + str(key), entry))
    for index, area in enumerate(plan.get('area_priority') or [], 1):
        _append(settings, ('Area priority ' + str(index), area))
    for item in plan.get('original_stock_snapshot') or []:
        _append(settings, ('Original saved stock / Item ' + str(item.get('id', '')), item))
    removed = [row for row in rows if row['state'] == 'REMOVED']
    if removed:
        history = _sheet(book, 'Removed Line History', (
            'Plan Line ID', 'PO ID', 'PO Number', 'PO Line', 'Item ID', 'Item Code', 'Item Name',
            'Original Requested Qty', 'Removed Planned Qty', 'Removed At', 'Reason'),
            (20, 18, 25, 16, 18, 22, 52, 25, 25, 28, 65))
        for row in removed:
            _append(history, (row['id'], row['po_id'], row['po_number'], row['line_number'], row['item_id'],
                row.get('item_code'), row['item_name'], _quantity(row.get('requested_qty')),
                _quantity(row.get('removed_qty', row.get('allocated_qty'))), row.get('removed_at'), row.get('removal_reason')))
    if plan.get('excel_rows'):
        original = _sheet(book, 'Original Upload', ('Source Row', 'Retained Upload Evidence'), (18, 120))
        for index, entry in enumerate(plan['excel_rows'], 1):
            evidence = _plain(entry)
            for start in range(0, max(1, len(evidence)), 32000):
                _append(original, (str(index) + (' (continued)' if start else ''), evidence[start:start+32000]))
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def guarantee_letter(snapshot, line_id) -> tuple[bytes, str]:
    """Approved company wording/artwork plus complete, auditable batch details."""
    plan = snapshot['plan']
    matches = [row for row in snapshot['rows'] if str(row['id']) == str(line_id)]
    if len(matches) != 1 or matches[0]['state'] in ('REMOVED', 'UNALLOCATED'):
        raise gl.GuaranteeLetterError('The allocation line is unavailable or removed.')
    row = matches[0]
    confirmed = row['state'] == 'CONFIRMED'
    if confirmed and (not row.get('booking_id') or not row.get('booking_reference') or
            row.get('booking_status') not in ('AWAITING_DELIVERY', 'DELIVERED')):
        raise gl.GuaranteeLetterError('The canonical booking is no longer eligible for a finalized Guarantee Letter.')
    quantity = gl.positive_integer(row.get('allocated_qty'), 'Allocated quantity')
    batches = row.get('batches') or []
    if not batches or sum(gl.positive_integer(batch['qty'], 'Batch quantity') for batch in batches) != quantity:
        raise gl.GuaranteeLetterError('The allocated batch quantities do not match this PO Line.')
    for batch in batches:
        for key in ('allocation_id', 'inventory_id', 'item_id', 'warehouse_id', 'location_id'):
            gl.positive_integer(batch.get(key), key.replace('_', ' ').title())
        if str(row['item_id']) not in batch.get('eligible_item_ids', (str(batch['item_id']),)):
            raise gl.GuaranteeLetterError('An allocated batch does not match the canonical PO Line item.')
        gl.as_date(batch['mfg_date']); gl.as_date(batch['exp_date'])
    config = current_app.config
    company = gl.text(config.get('GUARANTEE_COMPANY_NAME', gl.REFERENCE_COMPANY), 'Issuing company')
    wording = gl.text(config.get('GUARANTEE_WORDING', gl.REFERENCE_WORDING), 'Approved guarantee wording').replace('{company_name}', company)
    pdf = _render_letter(plan, row, batches, quantity, company, wording, config, confirmed)
    safe = lambda value: re.sub(r'[^A-Za-z0-9_.-]+', '_', str(value)).strip('._')[:70] or 'Allocation'
    filename = f"{'Guarantee' if confirmed else 'Draft_GL'}_{safe(plan['reference'])}_{safe(row['po_number'])}_{safe(row['line_number'])}.pdf"
    return pdf, filename


def _render_letter(plan, row, batches, quantity, company, wording, config, confirmed):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, LongTable, TableStyle

    fonts = Path(__file__).resolve().parents[2] / 'resources/invoice/fonts'
    normal = gl._font({**config, 'GUARANTEE_FONT_PATH': config.get('GUARANTEE_FONT_PATH') or str(fonts/'NotoSans-Regular.ttf')}, 'GUARANTEE_FONT_PATH', 'Helvetica')
    bold = gl._font({**config, 'GUARANTEE_BOLD_FONT_PATH': config.get('GUARANTEE_BOLD_FONT_PATH') or str(fonts/'NotoSans-Bold.ttf')}, 'GUARANTEE_BOLD_FONT_PATH', 'Helvetica-Bold')
    ink, muted, border = colors.HexColor('#243F38'), colors.HexColor('#59685F'), colors.HexColor('#CBD4CE')
    styles = {key: ParagraphStyle('AA0298'+key, fontName=bold if key in ('title','label','head') else normal,
        fontSize=size, leading=leading, textColor=ink, alignment=TA_RIGHT if key=='qty' else 0,
        splitLongWords=True) for key,size,leading in
        [('title',15,20),('label',8,10.5),('head',8,10.5),('body',9,12),('cell',7.6,10),('qty',7.6,10),('small',7.5,10)]}
    def p(value, style='body'):
        value = _plain(value)
        selected = styles[style]
        if any(unicodedata.bidirectional(char) in ('R', 'AL') for char in value):
            # Reuse the existing embedded-font renderer. It wraps logical text
            # before shaping, so long actual Arabic item/facility names retain
            # their line order and mixed English references remain readable.
            from SIERRA_HEALTHCARE.app.modules.invoices.invoice_pdf_render import Text
            return Text(value, size=selected.fontSize, leading=selected.leading,
                bold=style in ('title', 'label', 'head'), color=ink,
                align='right' if style == 'qty' else 'left')
        from reportlab.pdfbase import pdfmetrics
        face = pdfmetrics.getFont(selected.fontName).face
        if hasattr(face, 'charToGlyph') and any(ord(char) not in face.charToGlyph
                for char in value if not unicodedata.category(char).startswith('C')):
            raise gl.GuaranteeLetterError('A saved character is unsupported by the approved Guarantee Letter font. Correct the source text or font configuration.')
        return Paragraph(escape(value).replace('\n','<br/>'),selected)
    margin = 16*mm
    output = BytesIO()
    document = BaseDocTemplate(output,pagesize=A4,leftMargin=margin,rightMargin=margin,
        topMargin=37.5*mm,bottomMargin=110*mm,title='Guarantee Letter - '+str(plan['reference']),author=company)
    width = document.width
    state = 'GUARANTEE LETTER' if confirmed else 'DRAFT GUARANTEE LETTER'
    story = [p(state,'title'),Spacer(1,2*mm)]
    if not confirmed:
        story += [p('Planned allocation only. This draft is not an issued guarantee or a confirmed booking.','small'),Spacer(1,2*mm)]
    details = [('Allocation',str(plan['reference'])+(' · '+str(plan['name']) if plan.get('name') else '')),
        ('Date',business_today().strftime('%d-%m-%Y')),('PO / Line',str(row['po_number'])+' / '+str(row['line_number'])),
        ('Item',str(row.get('item_code') or '')+' · '+str(row['item_name']))]
    if row.get('facility') or row.get('area'):
        details.append(('Facility / Area',' / '.join(str(row[key]) for key in ('facility','area') if row.get(key))))
    if row.get('schedule_date'):
        details.append(('Schedule',row['schedule_date']))
    if confirmed:
        details.append(('Booking',row['booking_reference']))
    asn = row.get('asn') or {}
    if asn.get('number'):
        details.append(('ASN',str(asn['number'])+(' · '+str(asn['status']) if asn.get('status') else '')))
    if row.get('delivery_date'):
        details.append(('Delivery Date',row['delivery_date']))
    metadata = Table([[p(label+':','label'),p(value,'body')] for label,value in details],colWidths=[29*mm,width-29*mm])
    metadata.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),0),
        ('RIGHTPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),1),('BOTTOMPADDING',(0,0),(-1,-1),2)]))
    story += [metadata,Spacer(1,3*mm),p(wording),Spacer(1,3*mm)]
    table_rows = [[p(value,'head') for value in ('Batch Number','Qty','MFG','EXP','Warehouse / Location','Shelf Life')]]
    for batch in batches:
        table_rows.append([p(batch['batch'],'cell'),p(f"{int(batch['qty']):,}",'qty'),
            p(gl.as_date(batch['mfg_date']).strftime('%d-%m-%Y'),'cell'),p(gl.as_date(batch['exp_date']).strftime('%d-%m-%Y'),'cell'),
            p(' / '.join(str(batch[key]) for key in ('warehouse','location') if batch.get(key)),'cell'),
            p(str(batch.get('shelf_life',''))+('%' if batch.get('shelf_life') is not None else ''),'qty')])
    table = LongTable(table_rows,colWidths=[31*mm,14*mm,22*mm,22*mm,width-108*mm,19*mm],repeatRows=1,splitByRow=1,splitInRow=1)
    table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#EAF0EB')),('GRID',(0,0),(-1,-1),.35,border),
        ('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),4),('RIGHTPADDING',(0,0),(-1,-1),4),
        ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
    story += [table,Spacer(1,3*mm),p(f'Total Allocated Qty: {quantity:,}','label'),Spacer(1,2*mm),p(company,'body')]
    def marks(canvas, doc):
        canvas.saveState();canvas.setFillColor(muted);canvas.setFont(normal,7)
        canvas.drawString(margin,105*mm,('Confirmed booking' if confirmed else 'DRAFT · Planned allocation')+' · '+str(plan['reference']))
        canvas.drawRightString(A4[0]-margin,105*mm,'Page '+str(doc.page));canvas.restoreState()
    frame=Frame(document.leftMargin,document.bottomMargin,document.width,document.height,leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)
    document.addPageTemplates(PageTemplate(id='AllocationGuarantee0298',frames=[frame],onPage=marks))
    try:
        document.build(story)
    except Exception as error:
        raise gl.GuaranteeLetterError('The Guarantee Letter could not be formatted. Check the source text and approved font configuration.') from error
    return gl._official_background(output.getvalue())
