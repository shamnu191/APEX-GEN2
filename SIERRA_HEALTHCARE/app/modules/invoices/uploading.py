"""The approved universal Healthcare Invoice XLSX contract.

The distributed workbook is a byte-for-byte approved asset, not a report export.
Its 20,000 styled entry rows do not count as uploaded data. Only nonempty rows
consume the existing bounded import capacity.
"""
from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from pathlib import Path
import re

from openpyxl import load_workbook
from SIERRA_HEALTHCARE.app.core.upload_contracts import (
    checked_xlsx, literal, identifier, excel_date, normalized_header,
    error_record, MAX_XLSX_COLUMNS,
)
from .services import InvoiceValidationError, parse_positive_qty

# Invoice history uses the same bounded size and row capacity as the Sales PO
# importer. The shared archive/XML expansion safeguards still apply unchanged.
MAX_INVOICE_XLSX_BYTES = 50 * 1024 * 1024
MAX_INVOICE_XLSX_ROWS = 100000

COLUMNS = (
    ('po_number', 'PO Number', True, 'text'),
    ('line_number', 'PO Line', True, 'text'),
    ('invoice_number', 'Invoice Number', True, 'text'),
    ('invoice_qty', 'Invoice Qty', True, 'quantity'),
    ('gr_status', 'GR Received', False, 'gr'),
    ('proforma_number', 'Proforma Number', False, 'text'),
    ('workflow_reference', 'ASN / Marketplace / RGR / Hospital Upload Reference', False, 'text'),
    ('nupco_gr_number', 'NUPCO GR Number', False, 'text'),
    ('nupco_invoice_number', 'NUPCO Invoice Number', False, 'text'),
    ('payment_status', 'Payment Status', False, 'payment'),
    ('payment_date', 'Payment Date', False, 'date'),
    ('invoice_date', 'Invoice Date', False, 'date'),
    ('asn_delivery_date', 'ASN Delivery Date', False, 'date'),
    ('hospital_approval_status', 'Hospital Approval Status', False, 'hospital'),
    ('remarks', 'Remarks', False, 'remark'),
)
LABELS = {key: label for key, label, _, _ in COLUMNS}
ALIASES = {normalized_header(label): key for key, label, _, _ in COLUMNS}
# Existing spelling variants identify the same core fields; obsolete business
# inputs are deliberately rejected instead of silently overriding Sales data.
ALIASES.update({normalized_header(label): key for label, key in (
    ('PO Line Number', 'line_number'), ('Invoice Quantity', 'invoice_qty'),
)})
REQUIRED = {key for key, _, required, _ in COLUMNS if required}
KIND = {key: kind for key, _, _, kind in COLUMNS}
LIMITS = {'po_number': 120, 'line_number': 80, 'invoice_number': 160}
CHOICES = {
    'gr': {'no': 'NO', 'pod': 'POD', 'gr': 'GR'},
    'payment': {'yes': 'PAID', 'no': 'PENDING'},
    'hospital': {'submitted': 'SUBMITTED', 'approved': 'APPROVED', 'rejected': 'REJECTED'},
}


def upload_bytes(upload):
    if upload is None or not str(getattr(upload, 'filename', '')).lower().endswith('.xlsx'):
        raise InvoiceValidationError('Choose an .xlsx Invoice workbook.')
    try:
        return checked_xlsx(getattr(upload, 'stream', upload).read(MAX_INVOICE_XLSX_BYTES + 1),
            max_bytes=MAX_INVOICE_XLSX_BYTES)
    except ValueError as exc:
        raise InvoiceValidationError(str(exc)) from exc


