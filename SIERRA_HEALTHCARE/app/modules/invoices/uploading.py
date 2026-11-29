"""Full official Invoice XLSX input contract, independent of report exports.

Values are validated, never substituted for controlled PO-line relationships.
A workbook is bounded to 10MB/10,000 rows; previews expose at most 100 rows.
"""
from __future__ import annotations
from io import BytesIO
from apex_runtime.date_formats import EXCEL_DATE_FORMAT, DATE_INPUT_HELP
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.comments import Comment
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter
from SIERRA_HEALTHCARE.app.core.excel import configure_report_calculation
from SIERRA_HEALTHCARE.app.core.import_identifiers import nupco_identifier
from SIERRA_HEALTHCARE.app.core.upload_contracts import (checked_xlsx, literal, identifier, money, excel_date,
    normalized_header, error_record, MAX_XLSX_BYTES, MAX_XLSX_ROWS, MAX_XLSX_COLUMNS)
from .services import InvoiceValidationError, parse_bool, parse_positive_qty

# Canonical Header inputs + exact Operations line identity + optional validation
# against canonical line pricing/context. Hospital/Store is ONE field in this model.
COLUMNS = (
    ('po_number', 'PO NUMBER', True, 'text'),
    ('line_number', 'PO LINE NUMBER', True, 'text'),
    ('invoice_number', 'INVOICE NUMBER', True, 'text'),
    ('nupco_code', 'NUPCO CODE', True, 'text'),
    ('invoice_qty', 'INVOICE QUANTITY', True, 'quantity'),
    ('invoice_mode', 'INVOICE MODE', False, 'text'),
    ('reconciliation_reason', 'RECONCILIATION REASON', False, 'note'),
    ('receipt', 'RECEIPT', False, 'bool'),
    ('asn_number', 'ASN NUMBER', False, 'text'),
    ('gr_number', 'GR NUMBER', False, 'text'),
    ('sus_number', 'SUS NUMBER', False, 'text'),
    ('value', 'VALUE', False, 'money'),
    ('paid', 'PAID', False, 'bool'),
    ('payment_date', 'PAYMENT DATE', False, 'date'),
    ('remarks', 'REMARKS', False, 'note'),
    ('tender', 'TENDER', False, 'text'),
    ('hospital_store', 'HOSPITAL / NUPCO STORE', False, 'context'),
    ('sales_rep', 'SALES REPRESENTATIVE', False, 'context'),
)
LABELS = {key: label for key, label, _, _ in COLUMNS}
ALIASES = {normalized_header(label): key for key, label, _, _ in COLUMNS}
ALIASES.update({'po':'po_number','po line':'line_number','line':'line_number','line number':'line_number',
                'qty':'invoice_qty','quantity':'invoice_qty','nupco':'nupco_code',
                'asn':'asn_number','gr':'gr_number','sus':'sus_number','invoice value':'value',
                'hospital':'hospital_store','hospital / store':'hospital_store',
                'sales rep':'sales_rep','med rep':'sales_rep'})
# Explicit compatibility for previous Qty headers; canonical JSON keys are unchanged.
ALIASES = {normalized_header(label): key for label, key in ALIASES.items()}
LEGACY_IGNORED = {'item code', 'item name', 'product name', 'product description'}
REQUIRED = {key for key, _, required, _ in COLUMNS if required}
KIND = {key: kind for key, _, _, kind in COLUMNS}
LIMITS = {'po_number':120, 'line_number':80, 'invoice_number':160, 'asn_number':160,
          'gr_number':160, 'sus_number':160, 'tender':180, 'hospital_store':300,
          'sales_rep':200, 'remarks':4000, 'invoice_mode':24, 'reconciliation_reason':2000}


def upload_bytes(upload):
    if upload is None or not str(getattr(upload, 'filename', '')).lower().endswith('.xlsx'):
        raise InvoiceValidationError('Choose an .xlsx Invoice workbook.')
    source = getattr(upload, 'stream', upload)
    try:
        return checked_xlsx(source.read(MAX_XLSX_BYTES + 1))
    except ValueError as exc:
        raise InvoiceValidationError(str(exc)) from exc


