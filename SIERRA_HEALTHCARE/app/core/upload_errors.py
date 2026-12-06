"""Lightweight validation workbook, not a persistent failed transaction."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from SIERRA_HEALTHCARE.app.core.excel import configure_report_calculation


def error_workbook_bytes(errors, *, total_error_count=None):
    wb=Workbook();configure_report_calculation(wb);ws=wb.active;ws.title='Validation Errors'
    ws.append(['EXCEL ROW','FIELD','ENTERED VALUE','ERROR','EXPECTED / CORRECT VALUE'])
    errors=list(errors)
    total = len(errors) if total_error_count is None else max(len(errors), int(total_error_count))
    limit=10000
    for err in errors[:limit]:
        row=[err.get('row'),err.get('column') or err.get('field'),err.get('value',''),
             err.get('reason') or err.get('message',''),err.get('expected','')]
        ws.append(row)
        for cell in ws[ws.max_row]:
            if isinstance(cell.value,str):cell.data_type='s'
            cell.alignment=Alignment(vertical='top',wrap_text=True)
    for cell in ws[1]:
        cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='25324B')
    for col,width in zip('ABCDE',(12,25,28,80,40)):ws.column_dimensions[col].width=width
    ws.freeze_panes='A2';ws.auto_filter.ref=ws.dimensions
    info=wb.create_sheet('Summary')
    info.append(['TOTAL VALIDATION ERRORS',total])
    info.append(['ERRORS IN THIS WORKBOOK',min(len(errors),limit)])
    info.append(['STATUS','No business records were imported.'])
    if total>limit:
        info.append(['DISPLAY LIMIT','First 10,000 errors included. Correct these and validate the workbook again.'])
    info.column_dimensions['A'].width=32;info.column_dimensions['B'].width=95
    out=BytesIO();wb.save(out);out.seek(0);return out
