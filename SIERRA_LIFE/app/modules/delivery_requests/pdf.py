"""One batch-aware renderer for persisted requester and unsent Warehouse PDFs.

The caller supplies permission-scoped canonical proposal rows. All physical
batch details are read from selected InventoryReceipt/Location relationships;
this renderer neither queries the database nor changes business state.
"""
from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from SIERRA_LIFE.app.core.timezone import format_business_date
from SIERRA_LIFE.app.core.delivery_workspace import WORKSPACE_LABEL

GREEN = colors.HexColor('#0B3D35')
TEXT = colors.HexColor('#172033')
MUTED = colors.HexColor('#66758C')
LINE = colors.HexColor('#D7E0E3')
PANEL = colors.HexColor('#F4F7F8')
LOGO_PATH = Path(__file__).resolve().parents[2] / 'static' / 'img' / 'sierra_healthcare_po_logo.png'


def _clean(value, fallback='—'):
    return str(value if value is not None else '').strip() or fallback


def _html(value):
    return escape(_clean(value)).replace('\n', '<br/>')


def _date(value):
    if value is None:
        return '—'
    return format_business_date(value)


def _qty(value):
    return f'{int(value or 0):,}'


def delivery_request_summary_filename(request_ref, po_reference, revision=None):
    version_suffix = f"_Revision_{int(revision)}" if revision is not None else ""
    raw = f'{_clean(request_ref, "DRQ")}_{_clean(po_reference, "PO")}_Summary{version_suffix}'
    safe = re.sub(r'[^A-Za-z0-9_.-]+', '_', raw).strip('._') or 'Delivery_Request_Summary'
    return f'{safe}.pdf'


def _styles():
    normal = getSampleStyleSheet()
    return {
        'title': ParagraphStyle('DRQTitle', parent=normal['Heading1'], fontName='Helvetica-Bold', fontSize=15, leading=19, textColor=GREEN, spaceAfter=6),
        'section': ParagraphStyle('DRQSection', parent=normal['Heading2'], fontName='Helvetica-Bold', fontSize=10, leading=13, textColor=GREEN, spaceBefore=10, spaceAfter=5, keepWithNext=True),
        'head': ParagraphStyle('DRQHead', parent=normal['Normal'], fontName='Helvetica-Bold', fontSize=7.2, leading=9, textColor=colors.white),
        'body': ParagraphStyle('DRQBody', parent=normal['Normal'], fontSize=7.7, leading=10, textColor=TEXT),
        'small': ParagraphStyle('DRQSmall', parent=normal['Normal'], fontSize=7, leading=9, textColor=MUTED),
        'num': ParagraphStyle('DRQNum', parent=normal['Normal'], fontSize=7.7, leading=10, alignment=TA_RIGHT, textColor=TEXT),
    }


def _table(headers, rows, widths, styles, *, num_cols=()):
    cell = lambda value, col, heading=False: Paragraph(_html(value), styles['head' if heading else ('num' if col in num_cols else 'body')])
    data = [[cell(value, col, True) for col, value in enumerate(headers)]]
    data.extend([[cell(value, col) for col, value in enumerate(row)] for row in rows])
    if len(data) == 1:
        data.append([cell('—' if idx == 0 else '', idx) for idx in range(len(headers))])
    table = LongTable(data, colWidths=widths, repeatRows=1, hAlign='LEFT')
    table.setStyle(TableStyle([
        ('BACKGROUND',(0,0),(-1,0),GREEN),
        ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,PANEL]),
        ('BOX',(0,0),(-1,-1),0.5,LINE),('INNERGRID',(0,0),(-1,-1),0.35,LINE),
        ('VALIGN',(0,0),(-1,-1),'TOP'),
        ('LEFTPADDING',(0,0),(-1,-1),5),('RIGHTPADDING',(0,0),(-1,-1),5),
        ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5),
    ]))
    return table


def _footer(c, doc):
    c.saveState()
    c.setStrokeColor(LINE)
    c.line(38, 38, A4[0] - 38, 38)
    c.setFillColor(MUTED)
    c.setFont('Helvetica', 7)
    c.drawString(38, 28, f'APEX GEN2 · {WORKSPACE_LABEL} · Warehouse Stock Response')
    c.drawRightString(A4[0] - 38, 28, f'Page {doc.page}')
    c.restoreState()