def parse_invoice_workbook(data):
    errors = []
    try:
        wb = load_workbook(BytesIO(checked_xlsx(data)), read_only=True, data_only=False, keep_links=False)
    except Exception as exc:
        raise InvoiceValidationError('Unable to read the Invoice workbook: ' + str(exc)[:160]) from exc
    try:
        ws = wb.active
        if (ws.max_column or 0) > MAX_XLSX_COLUMNS or (ws.max_row or 0) > MAX_XLSX_ROWS + 20:
            raise InvoiceValidationError('Upload at most 10,000 data rows and 64 columns per workbook.')
        header_row = None
        mapped = {}
        # Supports plain first-row templates and the existing decorated download.
        for row_no, cells in enumerate(ws.iter_rows(min_row=1, max_row=min(20, ws.max_row or 20)), 1):
            candidate = {}
            header_errors = []
            for index, cell in enumerate(cells):
                norm = normalized_header(cell.value)
                if not norm:
                    continue
                field = ALIASES.get(norm)
                if field:
                    if field in candidate:
                        header_errors.append(error_record(row_no, str(cell.value), cell.value, 'Duplicate/ambiguous column header.'))
                    candidate[field] = index
                elif norm not in LEGACY_IGNORED:
                    header_errors.append(error_record(row_no, str(cell.value), cell.value, 'Unsupported input column. Download the current Invoice template.'))
            if REQUIRED.issubset(candidate):
                header_row, mapped, errors = row_no, candidate, header_errors
                break
        if header_row is None:
            raise InvoiceValidationError('Required headers: PO NUMBER, PO LINE NUMBER, INVOICE NUMBER, NUPCO CODE and INVOICE QUANTITY. Other fields are optional.')
        if errors:
            raise InvoiceValidationError('Invalid workbook headers.', errors=errors)
        rows = []
        for row_no, cells in enumerate(ws.iter_rows(min_row=header_row + 1), header_row + 1):
            if not any(cells[i].value not in (None, '') for i in mapped.values() if i < len(cells)):
                continue
            if len(rows) >= MAX_XLSX_ROWS:
                raise InvoiceValidationError('Upload at most 10,000 data rows per workbook.')
            row = {'excel_row': row_no}
            for field, index in mapped.items():
                if index >= len(cells):
                    continue
                cell = cells[index]
                try:
                    raw = literal(cell, LABELS[field])
                    if raw is None or (isinstance(raw, str) and not raw.strip()):
                        if field in REQUIRED:
                            raise ValueError(f'{LABELS[field]} is required.')
                        row[field] = None
                    elif field == 'nupco_code':
                        row[field] = nupco_identifier(cell)
                    elif KIND[field] == 'quantity':
                        val = identifier(cell, LABELS[field], required=True)
                        qty = parse_positive_qty(val)
                        if qty > 2147483647:
                            raise ValueError('Quantity exceeds the supported whole-number range.')
                        row[field] = qty
                    elif KIND[field] == 'bool':
                        row[field] = parse_bool(raw)
                    elif KIND[field] == 'money':
                        row[field] = str(money(cell, LABELS[field]))
                    elif KIND[field] == 'date':
                        row[field] = excel_date(cell, LABELS[field]).isoformat()
                    elif KIND[field] == 'text':
                        row[field] = identifier(cell, LABELS[field], max_length=LIMITS.get(field, 160), required=field in REQUIRED)
                    else:
                        row[field] = str(raw).strip()
                        if len(row[field]) > LIMITS.get(field, 4000):
                            raise ValueError('Value exceeds the field length limit.')
                except (ValueError, InvoiceValidationError) as exc:
                    errors.append(error_record(row_no, LABELS[field], cell.value, str(exc)))
            rows.append(row)
        if errors:
            raise InvoiceValidationError(f'{len(errors)} validation error(s); nothing was imported.', errors=errors, line_count=len(rows))
        if not rows:
            raise InvoiceValidationError('Invoice workbook contains no data rows.')
        return rows
    finally:
        wb.close()


