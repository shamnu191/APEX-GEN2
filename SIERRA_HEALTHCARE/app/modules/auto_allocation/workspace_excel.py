"""Bounded five-column upload validation against exact authorized Sales PO IDs."""
from __future__ import annotations

from collections import defaultdict
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from openpyxl import Workbook, load_workbook
from sqlalchemy import select, tuple_
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
from .excel_book_io import _identifier, _number, ExcelBookingFileError, _write_text, _decorate, _bytes
from . import workspace_queries as queries, workspace_rules as rules

HEADERS = ('PO Number', 'PO Line', 'Item (Optional)', 'Ordered Qty (Optional)', 'Qty to Allocate')
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 32 * 1024 * 1024


def _display(cell):
    return str(cell.value if cell.value is not None else '')[:500]


def parse(data):
    if not isinstance(data, bytes) or not data or len(data) > MAX_FILE_BYTES:
        raise rules.AllocationError('Upload an XLSX file smaller than 2 MB.')
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 1000 or sum(row.file_size for row in entries) > MAX_UNCOMPRESSED_BYTES:
                raise rules.AllocationError('The expanded workbook is too large.')
            if 'xl/workbook.xml' not in archive.namelist():raise rules.AllocationError('Upload a valid XLSX workbook.')
        workbook = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, OSError, ValueError, KeyError, TypeError):
        raise rules.AllocationError('Upload a readable XLSX workbook using the current template.') from None
    try:
        sheet = workbook.active
        if sheet.max_row and sheet.max_row > rules.MAX_LINES + 1:
            raise rules.AllocationError('The upload may contain at most 20,000 rows. Split the workbook without truncating demand.')
        if sheet.max_column and sheet.max_column > 5:
            raise rules.AllocationError('The upload must contain exactly the five template columns.')
        header = next(sheet.iter_rows(min_row=1, max_row=1, max_col=5))
        if tuple(cell.value for cell in header) != HEADERS or any(cell.data_type == 'f' for cell in header):
            raise rules.AllocationError('Column headers must be exactly: ' + ' | '.join(HEADERS) + '.')
        rows = []
        for number, cells in enumerate(sheet.iter_rows(min_row=2, max_col=5), 2):
            if not any(cell.value is not None and str(cell.value).strip() for cell in cells):continue
            if len(rows) >= rules.MAX_LINES:raise rules.AllocationError('The upload may contain at most 20,000 rows.')
            row = {'row':number, 'po_number':_display(cells[0]), 'line_number':_display(cells[1]),
                   'item_name':_display(cells[2]), 'ordered_qty':_display(cells[3]),
                   'requested_qty':_display(cells[4]), 'remaining_qty':None, 'combined_qty':None,
                   'valid':False, 'error':''}
            errors = []
            for index, field, label in ((0,'po_number','PO Number'),(1,'line_number','PO Line')):
                try:row[field] = _identifier(cells[index], label)
                except ExcelBookingFileError as exc:errors.append(str(exc))
            try:
                if cells[2].data_type == 'f':raise ExcelBookingFileError('Item cannot be an Excel formula.')
                if len(str(cells[2].value or '')) > 500:raise ExcelBookingFileError('Item is too long.')
                row['uploaded_item'] = str(cells[2].value or '').strip()
                row['uploaded_ordered_qty'] = _number(cells[3], 'Ordered Qty', required=False)
                row['requested_qty'] = _number(cells[4], 'Qty to Allocate', required=True)
            except ExcelBookingFileError as exc:errors.append(str(exc))
            row['error'] = ' '.join(errors)
            rows.append(row)
        if not rows:raise rules.AllocationError('The workbook has no allocation rows.')
        return rows
    finally:workbook.close()


