"""Read-only worksheet preview for the existing Healthcare Create PO wizard."""
from io import BytesIO

from flask import jsonify, send_file
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from sqlalchemy import select

from ...core.upload_contracts import checked_xlsx, identifier, literal
from ...extensions import db
from ..items.models import Item
from ..suppliers.models import Supplier
from .local_routing import is_sierra_supplier

HEADERS = ('Item Code', 'Ordered Qty')
LIMIT = 1000


def template():
    book = Workbook()
    sheet = book.active
    sheet.title = 'Order Lines'
    sheet.append(HEADERS)
    sheet.freeze_panes = 'A2'
    sheet.row_dimensions[1].height = 25
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='086862')
        sheet.column_dimensions[cell.column_letter].width = 32
    sheet.column_dimensions['A'].number_format = '@'
    out = BytesIO()
    book.save(out)
    out.seek(0)
    return send_file(out, as_attachment=True, download_name='Sierra_Life_Order_Lines.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def _read(data):
    checked_xlsx(data,max_bytes=4*1024*1024,max_expanded_bytes=24*1024*1024)
    book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        if len(book.worksheets) != 1:
            raise ValueError('Use one worksheet.')
        sheet = book.worksheets[0]
        sheet.reset_dimensions()
        rows = sheet.iter_rows()
        if tuple(cell.value for cell in next(rows, ())) != HEADERS:
            raise ValueError('Use the template headers Item Code and Ordered Qty.')
        records, errors = {}, []
        for i,row in enumerate(rows,2):
            if i > LIMIT+1:
                raise ValueError(f'Use at most {LIMIT:,} order lines in one workbook.')
            if not any(c.value is not None for c in row):
                continue
            try:
                if len(row) < 2 or any(c.value is not None for c in row[2:]):
                    raise ValueError('Enter only an item code and ordered quantity.')
                code = identifier(row[0], 'Item Code', max_length=100, required=True)
                qty = literal(row[1], 'Ordered Qty')
                if isinstance(qty, int) and qty > 999_999_999_999_999:
                    raise ValueError('Enter long quantities as text to preserve every digit.')
                value = str(qty).strip()
                if not (value.isascii() and value.isdigit() and len(value) <= 19 and 0 < int(value) < 2**63):
                    raise ValueError('Enter a positive whole quantity in pieces.')
                if code in records:
                    raise ValueError(f'Duplicate item code from row {records[code][0]}.')
                records[code] = (i, value)
            except ValueError as error:
                errors.append(f'Row {i} · {error}')
        if not records and not errors:
            raise ValueError('Enter at least one order line.')
        return records, errors
    finally:
        book.close()


def preview(file, supplier_id):
    if not supplier_id or not 0 < supplier_id < 2**63:
        return jsonify(ok=False,message='Select a supplier first.'),400
    supplier = db.session.get(Supplier,supplier_id)
    if not supplier or not supplier.is_active or not is_sierra_supplier(supplier):
        return jsonify(ok=False,message='Select an active Sierra supplier first.'),400
    if not file or not (file.filename or '').lower().endswith('.xlsx'):
        return jsonify(ok=False,message='Choose a .xlsx workbook.'),400
    try:
        rows, errors = _read(file.stream.read(4*1024*1024+1))
    except ValueError as exc:
        return jsonify(ok=False,message=str(exc)[:250]),400
    except Exception:
        return jsonify(ok=False,message='Unable to read this workbook. Use the blank template.'),400
    products = {item.item_code:item for item in db.session.scalars(
        select(Item).where(Item.supplier_id == supplier_id, Item.is_active, Item.item_code.in_(rows)))}
    result = []
    for code,(i,qty) in rows.items():
        item = products.get(code)
        if not item:
            errors.append(f'Row {i} · No active item with this code for the selected supplier.')
            continue
        result.append(dict(id=str(item.id), item_code=code, item_name=item.item_name,
                           nupco_code=item.nupco_code or '', ordered_qty=qty))
    if errors:
        return jsonify(ok=False,message=f'{len(errors)} invalid row(s). Correct the workbook and try again.',
                       errors=errors),422
    return jsonify(ok=True, lines=result)
