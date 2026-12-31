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
from reportlab.platypus import CondPageBreak, Image, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
from SIERRA_HEALTHCARE.app.core.delivery_workspace import WORKSPACE_LABEL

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
        'section': ParagraphStyle('DRQSection', parent=normal['Heading2'], fontName='Helvetica-Bold', fontSize=10, leading=13, textColor=GREEN, spaceBefore=10, spaceAfter=5, keepWithNext=False),
        'head': ParagraphStyle('DRQHead', parent=normal['Normal'], fontName='Helvetica-Bold', fontSize=7.2, leading=9, textColor=colors.white),
        'head_num': ParagraphStyle('DRQHeadNum', parent=normal['Normal'], fontName='Helvetica-Bold', fontSize=7.2, leading=9, alignment=TA_RIGHT, textColor=colors.white),
        'body': ParagraphStyle('DRQBody', parent=normal['Normal'], fontSize=7.7, leading=10, textColor=TEXT),
        'small': ParagraphStyle('DRQSmall', parent=normal['Normal'], fontSize=7, leading=9, textColor=MUTED),
        'num': ParagraphStyle('DRQNum', parent=normal['Normal'], fontSize=7.7, leading=10, alignment=TA_RIGHT, textColor=TEXT),
    }


def _add_section(story, title, styles, *, min_height=75):
    # Reserve room for the heading, table header and first row. keepWithNext
    # would keep the entire following LongTable together when it fits a fresh
    # page, leaving most of the previous page empty instead of splitting rows.
    story.extend([CondPageBreak(min_height), Paragraph(_html(title), styles['section'])])


