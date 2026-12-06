"""Stream the exact saved comparison through the shared APEX Excel exporter."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo
from sqlalchemy import select, func

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.excel import xlsx_multi_sheet_response_bytes
from SIERRA_HEALTHCARE.app.modules.operations.columns import OPERATIONS_COLUMNS
from .models import OpeningImportRow as Stage, SalesPOImportChange as Change
from .rules import OpeningValidationError
from .request_imports import RequestBudget
from .smart_comparison import public_status, LABELS

HEADERS = ['Excel Source Row Number', 'PO Number', 'PO Line Number', 'Item Code', 'NUPCO',
           'Change Type', 'Changed Column', 'Old Value', 'New Value', 'Validation Status', 'Validation Remarks']
COLORS = {'CHANGED': 'FFF0CC', 'NEW': 'DCF3E5', 'UNCHANGED': 'E9EDF3', 'INVALID': 'FCE0E0', 'CONFLICT': 'F9DFCF'}
FIELDS_PER_SHEET = 1_000_000


def safe_text(value):
    if isinstance(value, str) and value.lstrip(' \t\r\n').startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def typed_value(value, kind):
    if value is None:
        return None
    if kind == 'date':
        return date.fromisoformat(value)
    if kind == 'integer':
        number = int(value)
        return number if len(str(abs(number))) <= 15 else str(number)
    if kind == 'decimal':
        number = Decimal(value)
        # Excel has 15 significant decimal digits. Preserve larger exact NUMERIC
        # values as text rather than silently rounding their audit evidence.
        return number if len(number.normalize().as_tuple().digits) <= 15 else format(number, 'f')
    return safe_text(value)


def _issues(row):
    return '\n'.join(f"{e.get('column', 'Validation')}: {e.get('reason', '')}" for e in (row.errors or []))


def _rows(stmt, budget):
    for n, row in enumerate(db.session.execute(stmt.execution_options(yield_per=500))):
        if n % 500 == 0:
            budget.check(database=True)
        yield row


def comparison_workbook(batch):
    if batch.comparison_version != 1 or not batch.compared_at or batch.state not in {'VALID', 'INVALID', 'COMMITTED'}:
        raise OpeningValidationError('Finish the saved comparison before downloading its Changes Excel report.')
    budget = RequestBudget('export', 55)
    budget.check(database=True)
    filters = {'Comparison': batch.reference, 'Version': batch.version, 'File': batch.file_name}
    standard = dict(typed_value_formats=True, filters=filters,
        column_widths={'PO Number': 22, 'PO Line Number': 18, 'Excel Source Row Number': 17,
                       'Old Value': 42, 'New Value': 42, 'Validation Remarks': 65, 'Changed Column': 32,
                       'Change Type': 23, 'Validation Status': 20, 'NUPCO': 24, 'NUPCO Code': 24,
                       'Item Code': 22, 'Product Name': 42, 'Remarks': 48, 'Delivery Type': 32, 'Delivery Location': 38},
        text_columns=['PO Number', 'PO Line Number', 'Item Code', 'NUPCO', 'NUPCO Code',
                      'MOH Code', 'Hospital Code', 'Hospital Internal PO', 'Tender'],
        wrap_columns=['Changed Column', 'Old Value', 'New Value', 'Validation Remarks', 'Remarks', 'Product Name', 'Delivery Type', 'Delivery Location'],
        status_colors={'Validation Status': COLORS, 'Status': COLORS})
    when = batch.compared_at.astimezone(ZoneInfo('Asia/Riyadh')).strftime('%d-%m-%Y %H:%M:%S Asia/Riyadh')
    summary = batch.summary or {}
    summary_rows = [
        ('File Name', safe_text(batch.file_name)), ('Comparison Reference', batch.reference),
        ('Comparison Version', batch.version), ('Comparison Date/Time', when),
        ('Final Status', batch.state), ('Uploaded By User ID', str(batch.created_by)),
        ('File SHA256', batch.file_sha256),
    ]
    for label, key in [('Excel Rows Read', 'total_rows'), ('Existing Lines Matched', 'existing_lines'),
                       ('Lines With Changes', 'changed_lines'), ('New Lines', 'new_lines'),
                       ('Unchanged Lines', 'unchanged_lines'), ('Invalid Lines', 'invalid_rows'),
                       ('Conflict Lines', 'conflict_rows')]:
        summary_rows.append((label, int(summary.get(key, 0))))
    if summary.get('patch_version', 1) >= 2:
        summary_rows.extend([
            ('Identification Headers', 'PO Number, Line Number'),
            ('Update Columns Detected', safe_text(', '.join(summary.get('update_columns', [])) or 'None — identification check only')),
            ('Reference Columns', safe_text(', '.join(summary.get('reference_columns', [])) or 'None')),
            ('Header Issues', len(summary.get('header_errors', []))),
            ('Partial Update Rules', 'Absent columns and blank optional cells mean no change. Zero is a submitted value. Invoiced Qty is an absolute effective target; Remaining is an optional historical correction. Ordered Qty is unchanged unless QTY is explicitly supplied.'),
        ])
    if batch.committed_at:
        summary_rows.extend([('Confirmation Date/Time', batch.committed_at.astimezone(ZoneInfo('Asia/Riyadh')).strftime('%d-%m-%Y %H:%M:%S Asia/Riyadh')),
                             ('Confirmed By User ID', str(batch.committed_by))])
    summary_rows.append(('Optional blanks', 'Blank optional cells preserve existing values. [CLEAR] deliberately clears a supported optional field.'))
    summary_rows.append(('Precision', 'Exact numeric values exceeding Excel 15-digit precision are preserved as text.'))
    sheets = [dict(name='Summary', headers=['Property', 'Value'], rows=summary_rows,
                   **{**standard, 'column_widths': {'Property': 32, 'Value': 90}, 'wrap_columns': ['Value'], 'text_columns': ['Value']})]
    count = int(db.session.execute(select(func.count(Change.id)).where(Change.batch_id == batch.id)).scalar_one())

    def changed_rows(offset, limit):
        stmt = (select(Change, Stage).join(Stage, Stage.id == Change.stage_row_id)
                .where(Change.batch_id == batch.id).order_by(Stage.excel_row, Change.id).offset(offset).limit(limit))
        for change, row in _rows(stmt, budget):
            yield [row.excel_row, safe_text(row.po_number), safe_text(row.line_number),
                   safe_text((row.payload or {}).get('item_code')), safe_text(row.nupco_code), change.change_type,
                   change.column_label, typed_value(change.old_value, change.value_type), typed_value(change.new_value, change.value_type),
                   public_status(row), safe_text(_issues(row))]
    for part in range(max(1, (count + FIELDS_PER_SHEET - 1) // FIELDS_PER_SHEET)):
        sheets.append(dict(name='Changes' if part == 0 else f'Changes {part + 1}', headers=HEADERS,
                           rows=changed_rows(part * FIELDS_PER_SHEET, FIELDS_PER_SHEET), **standard))

    from SIERRA_HEALTHCARE.app.modules.operations.importing import operations_template_columns
    new_keys = list(dict.fromkeys(['item_code', 'product_description', 'doe_qty', 'doe_unit_price_difference', 'doe_value'] + [c.key for c in operations_template_columns()]))
    # Keep one copy of identifiers and include real canonical Item metadata even
    # though those values are derived rather than independently editable.
    new_keys = [key for key in new_keys if key not in {'po_number', 'line_number', 'nupco_code'}]
    new_headers = ['Excel Source Row Number', 'PO Number', 'PO Line Number', 'NUPCO'] + [LABELS[k] for k in new_keys] + ['Validation Status', 'Validation Remarks']

    def new_rows():
        for (row,) in _rows(select(Stage).where(Stage.batch_id == batch.id, Stage.action == 'NEW_LINE').order_by(Stage.excel_row), budget):
            values = []
            payload = row.payload or {}
            for key in new_keys:
                value = row.po_qty if key == 'quantity' else row.imported_remaining_qty if key == 'remaining' else payload.get(key)
                if key in {'price_wo_vat', 'price_w_vat', 'adjustment_value', 'entry_value', 'vat_amount', 'doe_unit_price_difference', 'doe_value'} and value is not None:
                    value = typed_value(str(value), 'decimal')
                elif key == 'schedule_date' and value:
                    value = typed_value(value, 'date')
                values.append(safe_text(value))
            yield [row.excel_row, safe_text(row.po_number), safe_text(row.line_number), safe_text(row.nupco_code), *values, public_status(row), safe_text(_issues(row))]
    sheets.append(dict(name='New Lines', headers=new_headers, rows=new_rows(), **standard))

    def issue_rows():
        for (row,) in _rows(select(Stage).where(Stage.batch_id == batch.id, Stage.status.in_(['INVALID', 'CONFLICT'])).order_by(Stage.excel_row), budget):
            for issue in row.errors or [{'column': 'Validation', 'reason': 'Invalid or conflicting row.'}]:
                yield [issue.get('row', row.excel_row), safe_text(row.po_number), safe_text(row.line_number),
                       safe_text((row.payload or {}).get('item_code')), safe_text(row.nupco_code), public_status(row),
                       safe_text(issue.get('column')), None, safe_text(issue.get('value')), public_status(row), safe_text(issue.get('reason'))]
    sheets.append(dict(name='Validation Issues', headers=HEADERS, rows=issue_rows(), **standard))

    def unchanged_rows():
        for (row,) in _rows(select(Stage).where(Stage.batch_id == batch.id, Stage.status == 'UNCHANGED').order_by(Stage.excel_row), budget):
            yield [row.excel_row, safe_text(row.po_number), safe_text(row.line_number), safe_text((row.payload or {}).get('item_code')), safe_text(row.nupco_code), 'UNCHANGED']
    sheets.append(dict(name='Unchanged Lines', headers=['Excel Source Row Number', 'PO Number', 'PO Line Number', 'Item Code', 'NUPCO', 'Status'],
                       rows=unchanged_rows(), **standard))
    result = xlsx_multi_sheet_response_bytes(sheets, report_name='Sales PO Changes',
                                            generated_date=batch.compared_at.astimezone(ZoneInfo('Asia/Riyadh')).date())
    budget.check()
    return result
