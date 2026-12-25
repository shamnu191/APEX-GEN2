"""Stream the scoped adjustment lines into an Excel report, independent of live balances."""
from contextlib import ExitStack
from csv import reader, writer
from datetime import date
from decimal import Decimal
from tempfile import SpooledTemporaryFile

from flask import abort, send_file
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

COLUMNS = ('Item Code', 'Item Name', 'Batch', 'MFG', 'EXP', 'Old Qty', 'New Qty', 'Location')
COLOURS = {'APPROVED': '087E72', 'PENDING': '855E1C', 'REJECTED': '9E384C'}
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def quantity(value):
    if value is None:
        abort(409, description='Missing stock movement quantities. Check adjustment history.')
    result = format(Decimal(value), 'f')
    return result.rstrip('0').rstrip('.') if '.' in result else result


def cell(ws, index, raw):
    if index in (3, 4):
        output = WriteOnlyCell(ws, date.fromisoformat(raw) if raw else None)
        output.number_format = 'DD-MM-YYYY'
    elif index in (5, 6):
        # These are validated base-ten strings from the ledger. Write a numeric
        # XML cell directly so the server never rounds through a binary float.
        output = WriteOnlyCell(ws, raw)
        output.data_type = 'n'
        digits = len(raw.partition('.')[2])
        output.number_format = '#,##0' + ('.' + '0' * digits if digits else '')
    else:
        output = WriteOnlyCell(ws, raw)
        output.data_type = 's'  # Preserve codes, leading zeroes and formula-like text.
        output.number_format = '@'
    return output


def workbook(rows, labels, *, single, status):
    # One bounded pass through the SQL result. Spool text locally so all column
    # widths are known before the first row of each write-only sheet is emitted.
    with ExitStack() as stack:
        sheets = {}

        def sheet(key):
            if key not in sheets:
                buf = stack.enter_context(SpooledTemporaryFile(max_size=1 << 20, mode='w+',
                                          encoding='utf-8', newline=''))
                sheets[key] = (buf, writer(buf), [len(v)+6 for v in COLUMNS])
            return sheets[key]

        for line in rows:
            state, code, name, batch, mfg, exp, before, after, old, new, location = line
            if state == 'APPROVED':
                before, after = old, new
            values = [code, name, batch, mfg.isoformat() if mfg else '', exp.isoformat() if exp else '',
                      quantity(before), quantity(after), location.display_name]
            _, target, widths = sheet(state)
            target.writerow(values)
            for i, value in enumerate(values):
                padding = 4 + (len(value.partition('.')[0]) // 3 if i in (5, 6) else 0)
                widths[i] = max(widths[i], len(value) + padding)
        if not sheets:
            if single:
                abort(404)
            sheet(status if status in labels else '')
        book = Workbook(write_only=True)
        heading = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
        for key, (buf, _, widths) in sheets.items():
            buf.seek(0)
            fill = PatternFill('solid', fgColor=COLOURS.get(key, '175267'))
            ws = prepare(book, labels.get(key, 'Stock Adjustment'), widths, heading, fill)
            number = 0
            for number, values in enumerate(reader(buf), start=1):
                ws.append([cell(ws, idx, value) for idx, value in enumerate(values)])
            ws.auto_filter.ref = f'A1:H{number+1}'
        output = SpooledTemporaryFile(max_size=2 << 20, mode='w+b')
        try:
            book.save(output)
            output.seek(0)
            return send_file(output, download_name='Stock_Adjustment.xlsx', mimetype=XLSX,
                             as_attachment=True, conditional=False, etag=False)
        except Exception:
            output.close()
            raise


def prepare(book, name, widths, font, fill):
    ws = book.create_sheet(name)
    ws.freeze_panes = 'A2'
    ws.sheet_view.showGridLines = False
    ws.row_dimensions[1].height = 24
    headers = []
    for i, value in enumerate(COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = min(255, widths[i-1])
        title = WriteOnlyCell(ws, value)
        title.font = font
        title.fill = fill
        title.alignment = Alignment(vertical='center')
        headers.append(title)
    ws.append(headers)
    return ws