def _table(headers, rows, widths, styles, *, num_cols=()):
    cell = lambda value, col, heading=False: Paragraph(_html(value), styles[('head_num' if col in num_cols else 'head') if heading else ('num' if col in num_cols else 'body')])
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
                                  celiac_area=None, number_of_meals=None, number_of_breads=None, replacement_allowed=None, delivery_location=None, box_size=None,
                                  request_type_code=None, po_context_rows=None, delivery_timing=None, preparation=False,
                                  explicit_shortage_decisions=False):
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
    unsent_label = 'UNSUBMITTED STOCK RESPONSE SUMMARY' if preparation else 'DRAFT — NOT SUBMITTED'
    story.append(Paragraph(unsent_label if draft else 'DELIVERY REQUEST · WAREHOUSE RESPONSE', styles['title']))
    meta_rows = [
        ['Originating Workspace', WORKSPACE_LABEL, 'Application', 'APEX GEN2'],
        ['Delivery Request', request_ref, 'Request Type', request_type],
        ['Requester', requester, 'Request Date', _date(request_date)],
        ['Status', 'Not submitted' if preparation else 'DRAFT — NOT SUBMITTED' if draft else status, 'Response Ref', response_ref or '—'],
        ['Response Revision', str(revision) if revision is not None else '—', 'Response Date', _date(response_date)],
    ]
    if delivery_timing:
        requested_timing = delivery_timing.get('response_requested') or delivery_timing.get('requested')
        proposed_timing = delivery_timing.get('final') or delivery_timing.get('proposed')
        meta_rows.append(['Requested Delivery', requested_timing.get('label') if requested_timing else 'Not recorded (legacy)',
                          'Final Delivery' if delivery_timing.get('final') else 'Warehouse Proposed Delivery',
                          proposed_timing.get('label') if proposed_timing else 'Not confirmed'])
        if delivery_timing.get('reason'):
            meta_rows.append(['Date Change Reason', delivery_timing['reason'],
                              'Timing Status', 'Finalized' if delivery_timing.get('final') else 'Proposal / subject to workflow approval'])
    if po_context_rows:
        # Group related PO fields in the same compact header. Keep every distinct
        # canonical context, rather than merging an area with another PO's dates.
        for context in po_context_rows:
            meta_rows.append(['PO / Type', ' · '.join(str(v) for v in (context.get('po_number'), context.get('po_type')) if v) or '—',
                              'Area', context.get('area') or '—'])
            meta_rows.append(['Delivery Type', context.get('delivery_type') or '—',
                              'PO Schedule Date', _date(context.get('schedule_date'))])
            meta_rows.append(['Delivery Location', context.get('delivery_location') or '—',
                              'Destination / Hospital', context.get('destination') or (hospital if is_celiac else '—')])
    else:
        if po_ref:
            meta_rows.append(['Related PO', po_ref, '', ''])
        if hospital:
            meta_rows.append(['Hospital Name' if is_celiac else 'Delivery Type' if is_sales_po else 'Hospital / NUPCO Store', hospital, '', ''])
        if delivery_location and (is_sales_po or (preparation and request_type_code == 'PRIVATE')):
            meta_rows.append(['Delivery Location', delivery_location, '', ''])
        if is_celiac:
            meta_rows.append(['Celiac Area', celiac_area or '—', '', ''])
    if is_celiac:
        count_label = 'Breads / Meals' if number_of_breads is not None else 'Number of Meals'
        count_value = f'{_qty(number_of_breads)} / {_qty(number_of_meals)}' if number_of_breads is not None else _qty(number_of_meals)
        meta_rows.append([count_label, count_value, 'Box Size', {'BIG_BOX': 'Big Box', 'SMALL_BOX': 'Small Box'}.get(box_size, 'Not selected (legacy request)')])
    if replacement_allowed is not None:
        meta_rows.append(['Replacement Allowed', 'Yes' if replacement_allowed else 'No', '', ''])
    meta = Table([[Paragraph(_html(v), styles['body']) for v in row] for row in meta_rows], colWidths=[92,168,92,167])
    meta.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),PANEL),('BOX',(0,0),(-1,-1),.45,LINE),('INNERGRID',(0,0),(-1,-1),.3,LINE),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
    story.append(meta)
    _add_section(story, 'Requested items and proposed coverage', styles, min_height=125)
    original_rows = []
    for idx, group in enumerate(comparisons,1):
        for original in group['originals']:
            line = original['line']
            denomination_note = ''
            if is_celiac and getattr(line, 'celiac_denomination', None) is not None:
                category = getattr(line, 'celiac_item_category', None)
                if category == 'BREAD':
                    label = 'bread'
                    saved_count = getattr(line, 'celiac_number_of_breads', None)
                    multiplier = saved_count if saved_count is not None else number_of_breads
                else:
                    label = 'meal'
                    saved_count = getattr(line, 'celiac_number_of_meals', None)
                    multiplier = saved_count if saved_count is not None else number_of_meals
                denomination_note = (f"\nApplied denomination: {line.celiac_denomination} {getattr(line, 'celiac_uom', None) or 'PCS'} "
                                     f"per {label} × {_qty(multiplier)} {label}s")
            identity = f"{line.item.item_code}\nNUPCO: {_clean(getattr(line.item, 'nupco_code', None))}"
            if not (preparation and request_type_code == 'PRIVATE'):
                identity = (f"PO: {_clean(getattr(getattr(getattr(line, 'operations_entry', None), 'order', None), 'external_po_number', None))}\n"
                            f"Line: {_clean(getattr(getattr(line, 'operations_entry', None), 'line_number', None))}\n" + identity)
            original_rows.append([
                identity, line.item.item_name + denomination_note,
                _qty(line.requested_qty),
                _qty(original.get('original_stock_covered')),
                _qty(original.get('covered') if preparation else original.get('substitution_proposed')),
                _qty(original.get('unsatisfied')) if original.get('unsatisfied') is not None else '—',
            ])
    story.append(_table(['Item / NUPCO' if preparation and request_type_code == 'PRIVATE' else 'PO / Line / Item / NUPCO',
                        'Requested Item','Requested','Original Stock','Covered Qty' if preparation else 'Proposed Coverage','Uncovered'],original_rows,
                        [79,167,58,69,74,72],styles,num_cols={2,3,4,5}))
    _add_section(story, 'Warehouse proposal and selected batch details', styles, min_height=100)
    def batch_label(batch):
        text = _clean(batch.get('batch'))
        if batch.get('flavour'):
            text += ' · ' + _clean(batch['flavour']) + ' · ' + _clean(batch['item_code'])
        return text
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
            proposal_rows.append([str(index),code + '\nNUPCO: ' + _clean(getattr(item_row, 'nupco_code', None)),name,_qty(proposed),kind])
            if details:
                public_batches.append((f'{index} · {code} — {name}', details))
                for batch in details:
                    batch_rows.append([f'{index} · {code}',batch_label(batch),_date(batch.get('mfg_date')),
                        _date(batch.get('exp_date')),_clean(batch.get('location')),_qty(batch.get('selected_qty'))])
            elif item.get('suggestion_only'):
                batch_rows.append([f'{index} · {code}','Not Allocated','—','—','No Batch Selected','—'])
            elif proposed:
                raise ValueError('A stock-backed proposal has no selected batch records.')
    story.append(_table(['Group','Item Code / NUPCO','Proposed Item' if preparation else 'Physical/Suggested Item',
                        'Actual Delivery Qty' if preparation else 'Quantity','Type'],proposal_rows,[40,85,181,57,156],styles,num_cols={3}))
    story.append(Spacer(1,7))
    if preparation:
        for label, details in public_batches:
            _add_section(story, label, styles, min_height=90)
            rows = [[batch_label(b), _date(b.get('mfg_date')), _date(b.get('exp_date')),
                     '\n'.join(dict.fromkeys((_clean(b.get('warehouse')), _clean(b.get('location'))))),
                     _qty(b.get('selected_qty'))] for b in details]
            rows.append(['Total Selected Quantity', '', '', '', _qty(sum(int(b['selected_qty']) for b in details))])
            story.append(_table(['Batch Number', 'MFG', 'EXP', 'Warehouse / Location', 'Batch Qty'], rows,
                                [113,62,62,196,86], styles, num_cols={4}))
    elif include_internal_details:
        story.append(_table(['Item/Group','Selected Batch','MFG Date','EXP Date','Warehouse/Location','Selected Quantity'],batch_rows,
                            [83,97,67,67,130,75],styles,num_cols={5}))
    else:
        for label, details in public_batches:
            _add_section(story, label, styles, min_height=90)
            rows = [[batch_label(b), _date(b.get('mfg_date')),
                     _date(b.get('exp_date')), _qty(b.get('selected_qty'))] for b in details]
            rows.append(['Total Selected Quantity', '', '', _qty(sum(int(b['selected_qty']) for b in details))])
            story.append(_table(['Batch Number', 'MFG', 'EXP', 'Quantity'], rows,
                                [208,104,104,103], styles, num_cols={3}))
    decisions = []
    for index, group in enumerate(comparisons, 1):
        if explicit_shortage_decisions:
            saved_decisions = group.get('shortage_decisions')
            if saved_decisions is not None:
                decisions.extend((index, decision['status'], decision['note']) for decision in saved_decisions)
                continue
            # Celiac preparation distinguishes an outstanding allocation from
            # a confirmed Warehouse decision. A blank note is never a shortage.
            if not int(group.get('shortage_qty') or 0) or not str(group.get('remarks') or '').strip():
                continue
            note = f"Confirmed unavailable coverage: {_qty(group['shortage_qty'])}. {str(group['remarks']).strip()}"
        else:
            note = group.get('remarks') or ''
        decisions.append((index, group.get('status') or '—', note))
    if decisions:
        _add_section(story, 'Response decisions and remarks', styles, min_height=90)
        story.append(_table(['Original / Group', 'Response Status', 'Relevant Remarks'],
                            [[str(n), status, note or '—'] for n, status, note in decisions],
                            [82, 154, 283], styles))
    if requester_remarks:
        _add_section(story, 'Requester remarks', styles)
        story.append(Paragraph(_html(requester_remarks), styles['body']))
    if remarks:
        _add_section(story, 'Warehouse remarks', styles)
        story.append(Paragraph(_html(remarks), styles['body']))
    notes = sorted(set(str(g.get('warning','')).strip() for g in comparisons if str(g.get('warning','')).strip()))
    if notes:
        _add_section(story, 'Substitution / availability information', styles)
        for note in notes:
            story.append(Paragraph(_html(note), styles['small']))
    story.append(Spacer(1,8))
    if preparation:
        story.append(Paragraph('This summary is unsubmitted preparation only. It creates no Warehouse response, stock hold, booking or physical delivery. Stock and PO availability will be checked again when Send Warehouse Response is confirmed.', styles['small']))
    story.append(Paragraph('Requested-item coverage and physical substitute quantities are not treated as interchangeable units. Stock remains subject to current eligibility and authorized approval.',styles['small']))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def _submitted_celiac_shortages(request_row, offer, comparisons):
    """Read the immutable submitted decision, never a subsequently edited draft.

    One bounded JSON projection supplies all visible requested lines. Historical
    responses without the explicit snapshot keep their established PDF behavior.
    """
    if not getattr(offer, 'celiac_holding_response', False):
        return None
    from sqlalchemy import select
    from SIERRA_HEALTHCARE.app.extensions import db
    from .models import CeliacResponsePreparation
    snapshot = db.session.scalar(select(CeliacResponsePreparation.state['submitted_response']).where(
        CeliacResponsePreparation.delivery_request_id == request_row.id,
        CeliacResponsePreparation.workflow_cycle == offer.workflow_cycle,
        CeliacResponsePreparation.offer_id == offer.id))
    submitted_version = snapshot.get('offer_version') if isinstance(snapshot, dict) else None
    # Requester approval, rejection and a request for changes advance the offer
    # version without replacing its submitted proposal. A later Warehouse
    # submission replaces this snapshot in the same transaction as the proposal.
    if (not isinstance(snapshot, dict) or str(snapshot.get('offer_id')) != str(offer.id)
            or type(submitted_version) is not int
            or not 1 <= submitted_version <= int(offer.version)):
        return None
    shortages = {str(value['request_line_id']): value for value in snapshot.get('shortages', [])}
    for group in comparisons:
        decisions = []
        for original in group['originals']:
            line = original['line']
            decision = shortages.get(str(line.id))
            if not decision or not str(decision.get('reason') or '').strip() or int(decision.get('quantity') or 0) <= 0:
                continue
            label = f"PO Line {_clean(getattr(line.operations_entry, 'line_number', None))} · {line.item.item_name}"
            note = f"{label}\nConfirmed unavailable coverage: {_qty(decision['quantity'])}. {decision['reason']}"
            decisions.append({'status': 'Partial Supply' if int(decision['covered_qty']) else 'Unable to Supply',
                              'note': note})
        group['shortage_decisions'] = decisions
    return snapshot


