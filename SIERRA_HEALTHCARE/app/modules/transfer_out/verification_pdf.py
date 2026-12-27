"""A separate printable picking check. Never calls the official TO renderer."""
from datetime import date
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from xml.sax.saxutils import escape
import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

MARK = b'%APEX-UNSIGNED-VERIFICATION '
NAVY, TEAL, GREY = '#143448', '#087F75', '#486476'
WIDTH, HEIGHT = landscape(A4)
MARGIN = 32
RIGHT = WIDTH - MARGIN
NORMAL, BOLD, ARABIC = 'TORegular', 'TOBold', 'TOArabic'


@lru_cache(maxsize=1)
def _fonts():
    root = Path(__file__).parents[2] / 'resources/invoice/fonts'
    for name, path in [(NORMAL, 'NotoSans-Regular'), (BOLD, 'NotoSans-Bold'), (ARABIC, 'NotoNaskhArabic-Regular')]:
        pdfmetrics.registerFont(TTFont(name, str(root / (path + '.ttf'))))
    return True


def _paragraph(value, width, size=9, bold=False, color=NAVY):
    value = ' '.join(str(value or '').split())
    if re.search(r'[\u0600-\u06ff]', value):
        value = get_display(arabic_reshaper.reshape(value))
    value = re.sub(r'[\u0600-\u06ff\ufb50-\ufdff\ufe70-\ufeff]+',
                   lambda m: f'<font name="{ARABIC}">{m.group()}</font>', escape(value))
    paragraph = Paragraph(value, ParagraphStyle('verification', fontName=BOLD if bold else NORMAL,
                          fontSize=size, leading=size*1.35, textColor=HexColor(color)))
    _, height = paragraph.wrap(width, 9000)
    return paragraph, height


def build(reference, data):
    _fonts()
    output = BytesIO()
    pdf = Canvas(output, pagesize=(WIDTH, HEIGHT), invariant=1)
    pdf.setTitle(f'Transfer Out Verification | {reference}')
    pdf.setAuthor('Sierra Healthcare')
    pdf.setSubject('APEX verification sheet ' + (data.get('draft') or reference))
    headings = ('Item Code', 'Item Name', 'Batch', 'Qty', 'Location', 'Verified By', 'Signature')
    widths = [84, 166, 93, 81, 130, 112, RIGHT - MARGIN - 666]
    day = date.fromisoformat(data['date']).strftime('%d-%m-%Y')
    sources = '   /   '.join(data['refs'])
    subtitle = data.get('draft') or ('Issued' if data.get('historical') else 'Before issue')
    page = 0

    def line(x, y, value, size=9, color=NAVY, right=False, bold=False):
        pdf.setFillColor(HexColor(color))
        pdf.setFont(BOLD if bold else NORMAL, size)
        (pdf.drawRightString if right else pdf.drawString)(x, y, value)

    def header():
        nonlocal page
        page += 1
        pdf.setFillColor(HexColor(TEAL))
        pdf.rect(MARGIN, HEIGHT-31, 29, 3, fill=1, stroke=0)
        line(MARGIN+36, HEIGHT-33, 'SIERRA HEALTHCARE', 10, TEAL, bold=True)
        line(MARGIN, HEIGHT-61, 'Transfer Out Verification', 19, bold=True)
        line(RIGHT, HEIGHT-34, reference, 13, NAVY, True, True)
        line(RIGHT, HEIGHT-55, f'{subtitle}    /    {day}', 9, GREY, True)
        y = HEIGHT-73
        for key, val in [('Destination', data['destination']), ('Sources', sources)]:
            if not val:
                continue
            line(MARGIN, y-10, key, 8.5, TEAL, bold=True)
            para, height = _paragraph(val, RIGHT-MARGIN-84, 8.5)
            if height > 96:
                para, height = _paragraph('See source list on the following page.', RIGHT-MARGIN-84, 8.5)
            para.drawOn(pdf, MARGIN+84, y-height)
            y -= height+6
        pdf.setFillColor(HexColor(NAVY))
        pdf.rect(MARGIN, y-25, RIGHT-MARGIN, 24, fill=1, stroke=0)
        x = MARGIN
        for title, width in zip(headings, widths):
            line(x+7, y-17, title, 8.6, '#FFFFFF', bold=True)
            x += width
        return y-25

    def footer():
        pdf.setStrokeColor(HexColor('#ADBFCA'))
        pdf.line(MARGIN, 36, RIGHT, 36)
        line(MARGIN, 20, 'Check the physical quantity at each source location. Print your name and sign each verified row.', 8, GREY)
        line(RIGHT, 20, f'{reference}   /   Page {page}', 8, GREY, True)
        pdf.showPage()

    y = header()
    for idx, row in enumerate(data['rows']):
        values = [row['code'], row['name'], row['batch'], f"{row['qty']:,} {row['uom']}", row['location']]
        parts = [_paragraph(v, w-14, bold=i in (0, 3)) for i, (v, w) in enumerate(zip(values, widths))]
        height = max(46, max(h for _, h in parts)+15)
        if y-height < 48:
            footer()
            y = header()
        if idx % 2:
            pdf.setFillColor(HexColor('#F4F9F9'))
            pdf.rect(MARGIN, y-height, sum(widths[:5]), height, fill=1, stroke=0)
        x = MARGIN
        pdf.setStrokeColor(HexColor('#ACBDC8'))
        pdf.setLineWidth(.5)
        for i, width in enumerate(widths):
            pdf.rect(x, y-height, width, height, fill=0, stroke=1)
            if i < len(parts):
                para, h = parts[i]
                para.drawOn(pdf, x+7, y-(height+h)/2)
            x += width
        y -= height
    footer()
    for key, value in [('Destination', data['destination']), ('Sources', sources)]:
        if _paragraph(value, RIGHT-MARGIN-84, 8.5)[1] <= 96:
            continue
        for at in range(0, len(value), 2500):
            page += 1
            line(MARGIN, HEIGHT-42, 'Sierra Healthcare   /   Transfer Out Verification', 13, TEAL, bold=True)
            line(MARGIN, HEIGHT-65, key, 11, bold=True)
            block, h = _paragraph(value[at:at+2500], RIGHT-MARGIN, 8.5)
            block.drawOn(pdf, MARGIN, HEIGHT-85-h)
            footer()
    pdf.save()
    raw = output.getvalue()
    # Keep startxref intact. A signed incremental update has a new final trailer.
    prefix, suffix = raw.rsplit(b'startxref', 1)
    return prefix + MARK + sha256(raw.rstrip()).hexdigest().encode() + b'\nstartxref' + suffix


def is_blank(stream):
    stream.seek(0)
    raw = stream.read().rstrip()
    stream.seek(0)
    prefix, _, end = raw.rpartition(MARK)
    if not prefix:
        return False
    checksum, _, trailer = end.partition(b'\n')
    return sha256(prefix + trailer).hexdigest().encode() == checksum



def matches_review(stream, pk):
    """Enforce embedded draft provenance when preserved by a signing tool.
    Scans are bound by the uploader to the selected review and confirmed visually.
    """
    from pypdf import PdfReader
    try:
        stream.seek(0)
        meta = PdfReader(stream, strict=True).metadata
        subject = str((meta or {}).get('/Subject', ''))
        match = re.fullmatch(r'APEX verification sheet TOV-(\d+)', subject)
        return not match or int(match.group(1)) == int(pk)
    except Exception:
        return False
    finally:
        stream.seek(0)