def invoice_template_bytes():
    wb = Workbook()
    configure_report_calculation(wb)
    ws = wb.active
    ws.title = 'Invoices'
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = 'D2'
    ws.append([label + (' *' if required else '') for _, label, required, _ in COLUMNS])
    for index, (key, label, required, kind) in enumerate(COLUMNS, 1):
        cell = ws.cell(1, index)
        cell.fill = PatternFill('solid', fgColor='25324B')
        cell.font = Font(name='Aptos', size=11, bold=True, color='FFFFFF')
        cell.alignment = Alignment(wrap_text=True, vertical='center')
        comment = 'Required. ' if required else 'Optional; may be left blank. '
        if key == 'invoice_mode': comment += 'NEW increases effective invoiced Quantity; HISTORICAL replaces unmatched opening Quantity. Required explicitly for opening-balance lines. Historical mode requires an active Admin.'
        elif key == 'reconciliation_reason': comment += 'Required (5–2000 characters) for HISTORICAL mode. Never inferred from a date.'
        elif key == 'value': comment += 'Line value, not entire invoice total. Blank is calculated; supplied value must equal the current PO line price including VAT × invoice quantity, at 3 decimals.'
        elif key in {'tender', 'hospital_store', 'sales_rep'}: comment += 'Blank uses the matched Sales Orders line. A supplied value is validated against that same line, never used to change it.'
        elif key == 'payment_date': comment += 'Required when the invoice group is Paid = Yes. ' + DATE_INPUT_HELP
        elif key in {'receipt', 'paid'}: comment += 'Yes/No. Blank inherits an explicit sibling-row value for this invoice; otherwise defaults to No.'
        elif key == 'nupco_code': comment += 'Text identifier. Must match PO + Line and the existing canonical Item Master item. Preserve leading zeros.'
        elif kind == 'text': comment += 'Use Text for identifiers and preserve leading zeros.'
        cell.comment = Comment(comment, 'APEX')
        col = get_column_letter(index)
        ws.column_dimensions[col].width = 32 if kind in {'note','context'} else 23 if kind == 'text' else 18
        ws.column_dimensions[col].number_format = '@' if kind == 'text' else '0.000' if kind == 'money' else EXCEL_DATE_FORMAT if kind == 'date' else 'General'
        # Bound formatting to the starter input rows; validation range has no cells.
        for r in range(2, 102):
            ws.cell(r,index).number_format = ws.column_dimensions[col].number_format
        if key == 'invoice_mode':
            dv=DataValidation(type='list', formula1='"NEW,HISTORICAL"', allow_blank=True)
            dv.showErrorMessage=True; dv.errorStyle='stop'; dv.error='Choose NEW or HISTORICAL.'
            ws.add_data_validation(dv); dv.add(f'{col}2:{col}{MAX_XLSX_ROWS+1}')
        if kind == 'bool':
            dv=DataValidation(type='list', formula1='"Yes,No"', allow_blank=True)
            dv.error='Select Yes or No, or leave blank.'; dv.showErrorMessage=True; dv.errorStyle='stop'
            ws.add_data_validation(dv);dv.add(f'{col}2:{col}{MAX_XLSX_ROWS+1}')
    ws.row_dimensions[1].height = 32
    ws.auto_filter.ref = f'A1:{get_column_letter(len(COLUMNS))}101'
    info=wb.create_sheet('Instructions')
    instructions=[
        ('APEX Invoice Upload — NUPCO only', 'Version 3; existing business columns plus explicit Invoice Mode and Reconciliation Reason.'),
        ('Required', 'PO Number, PO Line Number, Invoice Number, NUPCO Code, Invoice Quantity.'),
        ('Item Code / Item Name', 'Not upload columns, not hidden inputs; read from the matched canonical Item Master.'),
        ('Opening balances', 'For a PO Line with an opening, explicitly enter NEW or HISTORICAL. HISTORICAL requires Admin and an audit reason; it must fit unmatched historical quantity. No invoice date is guessed.'),
        ('Grouping', 'Same Invoice Number produces one Header and multiple Lines. Conflicting explicit Header values reject the file.'),
        ('Optional context', 'Value, Tender, Hospital / NUPCO Store and Sales Representative are checks against the matched PO line; blank values are derived.'),
        ('Payment', 'Paid Yes requires Payment Date. Paid No cannot carry a Payment Date in this workbook.'),
        ('Receipt', 'Invoice Yes/No status, not a Warehouse Receipt identifier. ASN / GR / SUS are existing text references.'),
        ('Quantities', 'Aggregate uploaded quantities per exact Operations line; canonical Remaining is checked under locks at save.'),
        ('Safety', 'No formulas, macros or external workbook links. Use Text for identifiers. ' + DATE_INPUT_HELP),
        ('Limit', '10 MB and 10,000 rows per upload. All-or-nothing import; 50,000+ stored records still use server-side pagination.'),
        ('Legacy workbooks', 'Optional old Item Code/Name columns are ignored; they never identify or override an item.'),
    ]
    for row in instructions: info.append(row)
    info.column_dimensions['A'].width=31;info.column_dimensions['B'].width=92
    for row in info:
        for cell in row: cell.alignment=Alignment(wrap_text=True,vertical='top')
    output=BytesIO();wb.save(output);output.seek(0);return output