def validate(user, data):
    rows = parse(data)
    keys = sorted({(row['po_number'], row['line_number']) for row in rows if not row['error']})
    found = defaultdict(list)
    # One bounded identity lookup per 1,000 unique business keys, never a lookup per row.
    for offset in range(0, len(keys), 1000):
        stmt = apply_operations_scope(select(OperationsOrderLine).join(OperationsOrder,
            OperationsOrder.id == OperationsOrderLine.operations_order_id).where(tuple_(
                OperationsOrder.external_po_number, OperationsOrderLine.line_number).in_(keys[offset:offset + 1000])), user)
        for line in db.session.scalars(stmt.options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item))):
            found[(line.order.external_po_number, line.line_number)].append(line)
    ids = [str(line.id) for group in found.values() for line in group]
    eligible = {row['operations_line_id']:row for row in queries.load_lines(user, line_ids=ids)} if ids else {}
    grouped = defaultdict(list)
    for row in rows:
        if row['error']:continue
        candidates = found.get((row['po_number'], row['line_number']), [])
        if len(candidates) != 1:
            row['error'] = ('PO Number / PO Line is not available in your authorized Sales PO scope.' if not candidates
                            else 'PO Number / PO Line is ambiguous. Correct the Sales PO identity before uploading.')
            continue
        line = candidates[0]; current = eligible.get(str(line.id))
        if current is None:
            row['error'] = 'The actual PO line is closed, excluded, inactive, not a stock product, or has no remaining quantity.'
            continue
        row.update(operations_line_id=str(line.id), po_id=str(line.operations_order_id), item_id=str(line.item_id),
                   item_name=current['item_name'], item_code=current['item_code'], ordered_qty=current['ordered_qty'],
                   remaining_qty=current['open_qty'], schedule_date=current['schedule_date'])
        provided = ' '.join(row.get('uploaded_item', '').split()).casefold()
        actual = {' '.join(str(value or '').split()).casefold() for value in (current['item_name'], current['item_code']) if value}
        if provided and provided not in actual:
            row['error'] = 'Item does not match the actual Item linked to this PO line.'
        elif row.get('uploaded_ordered_qty') is not None and row['uploaded_ordered_qty'] != current['ordered_qty']:
            row['error'] = 'Ordered Qty does not match the actual ordered quantity of this PO line.'
        grouped[str(line.id)].append(row)
    targets = {}
    for line_id, group in grouped.items():
        combined = sum(int(row['requested_qty']) for row in group)
        for row in group:
            row['combined_qty'] = str(combined)
            if combined > int(row['remaining_qty']):
                row['error'] = 'Combined Qty to Allocate for this PO line exceeds its current remaining quantity.'
            row['valid'] = not row['error']
        if all(row['valid'] for row in group):targets[line_id] = str(combined)
    invalid = sum(not row['valid'] for row in rows)
    return {'rows':rows, 'row_count':len(rows), 'valid_count':len(rows) - invalid,
            'invalid_count':invalid, 'line_count':len(grouped), 'valid':not invalid,
            'targets':targets if not invalid else {}, 'headers':list(HEADERS)}


def errors_xlsx(result):
    workbook = Workbook(); sheet = workbook.active; sheet.title = 'Validation Errors'
    columns = ('Excel Row', *HEADERS, 'Actual Item', 'Actual Ordered Qty', 'Current Remaining Qty', 'Combined Qty', 'Validation Error')
    sheet.append(columns)
    for row in result['rows']:
        if row['valid']:continue
        values = (row['row'], row['po_number'], row['line_number'], row.get('uploaded_item', ''),
                  row.get('uploaded_ordered_qty', ''), row['requested_qty'], row.get('item_name', ''),
                  row.get('ordered_qty', ''), row.get('remaining_qty', ''), row.get('combined_qty', ''), row['error'])
        sheet.append([''] * len(values))
        for cell, value in zip(sheet[sheet.max_row], values):_write_text(cell, value)
    _decorate(sheet, (12,25,20,40,23,22,40,23,25,20,80))
    return _bytes(workbook)
