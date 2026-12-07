"""Invoice-specific, row-owned validation export; never writes business records."""
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from SIERRA_HEALTHCARE.app.core.excel import configure_report_calculation


def error_workbook_bytes(errors, *, total_error_count=None):
    errors = list(errors)
    total = len(errors) if total_error_count is None else max(len(errors), int(total_error_count))
    limit = 10000
    columns = (
        ('EXCEL ROW', 'row', 12),
        ('INVOICE NUMBER', 'invoice_number', 22),
        ('PO NUMBER', 'po_number', 22),
        ('PO LINE', 'line_number', 14),
        ('FIELD', 'column', 28),
        ('ENTERED VALUE', 'value', 30),
        ('ACTUAL SAVED SOURCE VALUE', 'saved_source_value', 32),
        ('ERROR', 'reason', 75),
        ('EXPECTED / CORRECT VALUE', 'expected', 45),
        ('CORRECTION GUIDANCE', 'correction_guidance', 65),
        ('ORDERED QTY', 'ordered_qty', 18),
        ('EFFECTIVE ALREADY INVOICED QTY', 'effective_already_invoiced_qty', 24),
        ('AVAILABLE QTY', 'available_qty', 18),
        ('COMBINED PROPOSED QTY', 'combined_proposed_qty', 22),
        ('EXCESS QTY', 'excess_qty', 18),
    )
    workbook = Workbook()
    configure_report_calculation(workbook)
    sheet = workbook.active
    sheet.title = 'Validation Errors'
    sheet.append([label for label, _, _ in columns])
    for error in errors[:limit]:
        values = dict(error)
        values['column'] = error.get('column') or error.get('field') or 'Workbook'
        values['reason'] = error.get('reason') or error.get('message') or ''
        values['correction_guidance'] = error.get('correction_guidance') or error.get('expected') or ''
        row = []
        for _, key, _ in columns:
            value = values.get(key, '')
            if key in {'ordered_qty', 'effective_already_invoiced_qty', 'available_qty', 'combined_proposed_qty', 'excess_qty'} and value not in (None, ''):
                try:
                    number = Decimal(str(value))
                    if number.is_finite():
                        value = int(number) if number == number.to_integral_value() else number
                except Exception:
                    pass
            if isinstance(value, (dict, list, tuple)):
                value = str(value)
            row.append(value)
        sheet.append(row)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = 's'
            cell.alignment = Alignment(vertical='top', wrap_text=True)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='25324B')
        cell.alignment = Alignment(vertical='top', wrap_text=True)
    for index, (_, _, width) in enumerate(columns, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = 'E2'
    sheet.auto_filter.ref = sheet.dimensions
    summary = workbook.create_sheet('Summary')
    for row in (
        ['TOTAL VALIDATION ERRORS', total],
        ['ERRORS IN THIS WORKBOOK', min(len(errors), limit)],
        ['STATUS', 'No business records were imported.'],
        ['QUANTITY CHECK', 'Combined additional quantities are checked against each canonical PO line. Repeated-line warnings alone do not block import.'],
        ['PAYMENT STATUS', 'Entered values retain their Excel representation; payment evidence is evaluated independently for each invoice line.'],
    ):
        summary.append(row)
    if total > limit:
        summary.append(['DISPLAY LIMIT', 'First 10,000 errors included. Correct these and validate the workbook again.'])
    summary.column_dimensions['A'].width = 32
    summary.column_dimensions['B'].width = 100
    for row in summary:
        for cell in row:
            cell.alignment = Alignment(vertical='top', wrap_text=True)
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output