def build_delivery_request_summary_pdf(view, suggestions=()):
    request_row = view.request
    is_celiac = getattr(request_row, 'request_type', None) == 'CELIAC'
    is_sales_po = getattr(request_row, 'request_type', None) == 'PO_DELIVERY'
    offer = request_row.offer
    if offer is None:
        raise ValueError('A Warehouse response is required to generate its summary.')
    lines = list(view.lines)
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.comparison import proposal_comparison, requester_comparison
    offer_by_line = {int(row.delivery_request_line_id):row for row in offer.lines}
    comparisons = requester_comparison(proposal_comparison(lines, offer_by_line, suggestions))
    submitted = _submitted_celiac_shortages(request_row, offer, comparisons) if is_celiac else None
    po_refs=[]
    for line in lines:
        op = line.operations_entry
        ref = str(op.order.external_po_number if op and op.order else '').strip()
        if ref and ref not in po_refs:
            po_refs.append(ref)
    po_ref = po_refs[0] if len(po_refs)==1 else f'{len(po_refs)} POs' if po_refs else '—'
    return render_delivery_response_pdf(
        request_ref=request_row.request_ref,po_ref=po_ref,
        po_context_rows=__import__('SIERRA_HEALTHCARE.app.modules.delivery_requests.po_context', fromlist=['delivery_po_context']).delivery_po_context(view),
        requester=getattr(request_row.requested_by,'username','—'),request_date=request_row.created_at,
        delivery_timing=__import__('SIERRA_HEALTHCARE.app.modules.delivery_requests.delivery_timing', fromlist=['delivery_timing_payload']).delivery_timing_payload(request_row),
        request_type=request_row.request_type_label,status=request_row.status_label,
        request_type_code=getattr(request_row, 'request_type', None),
        response_ref=offer.offer_ref,response_date=offer.response_at,
        remarks=submitted.get('remarks', '') if submitted is not None else offer.warehouse_reply_remarks or '',
        comparisons=comparisons, explicit_shortage_decisions=submitted is not None,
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
        number_of_breads=getattr(request_row, 'number_of_breads', None),
        box_size=getattr(request_row, 'box_size', None) if is_celiac else None,
        replacement_allowed=request_row.effective_replacement_allowed if not (request_row.is_private and request_row.replacement_allowed is None) else None,
    )


