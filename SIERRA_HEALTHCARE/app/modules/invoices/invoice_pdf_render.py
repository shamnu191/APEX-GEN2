"""Approved bilingual A4 invoice preview, independent of database access."""
from __future__ import annotations

from decimal import Decimal
from functools import cached_property, lru_cache
from io import BytesIO
from pathlib import Path
import threading
import unicodedata

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import BaseDocTemplate, Flowable, Frame, KeepTogether, LongTable, PageTemplate, Spacer, Table, TableStyle

from .amount_words import amount_in_words
from .company_profile import HEALTHCARE_INVOICE_COMPANY as COMPANY


INK = colors.HexColor('#173B48')
TEAL = colors.HexColor('#167D79')
DARK_TEAL = colors.HexColor('#23555D')
MUTED = colors.HexColor('#5B7180')
BORDER = colors.HexColor('#CEDDE2')
PALE = colors.HexColor('#F3F8F9')
WHITE = colors.white
_FONT_LOCK = threading.RLock()

class _InvoiceArabicReshaper(arabic_reshaper.ArabicReshaper):
    # arabic-reshaper 3.0.0 checks an unmangled private attribute in this
    # property, rebuilding its immutable ligature regex for every text run.
    # Cache only that configuration-derived regex, never invoice content.
    @cached_property
    def _ligatures_re(self):
        return super()._ligatures_re


_RESHAPER = _InvoiceArabicReshaper(configuration={'delete_harakat': False, 'shift_harakat_position': True})
_RESHAPER._ligatures_re  # Initialize the immutable pattern before concurrent renders.


@lru_cache(maxsize=1)
def fonts():
    root = Path(__file__).resolve().parents[2] / 'resources' / 'invoice' / 'fonts'
    names = {}
    with _FONT_LOCK:
        for key, filename in [('en', 'NotoSans-Regular.ttf'), ('en_bold', 'NotoSans-Bold.ttf'),
                              ('ar', 'NotoNaskhArabic-Regular.ttf'), ('ar_bold', 'NotoNaskhArabic-Bold.ttf')]:
            name = 'ApexInvoice0296_' + key
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, str(root / filename)))
            names[key] = name
    return names


def is_rtl(value):
    for char in value:
        direction = unicodedata.bidirectional(char)
        if direction in ('R', 'AL'):
            return True
        if direction == 'L':
            return False
    return False


