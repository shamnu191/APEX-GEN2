"""Current Procurement report appendices; issued order bytes are never overwritten."""
from collections import defaultdict
from io import BytesIO
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Spacer, LongTable, TableStyle, SimpleDocTemplate
from .reporting import readiness_by_identity
from .reporting_flow import fulfilment_by_identity, REMAINING_BASIS
from .comments import comment_report_records


def _text(value):
    return escape(str(value if value is not None else '')).replace('\n', '<br/>')


def _qty(value):
    if value is None:
        return 'Review required'
    return f'{value:,.3f}'.rstrip('0').rstrip('.') if value else '0'


def _table(headers, rows, widths, body):
    head = ParagraphStyle('Report detail header', parent=body, textColor=colors.white, fontName='Helvetica-Bold')
    numeric = {i for i,h in enumerate(headers) if 'Quantity' in h or h in ('Dispatched','Ready to Dispatch')}
    head_right = ParagraphStyle('Report numeric header',parent=head,alignment=2)
    body_right = ParagraphStyle('Report numeric detail',parent=body,alignment=2)
    data = [[Paragraph(_text(v), head_right if i in numeric else head) for i,v in enumerate(headers)]]
    data.extend([[Paragraph(_text(v), body_right if i in numeric else body) for i,v in enumerate(row)] for row in rows])
    table = LongTable(data, colWidths=widths, repeatRows=1, hAlign='LEFT', splitInRow=1)
    table.setStyle(TableStyle([
        ('BACKGROUND',(0,0),(-1,0),colors.HexColor('#17365D')),
        ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#F5F9FC')]),
        ('LINEBELOW',(0,0),(-1,-1),.35,colors.HexColor('#D9E2EC')),
        ('VALIGN',(0,0),(-1,-1),'TOP'),
        ('LEFTPADDING',(0,0),(-1,-1),5),('RIGHTPADDING',(0,0),(-1,-1),5),
        ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
    return table


def procurement_report_flowables(po_id, lines, *, width=168*mm):
    """Only report-authorized canonical PO/line IDs enter these fresh reads."""
    lines = list(lines)
    line_ids = [int(line.id) for line in lines]
    summaries, details = readiness_by_identity([po_id], line_ids=line_ids)
    comments = comment_report_records([po_id], line_ids=line_ids)
    fulfilment = fulfilment_by_identity([po_id], line_ids=line_ids)
    body = ParagraphStyle('Procurement detail', fontName='Helvetica', fontSize=8, leading=11,
        textColor=colors.HexColor('#243B53'), spaceAfter=4, splitLongWords=True)
    heading = ParagraphStyle('Procurement section', parent=body, fontName='Helvetica-Bold', fontSize=11,
        leading=15, spaceBefore=10, spaceAfter=7, keepWithNext=True)
    sub = ParagraphStyle('Procurement line', parent=body, fontName='Helvetica-Bold', keepWithNext=True)
    meta = ParagraphStyle('Procurement attribution', parent=body, fontSize=7.5,
        textColor=colors.HexColor('#627D98'), keepWithNext=True)
    intro = ParagraphStyle('Procurement summary introduction', parent=body, keepWithNext=True)
    flow = [Paragraph('Procurement Fulfilment - Current PO Line Summary', heading),
        Paragraph('Quantities below are informational current balances. Already Received counts confirmed physical receipt, including damaged goods but excluding missing goods. In Transit uses only the actual linked dispatch/receipt records.', intro),
        Paragraph(_text(REMAINING_BASIS), body)]
    rows = []
    for line in lines:
        value = fulfilment.get(int(line.id), {})
        rows.append([str(line.line_number or ''), line.item.item_name,
            _qty(value.get('ordered_qty')), _qty(value.get('already_received_qty')),
            _qty(value.get('remaining_po_qty'))])
    flow.append(_table(['PO Line', 'Item', 'Ordered Quantity', 'Already Received Quantity', 'Remaining PO Quantity'],
        rows, [width*f for f in (.1,.4,.15,.18,.17)], body))
    flow.append(Spacer(1, 3*mm))
    rows = []
    for line in lines:
        ready = summaries.get(int(line.id), {})
        value = fulfilment.get(int(line.id), {})
        rows.append([str(line.line_number or ''), ready.get('status', 'Not Ready'),
            _qty(ready.get('total_ready_qty', 0)), _qty(ready.get('ready_to_dispatch_qty', 0)),
            _qty(value.get('dispatched_qty')), _qty(value.get('in_transit_qty'))])
    flow.append(_table(['PO Line', 'Ready Status', 'Total Ready Quantity', 'Ready to Dispatch Quantity',
        'Dispatched Quantity', 'In Transit Quantity'], rows, [width*f for f in (.1,.2,.17,.19,.17,.17)], body))
    for line in lines:
        note = fulfilment.get(int(line.id), {}).get('reconciliation_notes', '')
        if note:
            flow.append(Paragraph('Line '+_text(line.line_number)+': '+_text(note), body))
    groups = defaultdict(list)
    for row in details:
        groups[int(row['line_id'])].append(row)
    for line in lines:
        entries = groups.get(int(line.id), [])
        if not entries:
            continue
        flow.append(Paragraph('Ready to Ship Details — Line '+_text(line.line_number)+' · '+_text(line.item.item_name), heading))
        rows = [[r['ready_ref'], r['ready_date'].strftime('%d %b %Y') if r['ready_date'] else '—',
            _qty(r['ready_qty']), _qty(r['effective_dispatched_qty']), _qty(r['ready_to_dispatch_qty']), r['ready_status']] for r in entries]
        flow.append(_table(['Ready Ref','Ready Date','Ready Quantity','Dispatched','Ready to Dispatch','Status'],
            rows, [width*f for f in (.22,.15,.13,.14,.17,.19)], body))
        value = summaries[int(line.id)]
        flow.append(Paragraph('Valid total ready: '+_qty(value['total_ready_qty'])+' · Linked dispatched: '+_qty(value['dispatched_qty'])+
            ' · Ready to dispatch: '+_qty(value['ready_to_dispatch_qty']), body))
        released = sum(r['released_qty'] for r in entries)
        invalid = sum(r['unavailable_qty'] for r in entries)
        if released or invalid:
            flow.append(Paragraph('Released staging: '+_qty(released)+' · Unavailable / review staging: '+_qty(invalid)+
                '. These quantities do not contribute to the current ready balance.', body))
    header = [r for r in comments if r['line_id'] is None]
    line_comments = defaultdict(list)
    for row in comments:
        if row['line_id'] is not None:
            line_comments[row['line_id']].append(row)
    def append_comments(records):
        for row in records:
            stamp = row['created']+' — '+row['author']
            if row['edited']:
                stamp += ' · Edited '+row['edited']
            flow.append(Paragraph(_text(stamp), meta))
            flow.append(Paragraph(_text(row['text']), body))
            flow.append(Spacer(1,2*mm))
    flow.append(Paragraph('Purchase Order Comments', heading))
    if header:
        append_comments(header)
    else:
        flow.append(Paragraph('No Purchase Order comments.', body))
    if line_comments:
        flow.append(Paragraph('PO Line Comments', heading))
        for line in lines:
            records = line_comments.get(int(line.id), [])
            if records:
                flow.append(Paragraph('Line '+_text(line.line_number)+' · '+_text(line.item.item_name), sub))
                append_comments(records)
    return flow


def append_current_procurement_pdf(issued_content, po, *, version):
    """Issued pages retain their exact content; append a fresh read-only supplement."""
    from pypdf import PdfReader, PdfWriter
    from SIERRA_HEALTHCARE.app.core.timezone import business_now
    from .pdf import _page_chrome
    lines = [line for line in po.lines if int(line.added_version) <= int(version)]
    stream = BytesIO()
    doc = SimpleDocTemplate(stream, pagesize=A4, leftMargin=21*mm, rightMargin=21*mm,
        topMargin=25*mm, bottomMargin=20*mm, title=po.po_ref+' Current Report Supplement')
    title = ParagraphStyle('Current supplement',fontName='Helvetica-Bold',fontSize=13,leading=17,spaceAfter=10)
    note = ParagraphStyle('Supplement context',fontName='Helvetica',fontSize=8,leading=12,spaceAfter=10)
    story = [Paragraph('Current Purchase Order Report Supplement',title),
        Paragraph(_text(f'{po.po_ref} · Issued version {version} · As of {business_now().strftime("%d %b %Y %H:%M")}'),note),
        Paragraph('The preceding issued order is preserved as originally issued. This appendix contains the current informational comments and Ready/Dispatch/Transit/Received balances; it does not amend order quantities, prices or terms.',note)]
    story.extend(procurement_report_flowables(po.id,lines))
    chrome=_page_chrome(po.po_ref)
    doc.build(story,onFirstPage=chrome,onLaterPages=chrome)
    output=BytesIO()
    writer=PdfWriter()
    writer.append(PdfReader(BytesIO(issued_content)))
    writer.append(PdfReader(BytesIO(stream.getvalue())))
    writer.write(output)
    return output.getvalue()