def render_delivery_response_pdf(*, request_ref, po_ref, requester, request_date,
                                  request_type, status, response_ref, response_date,
                                  remarks, comparisons, draft=False, revision=None, requester_remarks=None, hospital=None, include_internal_details=False,
                                  celiac_area=None, number_of_meals=None, replacement_allowed=None, delivery_location=None,
                                  request_type_code=None, po_context_rows=None):
    """Render group-aware original requirements and exact selected batches.

    Every physical item is listed once, and its selected batch quantities must
    reconcile with its physical quantity. Original Quantity-to-Satisfy never implies
    one-to-one equivalence between unlike products.
    """
    if any(group.get('partial_scope') for group in comparisons):
        raise ValueError('A collective proposal is outside the authorized request scope.')
    # Real callers pass the canonical type. Area text is optional metadata, not
    # a classifier for Sales PO, Celiac, or Private requests. The fallback keeps
    # older direct Celiac render calls compatible without relabeling other types.
    is_celiac = request_type_code == 'CELIAC' or (request_type_code is None and celiac_area is not None)
    is_sales_po = request_type_code == 'PO_DELIVERY'
    styles = _styles()
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=38, rightMargin=38,
        topMargin=38, bottomMargin=48, title=f'{WORKSPACE_LABEL} · {request_ref} Warehouse Response Summary', author='APEX GEN2')
    story = []
    if LOGO_PATH.is_file():
        try:
            story.append(Image(str(LOGO_PATH), width=99, height=43, kind='proportional'))
            story.append(Spacer(1, 6))
        except Exception:
            pass
    story.append(Paragraph('DRAFT — NOT SUBMITTED' if draft else 'DELIVERY REQUEST · WAREHOUSE RESPONSE', styles['title']))
    meta_rows = [
        ['Originating Workspace', WORKSPACE_LABEL, 'Application', 'APEX GEN2'],
        ['Delivery Request', request_ref, 'Request Type', request_type],
        ['Requester', requester, 'Request Date', _date(request_date)],
        ['Status', 'DRAFT — NOT SUBMITTED' if draft else status, 'Response Ref', response_ref or '—'],
        ['Response Revision', str(revision) if revision is not None else '—', 'Response Date', _date(response_date)],
    ]
    if po_context_rows:
        # Group related PO fields in the same compact header. Keep every distinct
        # canonical context, rather than merging an area with another PO's dates.
        for context in po_context_rows:
            meta_rows.append(['PO / Type', ' · '.join(str(v) for v in (context.get('po_number'), context.get('po_type')) if v) or '—',
                              'Area', context.get('area') or '—'])
            meta_rows.append(['Delivery Type', context.get('delivery_type') or '—',
                              'Schedule Date', _date(context.get('schedule_date'))])
            meta_rows.append(['Delivery Location', context.get('delivery_location') or '—',
                              'Destination / Hospital', context.get('destination') or (hospital if is_celiac else '—')])
    else:
        if po_ref:
            meta_rows.append(['Related PO', po_ref, '', ''])
        if hospital:
            meta_rows.append(['Hospital Name' if is_celiac else 'Delivery Type' if is_sales_po else 'Hospital / NUPCO Store', hospital, '', ''])
        if delivery_location and is_sales_po:
            meta_rows.append(['Delivery Location', delivery_location, '', ''])
        if is_celiac:
            meta_rows.append(['Celiac Area', celiac_area or '—', '', ''])
    if is_celiac:
        meta_rows.append(['Number of Meals', _qty(number_of_meals), '', ''])
    if replacement_allowed is not None:
        meta_rows.append(['Replacement Allowed', 'Yes' if replacement_allowed else 'No', '', ''])
    meta = Table([[Paragraph(_html(v), styles['body']) for v in row] for row in meta_rows], colWidths=[92,168,92,167])
    meta.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),PANEL),('BOX',(0,0),(-1,-1),.45,LINE),('INNERGRID',(0,0),(-1,-1),.3,LINE),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
    story.extend([meta, Paragraph('Requested items and proposed coverage', styles['section'])])
    original_rows = []
    for idx, group in enumerate(comparisons,1):
        for original in group['originals']:
            line = original['line']
            original_rows.append([
                f"PO: {_clean(getattr(getattr(getattr(line, 'operations_entry', None), 'order', None), 'external_po_number', None))}\nLine: {_clean(getattr(getattr(line, 'operations_entry', None), 'line_number', None))}\n{line.item.item_code}", line.item.item_name,
                _qty(line.requested_qty),
                _qty(original.get('original_stock_covered')),
                _qty(original.get('substitution_proposed')),
                _qty(original.get('unsatisfied')) if original.get('unsatisfied') is not None else '—',
            ])
    story.append(_table(['PO / Line / Item','Requested Item','Requested','Original Stock','Proposed Coverage','Uncovered'],original_rows,
                        [79,167,58,69,74,72],styles,num_cols={2,3,4,5}))
    story.append(Paragraph('Warehouse proposal and selected batch details', styles['section']))
    proposal_rows, batch_rows, public_batches = [], [], []
    for index, group in enumerate(comparisons,1):
        for item in group['items']:
            item_row = item.get('item')
            code = _clean(getattr(item_row,'item_code',None), str(item.get('item_id','—')))
            name = _clean(getattr(item_row,'item_name',None))
            details = list(item.get('batch_details') or ())
            proposed = int(item.get('quantity') or 0)
            if details and sum(int(row['selected_qty']) for row in details) != proposed:
                raise ValueError('Selected stock batch quantities do not match the proposed Item quantity.')
            kind = 'Suggestion only · Not Allocated' if item.get('suggestion_only') else _clean(item.get('kind'))
            proposal_rows.append([str(index),code,name,_qty(proposed),kind])
            if details:
                public_batches.append((f'{index} · {code} — {name}', details))
                for batch in details:
                    batch_rows.append([f'{index} · {code}',_clean(batch.get('batch')),_date(batch.get('mfg_date')),
                        _date(batch.get('exp_date')),_clean(batch.get('location')),_qty(batch.get('selected_qty'))])
            elif item.get('suggestion_only'):
                batch_rows.append([f'{index} · {code}','Not Allocated','—','—','No Batch Selected','—'])
            elif proposed:
                raise ValueError('A stock-backed proposal has no selected batch records.')
    story.append(_table(['Group','Item Code','Physical/Suggested Item','Quantity','Type'],proposal_rows,[40,85,181,57,156],styles,num_cols={3}))
    story.append(Spacer(1,7))
    if include_internal_details:
        story.append(_table(['Item/Group','Selected Batch','MFG Date','EXP Date','Warehouse/Location','Selected Quantity'],batch_rows,
                            [83,97,67,67,130,75],styles,num_cols={5}))
    else:
        for label, details in public_batches:
            story.append(Paragraph(_html(label), styles['section']))
            rows = [[_clean(b.get('batch')), _date(b.get('mfg_date')),
                     _date(b.get('exp_date')), _qty(b.get('selected_qty'))] for b in details]
            rows.append(['Total Selected Quantity', '', '', _qty(sum(int(b['selected_qty']) for b in details))])
            story.append(_table(['Batch Number', 'MFG', 'EXP', 'Quantity'], rows,
                                [208,104,104,103], styles, num_cols={3}))
    decisions = [(index, group.get('status') or '—', group.get('remarks') or '') for index, group in enumerate(comparisons, 1)]
    if decisions:
        story.append(Paragraph('Response decisions and remarks', styles['section']))
        story.append(_table(['Original / Group', 'Response Status', 'Relevant Remarks'],
                            [[str(n), status, note or '—'] for n, status, note in decisions],
                            [82, 154, 283], styles))
    if requester_remarks:
        story.append(Paragraph('Requester remarks', styles['section']))
        story.append(Paragraph(_html(requester_remarks), styles['body']))
    if remarks:
        story.append(Paragraph('Warehouse remarks', styles['section']))
        story.append(Paragraph(_html(remarks), styles['body']))
    notes = sorted(set(str(g.get('warning','')).strip() for g in comparisons if str(g.get('warning','')).strip()))
    if notes:
        story.append(Paragraph('Substitution / availability information', styles['section']))
        for note in notes:
            story.append(Paragraph(_html(note), styles['small']))
    story.append(Spacer(1,8))
    story.append(Paragraph('Requested-item coverage and physical substitute quantities are not treated as interchangeable units. Stock remains subject to current eligibility and authorized approval.',styles['small']))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def build_delivery_request_summary_pdf(view, suggestions=()):
    request_row = view.request
    is_celiac = getattr(request_row, 'request_type', None) == 'CELIAC'
    is_sales_po = getattr(request_row, 'request_type', None) == 'PO_DELIVERY'
    offer = request_row.offer
    if offer is None:
        raise ValueError('A Warehouse response is required to generate its summary.')
    lines = list(view.lines)
    from SIERRA_LIFE.app.modules.delivery_requests.comparison import proposal_comparison, requester_comparison
    offer_by_line = {int(row.delivery_request_line_id):row for row in offer.lines}
    comparisons = requester_comparison(proposal_comparison(lines, offer_by_line, suggestions))
    po_refs=[]
    for line in lines:
        op = line.operations_entry
        ref = str(op.order.external_po_number if op and op.order else '').strip()
        if ref and ref not in po_refs:
            po_refs.append(ref)
    po_ref = po_refs[0] if len(po_refs)==1 else f'{len(po_refs)} POs' if po_refs else '—'
    return render_delivery_response_pdf(
        request_ref=request_row.request_ref,po_ref=po_ref,
        po_context_rows=__import__('SIERRA_LIFE.app.modules.delivery_requests.po_context', fromlist=['delivery_po_context']).delivery_po_context(request_row),
        requester=getattr(request_row.requested_by,'username','—'),request_date=request_row.created_at,
        request_type=request_row.request_type_label,status=request_row.status_label,
        request_type_code=getattr(request_row, 'request_type', None),
        response_ref=offer.offer_ref,response_date=offer.response_at,
        remarks=offer.warehouse_reply_remarks or '',comparisons=comparisons,
        revision=int(offer.version),
        requester_remarks=request_row.remarks,
        hospital=(getattr(request_row, 'hospital_name', None) if is_celiac else
                  ', '.join(dict.fromkeys(str(line.operations_entry.hospital).strip() for line in lines
                      if line.operations_entry is not None and line.operations_entry.hospital)) or None),
        delivery_location=(None if not is_sales_po else
                  ', '.join(dict.fromkeys(str(line.operations_entry.delivery_location).strip() for line in lines
                      if line.operations_entry is not None and getattr(line.operations_entry, 'delivery_location', None))) or None),
        celiac_area=getattr(request_row, 'celiac_area_name', None) if is_celiac else None,
        number_of_meals=getattr(request_row, 'number_of_meals', None),
        replacement_allowed=request_row.effective_replacement_allowed if not (request_row.is_private and request_row.replacement_allowed is None) else None,
    )