class Text(Flowable):
    """Wrap logical text before shaping each visual line.

    Shaping a whole paragraph and subsequently wrapping the reversed glyphs
    reverses Arabic line order. This flowable retains the logical line breaks,
    then applies Unicode bidi per line and draws embedded fallback font runs.
    """
    def __init__(self, text='', *, size=8, bold=False, color=INK, align='left', leading=None, rtl=None):
        super().__init__()
        self.text = str(text or '')
        self.size, self.bold, self.color, self.align = size, bold, color, align
        self.leading = leading or size * 1.42
        self.rtl = is_rtl(self.text) if rtl is None else bool(rtl)
        self._fixed_lines = None
        self._wrap_width = None
        self._measure_cache = {}
        self._runs_cache = {}

    def _runs(self, logical):
        if logical in self._runs_cache:
            return self._runs_cache[logical]
        names = fonts()
        contains_arabic = any(unicodedata.bidirectional(char) in ('R', 'AL') for char in logical)
        visual = get_display(_RESHAPER.reshape(logical), base_dir='R' if self.rtl else 'L') if contains_arabic else logical
        primary, fallback = names['ar_bold' if self.bold else 'ar'], names['en_bold' if self.bold else 'en']
        runs = []
        for char in visual:
            if char in '\r\n' or unicodedata.category(char) in ('Cf', 'Cc'):
                continue
            arabic = ord(char) >= 0x600 and (ord(char) <= 0x8ff or 0xfb50 <= ord(char) <= 0xfeff)
            chosen = primary if arabic else fallback
            if ord(char) not in pdfmetrics.getFont(chosen).face.charToGlyph:
                alternative = fallback if chosen == primary else primary
                if ord(char) in pdfmetrics.getFont(alternative).face.charToGlyph:
                    chosen = alternative
                else:
                    from .invoice_pdf import InvoicePDFError
                    raise InvoicePDFError('A saved invoice character is unsupported by the embedded bilingual fonts. Correct the source text before downloading this document.')
            if runs and runs[-1][0] == chosen:
                runs[-1] = (chosen, runs[-1][1] + char)
            else:
                runs.append((chosen, char))
        self._runs_cache[logical] = tuple(runs)
        return self._runs_cache[logical]

    def _measure(self, text):
        if text not in self._measure_cache:
            self._measure_cache[text] = sum(pdfmetrics.stringWidth(part, font, self.size) for font, part in self._runs(text))
        return self._measure_cache[text]

    def wrap(self, availWidth, availHeight):
        width = max(1, availWidth)
        if self._fixed_lines is not None:
            self.lines = self._fixed_lines
        elif self._wrap_width != width:
            lines = []
            for paragraph in self.text.split('\n'):
                current = ''
                for word in paragraph.split():
                    proposed = current + (' ' if current else '') + word
                    if self._measure(proposed) <= width:
                        current = proposed
                        continue
                    if current:
                        lines.append(current)
                        current = ''
                    if self._measure(word) <= width:
                        current = word
                    else:
                        for char in word:
                            if current and self._measure(current + char) > width:
                                lines.append(current)
                                current = char
                            else:
                                current += char
                lines.append(current)
            self.lines = lines or ['']
            self._wrap_width = width
        self.width, self.height = width, len(self.lines) * self.leading
        return self.width, self.height

    def split(self, availWidth, availHeight):
        self.wrap(availWidth, availHeight)
        count = int((availHeight + 0.001) // self.leading)
        if count <= 0:
            return []
        if count >= len(self.lines):
            return [self]
        result = []
        for lines in (self.lines[:count], self.lines[count:]):
            part = Text('', size=self.size, bold=self.bold, color=self.color, align=self.align, leading=self.leading, rtl=self.rtl)
            part._fixed_lines = lines
            part._runs_cache = self._runs_cache
            part._measure_cache = self._measure_cache
            result.append(part)
        return result

    def draw(self):
        canvas = self.canv
        canvas.saveState()
        canvas.setFillColor(self.color)
        baseline = self.height - self.leading + self.size * .24
        for line in self.lines:
            runs = self._runs(line)
            width = sum(pdfmetrics.stringWidth(part, font, self.size) for font, part in runs)
            alignment = 'right' if self.rtl and self.align == 'left' else self.align
            x = self.width - width if alignment == 'right' else (self.width - width) / 2 if alignment == 'center' else 0
            for font, part in runs:
                canvas.setFont(font, self.size)
                canvas.drawString(x, baseline, part)
                x += pdfmetrics.stringWidth(part, font, self.size)
            baseline -= self.leading
        canvas.restoreState()


def bilingual(en, ar, *, size=7, bold=False, color=MUTED, align='left'):
    return [Text(en, size=size, bold=bold, color=color, align=align),
            Text(ar, size=size + .5, bold=bold, color=color, align=align, rtl=True)]


def money(value, *, unit=False):
    if value is None:
        return '-'
    number = Decimal(str(value))
    minimum = 2
    decimals = min(9 if unit else 3, max(minimum, -number.normalize().as_tuple().exponent))
    return f'{number:,.{decimals}f}'


def short_date(value):
    if not value:
        return ''
    try:
        from datetime import date
        return date.fromisoformat(str(value)[:10]).strftime('%d/%m/%Y')
    except (ValueError, TypeError):
        return str(value)


def table_style(*extra, padding=6):
    return TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), padding), ('RIGHTPADDING', (0, 0), (-1, -1), padding),
        ('TOPPADDING', (0, 0), (-1, -1), padding), ('BOTTOMPADDING', (0, 0), (-1, -1), padding), *extra])


