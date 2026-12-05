"""Mode-specific four-column workbook; no client-supplied physical stock IDs."""
from io import BytesIO
from zipfile import ZipFile, BadZipFile
from openpyxl import Workbook, load_workbook
from .excel_book_io import (MAX_ROWS, MAX_ERRORS, MAX_FILE_BYTES, MAX_UNCOMPRESSED_BYTES,
    ExcelBookingFileError, _identifier, _number, _decorate, _bytes)

HEADERS = ('PO Number', 'Line Number', 'Product Name', 'Qty to Allocate')
SHEET = 'Direct Allocation'


def template_bytes():
    wb = Workbook(); ws = wb.active; ws.title = SHEET; ws.append(HEADERS)
    _decorate(ws, (24, 20, 48, 22))
    for row in range(2, MAX_ROWS+2):
        for col in (1, 2, 3): ws.cell(row, col).number_format = '@'
        ws.cell(row, 4).number_format = '#,##0'
    return _bytes(wb)


def read_rows(data):
    if not data or len(data) > MAX_FILE_BYTES:
        raise ExcelBookingFileError('Upload an XLSX file smaller than 2 MB.')
    try:
        with ZipFile(BytesIO(data)) as archive:
            if len(archive.infolist()) > 1000 or sum(i.file_size for i in archive.infolist()) > MAX_UNCOMPRESSED_BYTES:
                raise ExcelBookingFileError('This Excel workbook is too large when expanded.')
        wb = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, OSError, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, ExcelBookingFileError): raise
        raise ExcelBookingFileError('The uploaded file is not a valid readable XLSX workbook.') from None
    try:
        if SHEET not in wb.sheetnames:
            raise ExcelBookingFileError("Expected worksheet 'Direct Allocation'. Download the Direct Entry template.")
        ws = wb[SHEET]
        if ws.max_row is None or ws.max_row > MAX_ROWS+1 or ws.max_column != 4:
            raise ExcelBookingFileError(f'Use exactly four columns and at most {MAX_ROWS:,} rows.')
        if tuple(str(c.value or '').strip() for c in next(ws.iter_rows(max_row=1))) != HEADERS:
            raise ExcelBookingFileError('Use exactly: PO Number, Line Number, Product Name, Qty to Allocate.')
        rows, errors = [], []
        for excel_row,cells in enumerate(ws.iter_rows(min_row=2, max_col=4),2):
            if all(c.value in (None, '') for c in cells): continue
            try:
                po = _identifier(cells[0], 'PO Number') if cells[0].value not in (None, '') else ''
                line = _identifier(cells[1], 'Line Number') if cells[1].value not in (None, '') else ''
                if cells[2].data_type == 'f': raise ExcelBookingFileError('Product Name cannot be a formula.')
                name = str(cells[2].value or '').strip()
                if len(name) > 320 or len(po) > 120 or len(line) > 80:
                    raise ExcelBookingFileError('Product Name or PO/Line reference is too long.')
                qty = _number(cells[3], 'Qty to Allocate', required=True)
                if not name and not (po and line):
                    raise ExcelBookingFileError('Enter Product Name or both PO Number and Line Number.')
                rows.append(dict(excel_row=excel_row, po_number=po, line_number=line, product_name=name, requested_qty=qty))
            except ExcelBookingFileError as exc:
                errors.append(dict(row=excel_row, message=str(exc)))
                if len(errors) >= MAX_ERRORS: break
        if not rows and not errors: raise ExcelBookingFileError('Enter at least one allocation requirement.')
        return rows, errors
    finally: wb.close()
