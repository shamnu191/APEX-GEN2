"""Read-only Celiac stock picking sheet. No reservation or movement callbacks."""
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import LongTable, SimpleDocTemplate, TableStyle

from SIERRA_HEALTHCARE.app.modules.invoices.invoice_pdf_render import Text, fonts


def picking_sheet(reference, warehouse, date, positions):
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, leftMargin=9*mm, rightMargin=9*mm,
                            topMargin=32*mm, bottomMargin=17*mm,
                            title=f'Celiac Holding {reference}', author='Sierra Healthcare')
    teal = colors.HexColor('#16665E')
    ink = colors.HexColor('#173B48')
    names = fonts()

    def page(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(teal)
        canvas.setFont(names['en_bold'], 15)
        canvas.drawString(11*mm, 279*mm, 'Celiac Holding')
        canvas.setFont(names['en_bold'], 10)
        canvas.drawRightString(199*mm, 279*mm, reference)
        label = Text('Warehouse  ' + warehouse, size=9, color=ink)
        _, height = label.wrap(135*mm, 12*mm)
        label.drawOn(canvas, 11*mm, 276*mm-height)
        canvas.setFillColor(ink)
        canvas.setFont(names['en'], 9)
        canvas.drawRightString(199*mm, 271*mm, date)
        canvas.setFont(names['en'], 8)
        canvas.drawString(11*mm, 10*mm, 'Sierra Healthcare   /   Warehouse     ·     Enter the quantity pulled out by hand.')
        canvas.drawRightString(199*mm, 10*mm, f'Page {doc.page}')
        canvas.restoreState()

    headings = ['Item', 'Batch', 'MFG', 'EXP', 'Location', 'Qty', 'Pulled Out Qty']
    rows = [[Text(value, size=8, color=colors.white, bold=True) for value in headings]]
    styles = [('BACKGROUND', (0, 0), (-1, 0), teal),
              ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
              ('GRID', (0, 1), (-1, -1), .4, colors.HexColor('#A4B9C1')),
              ('TOPPADDING', (0, 0), (-1, -1), 6),
              ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
              ('LEFTPADDING', (0, 0), (-1, -1), 4),
              ('RIGHTPADDING', (0, 0), (-1, -1), 4)]
    previous = None
    for index, p in enumerate(positions, 1):
        if p.item_id != previous:
            styles.append(('LINEABOVE', (0, index), (-1, index), 1, teal))
            previous = p.item_id
        rows.append([[Text(p.item_name, size=8.5, bold=True), Text(p.item_code, size=8)],
                     Text(p.batch, size=8), Text(str(p.mfg_date or '—'), size=8),
                     Text(str(p.exp_date or '—'), size=8), Text(p.location, size=8),
                     Text(f'{int(p.quantity):,}', size=8.5, bold=True, align='right'), ''])
    if not positions:
        rows.append([Text('No stock remains on this holding.', size=9)] + [''] * 6)
        styles.append(('SPAN', (0, 1), (-1, 1)))
    table = LongTable(rows, colWidths=[v*mm for v in (44, 22, 19, 19, 37, 17, 29)],
                      repeatRows=1, minRowHeights=[26]+[38]*(len(rows)-1), style=TableStyle(styles))
    doc.build([table], onFirstPage=page, onLaterPages=page)
    output.seek(0)
    return output