def render_warehouse_rejection_pdf(row, *, visible_lines=None):
    """History-only PDF for direct Warehouse rejection (no stock response exists).

    Never manufacture an offer, batch reservation or Unable to Supply record.
    """
    from .models import DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE
    if row.status != DELIVERY_REQUEST_REJECTED_BY_WAREHOUSE or not row.warehouse_rejection_reason:
        raise ValueError("No Warehouse rejection decision is recorded for this request.")
    styles = _styles()
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=38, rightMargin=38,
        topMargin=38, bottomMargin=48,
        title=f"{WORKSPACE_LABEL} · {row.request_ref} · Warehouse Rejection",
        author="APEX GEN2")
    story = []
    if LOGO_PATH.is_file():
        try:
            story.append(Image(str(LOGO_PATH), width=99, height=43, kind='proportional'))
            story.append(Spacer(1, 6))
        except Exception:
            pass
    story.append(Paragraph('DELIVERY REQUEST · REJECTED BY WAREHOUSE', styles['title']))
    reviewer = row.warehouse_rejected_by.username if row.warehouse_rejected_by else '—'
    # Operations-only scoped PDFs must not disclose references from lines the
    # requester cannot view; Warehouse's full-scope page retains the full PO list.
    if visible_lines is None:
        visible_po_ref = row.order_reference
    else:
        visible_po_ref = ', '.join(dict.fromkeys(
            str(line.operations_entry.order.external_po_number)
            for line in visible_lines
            if line.operations_entry is not None and line.operations_entry.order is not None
        )) or ('Private / Cash' if row.is_private else '—')
    from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime
    info = [
        ['Delivery Request', row.request_ref, 'Type', row.request_type_label],
        ['Status', row.status_label, 'PO Reference', visible_po_ref],
        ['Requester', row.requested_by.username if row.requested_by else '—', 'Request Date', _date(row.created_at)],
        ['Rejected By', reviewer, 'Rejected At', format_business_datetime(row.warehouse_rejected_at)],
    ]
    from .delivery_timing import requested_delivery_payload
    requested_timing = requested_delivery_payload(row)
    if requested_timing:
        info.append(['Requested Delivery', requested_timing['label'], 'Warehouse Delivery', 'No delivery confirmed'])
    if row.is_celiac:
        breads = getattr(row, 'number_of_breads', None)
        info.append(['Box Size', row.box_size_label, 'Breads / Meals' if breads is not None else 'Number of Meals',
                     f'{_qty(breads)} / {_qty(row.number_of_meals)}' if breads is not None else _qty(row.number_of_meals)])
        info.append(['Area', row.celiac_area_name, 'Hospital', row.hospital_name or '—'])
    table = Table([[Paragraph(_html(value), styles['body']) for value in cells] for cells in info],
                  colWidths=[92, 168, 92, 167])
    table.setStyle(TableStyle([('BACKGROUND', (0,0),(-1,-1),PANEL),
        ('INNERGRID',(0,0),(-1,-1),.35,LINE),('BOX',(0,0),(-1,-1),.5,LINE),
        ('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),6),
        ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
    story.append(table)
    _add_section(story,'Warehouse rejection decision',styles,min_height=80)
    story.append(Paragraph(_html(row.warehouse_rejection_reason),styles['body']))
    _add_section(story,'Original requested items (unchanged)',styles,min_height=100)
    items = []
    for line in (visible_lines if visible_lines is not None else row.lines):
        op = line.operations_entry
        po = op.order.external_po_number if op is not None and op.order is not None else None
        po_line = op.line_number if op is not None else None
        item = line.item
        items.append([
            f"{_clean(po)} / {_clean(po_line)}" if po else 'Private / Cash' if row.is_private else '—',
            f"{_clean(item.item_code)}\nNUPCO: {_clean(item.nupco_code)}",
            item.item_name,
            _qty(line.requested_qty),
        ])
    story.append(_table(['PO / Line','Item Code / NUPCO','Requested Item','Requested Quantity'],
        items,[105,121,228,65],styles,num_cols=(3,)))
    story.append(Spacer(1,10))
    story.append(Paragraph('This request was rejected before Warehouse stock preparation. No stock response, '
        'booking, batch reservation or Inventory movement is represented by this document.',styles['small']))
    doc.build(story,onFirstPage=_footer,onLaterPages=_footer)
    return buf.getvalue()