def render_invoice(data):
    fonts()
    buffer = BytesIO()
    margin, bottom = 13 * mm, 16 * mm
    width = A4[0] - margin * 2
    document = BaseDocTemplate(buffer, pagesize=A4, leftMargin=margin, rightMargin=margin,
        topMargin=14 * mm, bottomMargin=bottom, title=f'Invoice {data.invoice_number}',
        author=COMPANY.name_en, subject='Invoice preview - no verified fiscal issuance data', pageCompression=1)

    def draw_text(canvas, value, x, y, width, **kwargs):
        text = Text(value, **kwargs)
        _, height = text.wrap(width, A4[1])
        text.drawOn(canvas, x, y - height)
        return height

    def marks(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(TEAL)
        canvas.setLineWidth(2.5)
        canvas.line(margin, A4[1] - 10 * mm, A4[0] - margin, A4[1] - 10 * mm)
        if doc.page > 1:
            draw_text(canvas, COMPANY.name_en, margin, A4[1] - 13 * mm, width * .55, size=9, bold=True)
            draw_text(canvas, f'Invoice {data.invoice_number}', margin + width * .55, A4[1] - 13 * mm, width * .45, size=8.5, bold=True, align='right')
            draw_text(canvas, 'INVOICE PREVIEW / معاينة فاتورة', margin, A4[1] - 20 * mm, width, size=7, color=MUTED)
        canvas.restoreState()

    class NumberedCanvas(Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_invoice_pages = []

        def showPage(self):
            self._saved_invoice_pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            count = len(self._saved_invoice_pages)
            for state in self._saved_invoice_pages:
                self.__dict__.update(state)
                self.saveState()
                draw_text(self, 'PREVIEW - NOT A FISCALLY ISSUED TAX DOCUMENT', margin, 10 * mm, width - 75, size=6.3, color=MUTED)
                draw_text(self, f'Page {self._pageNumber} / {count}', A4[0] - margin - 70, 10 * mm, 70, size=6.5, color=MUTED, align='right')
                self.restoreState()
                Canvas.showPage(self)
            Canvas.save(self)

    first = Frame(margin, bottom, width, A4[1] - 14 * mm - bottom, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    subsequent = Frame(margin, bottom, width, A4[1] - 28 * mm - bottom, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    document.addPageTemplates([
        PageTemplate(id='InvoiceFirst', frames=[first], onPage=marks, autoNextPageTemplate='InvoiceContinued'),
        PageTemplate(id='InvoiceContinued', frames=[subsequent], onPage=marks),
    ])

    title = 'CANCELLED INVOICE' if data.status == 'CANCELLED' else 'INVOICE PREVIEW'
    title_ar = 'فاتورة ملغاة' if data.status == 'CANCELLED' else 'معاينة فاتورة'
    header = Table([[[Text(COMPANY.name_en, size=15, color=INK), Text(COMPANY.name_ar, size=11, color=MUTED, rtl=True),
        Text(f'{COMPANY.city_en}, Saudi Arabia | VAT {COMPANY.vat_number}', size=7, color=MUTED)],
        [Text(title, size=17, bold=True, align='right'), Text(title_ar, size=13, color=TEAL, align='right', rtl=True)]]],
        colWidths=[width * .58, width * .42])
    header.setStyle(table_style(padding=0))
    story = [header, Spacer(1, 4 * mm)]
    references = [
        ('Invoice Number', 'رقم الفاتورة', data.invoice_number),
        ('E-Inv Number', 'رقم الفاتورة الإلكترونية', data.e_inv_number or '-'),
        ('Invoice Date', 'تاريخ الفاتورة', data.invoice_date.strftime('%d/%m/%Y') if data.invoice_date else '-'),
        ('Reference No.', 'الرقم المرجعي', data.customer_reference or '-'),
    ]
    reference = Table([[bilingual(en, ar, size=6.5) + [Text(value, size=8, bold=True)] for en, ar, value in references]],
        colWidths=[width * .24, width * .31, width * .20, width * .25])
    reference.setStyle(table_style(('BACKGROUND', (0, 0), (-1, -1), PALE),
        ('BOX', (0, 0), (-1, -1), .6, BORDER), ('INNERGRID', (0, 0), (-1, -1), .3, BORDER), padding=6))
    story += [reference, Spacer(1, 3 * mm)]

    card_width = (width - 10) / 2
    customer = [Text('Customer / بيانات العميل', size=9, color=TEAL, bold=True), Spacer(1, 4),
        *bilingual('Facility Name', 'اسم المنشأة', size=7), Text(data.facility or '-', size=9, bold=True), Spacer(1, 9),
        *bilingual('City', 'المدينة', size=7), Text(data.city or '-', size=9, bold=True)]
    supplier = [Text('Supplier / بيانات المورد', size=9, color=TEAL, bold=True), Spacer(1, 4),
        Text(COMPANY.name_en, size=8.3, bold=True), Text(COMPANY.name_ar, size=9.2, bold=True, rtl=True),
        Text(COMPANY.address_en, size=7.1), Text(COMPANY.address_ar, size=8.1, rtl=True), Spacer(1, 3),
        Text('VAT No. / الرقم الضريبي  ' + COMPANY.vat_number, size=7.3, bold=True),
        Text('City / المدينة  ' + COMPANY.city_en + ' / ' + COMPANY.city_ar, size=7.3)]
    parties = Table([[customer, '', supplier]], colWidths=[card_width, 10, card_width])
    parties.setStyle(table_style(('BOX', (0, 0), (0, 0), .6, BORDER), ('BOX', (2, 0), (2, 0), .6, BORDER),
        ('BACKGROUND', (0, 0), (0, 0), colors.HexColor('#FBFDFD')), padding=7))
    story += [parties, Spacer(1, 3.5 * mm)]
    if data.has_cancellations:
        story += [Text('Cancelled invoice - no active balance.' if data.status == 'CANCELLED' else
            'Current effective invoice quantities and amounts after authorized cancellations/amendments.', size=7.5, color=MUTED), Spacer(1, 3)]
    if data.financial_review:
        story += [Text('Financial review required. Unrecorded net prices and VAT are not inferred; saved effective inclusive values are retained.', size=7.5, color=MUTED), Spacer(1, 3)]
    heading = Table([[Text('INVOICE ITEMS', size=8.5, bold=True, color=DARK_TEAL),
        Text('تفاصيل الأصناف', size=9.5, bold=True, color=DARK_TEAL, align='right', rtl=True)]], colWidths=[width / 2] * 2)
    heading.setStyle(table_style(padding=0))
    story += [heading, Spacer(1, 2 * mm)]
    proportions = [64, 151, 31, 28, 49, 58, 28, 50, 66]
    columns = [width * value / sum(proportions) for value in proportions]
    headers = [('Customer Item Code', 'رمز صنف العميل'), ('Item Description', 'وصف الصنف'),
               ('Qty', 'الكمية'), ('UOM', 'الوحدة'), ('Unit Price', 'سعر الوحدة'),
               ('Excl. VAT', 'قبل الضريبة'), ('VAT %', 'النسبة'), ('VAT Value', 'قيمة الضريبة'),
               ('Total incl. VAT', 'شامل الضريبة')]
    rows = [[bilingual(en, ar, size=6.3, bold=True, color=WHITE, align='right' if index >= 2 else 'left')
             for index, (en, ar) in enumerate(headers)]]
    multiple_pos = len({line.po_number for line in data.lines if line.po_number}) > 1
    for line in data.lines:
        description = [Text(line.description, size=8.0, bold=False)]
        if line.description_ar and line.description_ar != line.description:
            description.append(Text(line.description_ar, size=9, rtl=True))
        if line.item_code:
            description.append(Text('Item Code: ' + line.item_code, size=6.7, color=MUTED))
        if line.po_number and multiple_pos:
            description.append(Text('PO: ' + line.po_number + (' / Line ' + line.line_number if line.line_number else ''), size=6.7, color=MUTED))
        for batch in line.batches:
            details = []
            if batch.replacement:
                details.append(Text('Replacement stock: ' + batch.item_name + (' [' + batch.item_code + ']' if batch.item_code else ''), size=6.7, bold=True, color=TEAL))
            if batch.shared:
                details.append(Text(('Allocated booking pool' if batch.kind == 'ALLOCATED' else 'Shared replacement pool' if batch.replacement else 'Linked original stock pool')
                    + (': ' + batch.source if batch.source else '') + ' (physical pool quantity)', size=6.3, color=MUTED))
            details.append(Text('Batch: ' + (batch.batch or '-') + ' | ' + ('Pool Qty: ' if batch.shared else 'Qty: ') + f'{batch.quantity:,}', size=6.6, color=MUTED))
            dates = ' | '.join(value for value in ('MFG: ' + short_date(batch.mfg_date) if batch.mfg_date else '',
                'EXP: ' + short_date(batch.exp_date) if batch.exp_date else '') if value)
            if dates:
                details.append(Text(dates, size=6.6, color=MUTED))
            # Keep each batch identity/quantity/date group together while the
            # parent invoice item may continue across pages. Financial cells
            # remain on the first fragment of that item only.
            batch_block = Table([[details]], colWidths=[columns[1] - 8], hAlign='LEFT')
            batch_block.setStyle(table_style(padding=0))
            description.append(batch_block)
        rows.append([Text(line.nupco_code or '-', size=6.6, bold=True), description,
            Text(f'{line.quantity:,}', size=7.2, align='right'), Text(line.uom or '-', size=7.1, align='center'),
            Text(money(line.net_unit_price, unit=True), size=7.1, align='right'),
            Text(money(line.net_amount), size=7.1, align='right'),
            Text('-' if line.vat_rate is None else format(line.vat_rate.normalize(), 'f') + '%', size=7.1, align='right'),
            Text(money(line.vat_amount), size=7.1, align='right'), Text(money(line.total_amount), size=7.2, bold=True, align='right')])
    if data.lines:
        item_table = LongTable(rows, colWidths=columns, repeatRows=1, hAlign='LEFT', splitByRow=1, splitInRow=1)
        item_table.setStyle(table_style(('BACKGROUND', (0, 0), (-1, 0), DARK_TEAL),
            ('LINEBELOW', (0, 0), (-1, 0), .5, DARK_TEAL), ('LINEBELOW', (0, 1), (-1, -1), .35, BORDER),
            ('LINEAFTER', (0, 0), (-2, -1), .25, BORDER), ('BOX', (0, 0), (-1, -1), .5, BORDER,
            ), padding=4))
        story.append(item_table)
    else:
        story.append(Text('No active invoice items. / لا توجد أصناف فعالة', size=8, color=MUTED))

    word_blocks = [Text('Amounts in words / المبالغ كتابة', size=9, bold=True, color=TEAL)]
    for index, (en_label, ar_label, value) in enumerate([
        ('Subtotal before VAT', 'الإجمالي قبل الضريبة', data.net_amount),
        ('VAT', 'ضريبة القيمة المضافة', data.vat_amount),
        ('Total including VAT', 'الإجمالي شامل الضريبة', data.total_amount),
    ]):
        english, arabic = amount_in_words(value, data.currency)
        word_blocks.extend([Spacer(1, 4), Text(en_label + ' / ' + ar_label, size=6.8, bold=True, color=MUTED),
            Text(english, size=7.0, bold=index == 2), Text(arabic, size=8.0, bold=index == 2, rtl=True)])
    total_rows = []
    for index, (en, ar, value) in enumerate([
        ('Subtotal', 'الإجمالي قبل الضريبة', data.net_amount),
        ('Total VAT', 'ضريبة القيمة المضافة', data.vat_amount),
        ('Grand Total', 'الإجمالي شامل الضريبة', data.total_amount),
    ]):
        color = WHITE if index == 2 else INK
        total_rows.append([bilingual(en, ar, size=7.1, bold=index == 2, color=color),
            [Text(money(value), size=13 if index == 2 else 10, bold=True, color=color, align='right'),
             Text(data.currency, size=7, color=color, align='right')]])
    totals_width = width * .41
    totals = Table(total_rows, colWidths=[totals_width * .49, totals_width * .51])
    totals.setStyle(table_style(('BOX', (0, 0), (-1, -1), .6, BORDER), ('LINEBELOW', (0, 0), (-1, 1), .4, BORDER),
        ('BACKGROUND', (0, -1), (-1, -1), TEAL), padding=8))
    summary = Table([[word_blocks, '', totals]], colWidths=[width - totals_width - 10, 10, totals_width])
    summary.setStyle(table_style(('BOX', (0, 0), (0, 0), .6, BORDER),
        ('LEFTPADDING', (2, 0), (2, 0), 0), ('RIGHTPADDING', (2, 0), (2, 0), 0),
        ('TOPPADDING', (2, 0), (2, 0), 0), ('BOTTOMPADDING', (2, 0), (2, 0), 0), padding=7))
    closing = [Spacer(1, 3 * mm), summary]

    from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
    created_date = to_business_tz(data.created_at).strftime('%d/%m/%Y') if data.created_at else ''
    signatures = Table([[
        [Text('Received By / المستلم', size=7.5), Spacer(1, 18), Text('___________________________', size=7, color=MUTED), Text('Date / التاريخ     Stamp / الختم', size=6.5, color=MUTED)],
        [Text('Created By / أعدها', size=7.5), Text(data.created_by or '', size=8, bold=True), Spacer(1, 7),
         Text('___________________________', size=7, color=MUTED), Text(('Date / التاريخ  ' + created_date) if created_date else 'Date / التاريخ', size=6.5, color=MUTED), Text('Company Stamp / ختم الشركة', size=6.5, color=MUTED)],
        [Text('Sales Order No. / رقم أمر البيع', size=7), Text(data.sales_order_number or '-', size=9, bold=True),
         *([Text('Customer PO: ' + data.po_number, size=6.7, color=MUTED)] if data.po_number else []),
         Spacer(1, 5), Text('QR / الرمز الإلكتروني', size=7, bold=True, color=TEAL),
         Text('Verified fiscal QR unavailable.\nPreview only.', size=6.5, color=MUTED),
         Text('رمز ضريبي موثق غير متاح. معاينة فقط.', size=7.4, color=MUTED, rtl=True)],
    ]], colWidths=[width * .34, width * .34, width * .32])
    signatures.setStyle(table_style(('LINEABOVE', (0, 0), (-1, 0), .6, BORDER), ('LINEBEFORE', (2, 0), (2, 0), .4, BORDER), padding=5))
    closing += [Spacer(1, 3.5 * mm), signatures]
    closing += [Spacer(1, 3), Text('Notes / ملاحظات', size=7, bold=True, color=MUTED),
              Text(data.notes or '_______________________________', size=7.3), Spacer(1, 4),
              Text('Declaration: ' + COMPANY.declaration_en, size=6.8, color=MUTED),
              Text(COMPANY.declaration_ar, size=7.8, color=MUTED, rtl=True), Spacer(1, 3),
              Text('The external E-Inv reference does not establish fiscal issuance. This read-only preview reflects saved invoice data.', size=6.5, color=MUTED)]
    # Keep the usual compact closing section together, so a final page does not
    # contain only empty signature lines. Very long saved notes remain splittable.
    story.append(KeepTogether(closing))
    document.build(story, canvasmaker=NumberedCanvas)
    return buffer.getvalue()