def parse_invoice_workbook(data):
    """Read literals; attach row errors so valid sibling rows still preview.

    Numeric identity provenance is retained for conservative, ambiguity-aware
    canonical resolution. A text identifier such as 00010 stays exactly 00010.
    """
    try:
        wb = load_workbook(BytesIO(checked_xlsx(data, max_bytes=MAX_INVOICE_XLSX_BYTES)),
            read_only=True, data_only=False, keep_links=False)
    except Exception as exc:
        raise InvoiceValidationError('Unable to read the Invoice workbook: ' + str(exc)[:160]) from exc
    try:
        ws = wb['Invoice Upload'] if 'Invoice Upload' in wb.sheetnames else wb.active
        if (ws.max_column or 0) > MAX_XLSX_COLUMNS:
            raise InvoiceValidationError('The Invoice workbook may contain at most 64 columns.')
        # Prevent a malicious dimension from forcing a million-row traversal;
        # the approved sheet itself has 20,001 styled rows.
        if (ws.max_row or 0) > MAX_INVOICE_XLSX_ROWS + 20:
            raise InvoiceValidationError('Remove excess empty rows beyond row 100,020, then upload again.')
        header_row, mapped, header_errors = None, {}, []
        for row_no, cells in enumerate(ws.iter_rows(min_row=1, max_row=min(20, ws.max_row or 20)), 1):
            candidate, issues = {}, []
            for index, cell in enumerate(cells):
                norm = normalized_header(cell.value)
                if not norm:
                    continue
                field = ALIASES.get(norm)
                if field:
                    if field in candidate:
                        issues.append(error_record(row_no, str(cell.value), cell.value, 'Duplicate or ambiguous column header.'))
                    candidate[field] = index
                else:
                    issues.append(error_record(row_no, str(cell.value), cell.value, 'Unsupported input column. Download the current Invoice template with optional Remarks.'))
            if REQUIRED.issubset(candidate) or {'invoice_number', 'remarks'}.issubset(candidate):
                header_row, mapped, header_errors = row_no, candidate, issues
                break
        if header_row is None:
            raise InvoiceValidationError('Required headers: PO Number, PO Line, Invoice Number and Invoice Qty; remarks-only updates may contain Invoice Number and Remarks.')
        if header_errors:
            raise InvoiceValidationError('Invalid workbook headers.', errors=header_errors)
        rows, indices = [], set(mapped.values())
        for row_no, cells in enumerate(ws.iter_rows(min_row=header_row + 1), header_row + 1):
            if not any(cell.value is not None and str(cell.value).strip() for cell in cells):
                continue
            if len(rows) >= MAX_INVOICE_XLSX_ROWS:
                raise InvoiceValidationError(f'Upload at most {MAX_INVOICE_XLSX_ROWS:,} nonempty data rows per workbook.')
            row = {'excel_row': row_no, '_errors': [], '_numeric_identity': [], '_entered_values': {}}
            for index, cell in enumerate(cells):
                if index not in indices and cell.value is not None and str(cell.value).strip():
                    row['_errors'].append(error_record(row_no, 'Workbook', cell.value, 'Data appears in a column without an approved header.'))
            for field, index in mapped.items():
                cell = cells[index] if index < len(cells) else None
                try:
                    raw = literal(cell, LABELS[field]) if cell is not None else None
                    if raw is None or (isinstance(raw, str) and not raw.strip()):
                        if field == 'invoice_number':
                            raise ValueError(f'{LABELS[field]} is required.')
                        continue
                    kind = KIND[field]
                    if kind == 'quantity':
                        value = identifier(cell, LABELS[field], required=True)
                        # Excel can represent an integral quantity as textual 10.0.
                        value = re.sub(r'\.0+$', '', value)
                        qty = parse_positive_qty(value)
                        if qty > 2147483647:
                            raise ValueError('Invoice Qty exceeds the supported whole-number range.')
                        row[field] = qty
                    elif kind == 'remark':
                        # Parse once in the invoice-wide plan, before the preview is paged.
                        row[field] = str(raw).strip()
                    elif kind == 'date':
                        row[field] = excel_date(cell, LABELS[field]).isoformat()
                    elif kind in CHOICES:
                        # Keep the user's actual Yes/No and legacy status text
                        # for preview/audit; canonical codes are separate data.
                        row['_entered_values'][field] = str(raw).strip()
                        value = str(raw).strip().casefold()
                        if value not in CHOICES[kind]:
                            # Only the explicit Historical classification may retain
                            # a readable legacy status outside today's canonical choices.
                            # Formula, length, numeric and date integrity still apply.
                            row[field] = identifier(cell, LABELS[field], max_length=160)
                            choices = ', '.join(CHOICES[kind])
                            error = error_record(row_no, LABELS[field], raw,
                                f'{LABELS[field]} must be {choices}, or blank when not applicable.')
                            error['historical_status'] = True
                            row['_errors'].append(error)
                        else:
                            row[field] = CHOICES[kind][value]
                    else:
                        # Historical parent references can contain many opaque
                        # components. New operational references retain their
                        # established limit in workflow validation.
                        row[field] = identifier(cell, LABELS[field], max_length=LIMITS.get(field, 32767), required=field in REQUIRED)
                        if field in ('po_number', 'line_number'):
                            # A custom 00000 number format recovers a deliberate
                            # displayed identity; ordinary numeric cells do not.
                            padded = re.fullmatch(r'0{2,}', str(getattr(cell, 'number_format', '')).split(';', 1)[0])
                            if isinstance(raw, (int, float, Decimal)) and not isinstance(raw, bool) and not padded:
                                row['_numeric_identity'].append(field)
                            elif isinstance(raw, str) and re.fullmatch(r'(?:0|[1-9][0-9]*)\.0+', raw.strip()):
                                row['_numeric_identity'].append(field)
                except (ValueError, TypeError, InvoiceValidationError) as exc:
                    error = error_record(row_no, LABELS[field], getattr(cell, 'value', ''), str(exc))
                    if field == 'payment_date' and cell is not None and getattr(cell, 'data_type', None) != 'f':
                        error['historical_invalid_paid_date'] = True
                        row['_entered_values'][field] = str(getattr(cell, 'value', ''))
                    row['_errors'].append(error)
            row['_remarks_only'] = not any(row.get(key) not in (None, '') for key in LABELS if key not in ('invoice_number', 'remarks'))
            if not row['_remarks_only']:
                for field in sorted(REQUIRED):
                    if row.get(field) in (None, '') and not any(e.get('column') == LABELS[field] for e in row['_errors']):
                        row['_errors'].append(error_record(row_no, LABELS[field], '', LABELS[field] + ' is required for invoice line updates.'))
            if not row['_errors']:
                row.pop('_errors')
            if not row['_numeric_identity']:
                row.pop('_numeric_identity')
            if not row['_entered_values']:
                row.pop('_entered_values')
            rows.append(row)
        if not rows:
            raise InvoiceValidationError('Invoice workbook contains no data rows.')
        return rows
    finally:
        wb.close()


_INVOICE_TEMPLATE_PATH = (
    Path(__file__).resolve().parent / 'assets' / 'APEX_GEN2_Invoice_Upload_Template_Updated.xlsx'
)


def invoice_template_path() -> Path:
    """Locate the packaged approved workbook independently of the working directory."""
    return _INVOICE_TEMPLATE_PATH


def invoice_template_bytes():
    """Return an independent byte stream for callers that require in-memory content."""
    return BytesIO(invoice_template_path().read_bytes())
