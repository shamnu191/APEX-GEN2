"""Macro-free XLSX transport for Sierra Life's versioned BOM editor."""
import base64
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import re
from zipfile import ZipFile
import zlib

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill, Protection
from openpyxl.utils import get_column_letter as letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from .master_excel import MAX_FILE, MAX_ROWS
from .masters import _decimal
from .uom_conversion import format_qty

MAX_GROUPS = 1000
TITLE = 'Finished Products'
_LIST = 'Selections'
_KEY = 'APEX BOM'
_LIMIT = 32 * 1024 * 1024


def _cipher():
    secret = current_app.secret_key
    if isinstance(secret, str):
        secret = secret.encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b'apex/life/bom/v1\x00' + secret).digest()))


def pack(data):
    return _cipher().encrypt(zlib.compress(json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode())).decode()


def unpack(token):
    if isinstance(token, str) and 0 < len(token) <= MAX_FILE:
        try:
            return json.loads(zlib.decompress(_cipher().decrypt(token.encode())))
        except (InvalidToken, ValueError, zlib.error):
            pass
    raise ValueError('The APEX template identity is missing or invalid. Download a fresh BOM Excel Template.')


def headings(groups):
    cols = ['Item Code', 'Product Name', 'Product Weight', 'UOM']
    for i in range(1, groups + 1):
        cols.extend([f'Raw Material {i}', 'Weight', 'UOM'])
    return cols


def field(index):
    if index < 4:
        return headings(0)[index]
    n, part = divmod(index - 4, 3)
    return f'Raw Material {n+1}' + ('', ' Weight', ' UOM')[part]


def at(row, index, message):
    return f'Row {row}, {letter(index + 1)} ({field(index)}) — {message}'


def is_weight(index):
    return index == 2 or (index >= 5 and index % 3 == 2)


def _text(cell, value):
    # Even a product whose first character is "=" must remain literal text.
    cell.value = value
    cell.data_type = 's'
    cell.number_format = '@'


def _choice(book, name, column, values):
    if not values:
        return None
    for i, value in enumerate(values, 1):
        _text(book[_LIST].cell(i, column), value)
    col = letter(column)
    area = "'%s'!$%s$1:$%s$%d" % (_LIST, col, col, len(values))
    book.defined_names.add(DefinedName(name, attr_text=area))
    rule = DataValidation(type='list', formula1=name, allow_blank=True,
                          showErrorMessage=False, showDropDown=False)
    book[TITLE].add_data_validation(rule)
    return rule


def write_sheet(manifest, rows, materials, units):
    book = Workbook()
    ws = book.active
    ws.title = TITLE
    ws.freeze_panes = 'C2'
    ws.sheet_properties.tabColor = '008776'
    ws.row_dimensions[1].height = 29
    ws.protection.sheet = True
    ws.protection.autoFilter = False
    ws.protection.selectLockedCells = False
    ws.protection.selectUnlockedCells = False
    book.create_sheet(_LIST).sheet_state = 'veryHidden'
    mat_rule = _choice(book, 'LifeMaterials', 1, materials)
    unit_rule = _choice(book, 'LifeUnits', 2, units)
    unlocked = Protection(locked=False)
    labels = headings(manifest['groups'])
    end = len(rows) + 1
    ws.auto_filter.ref = f'A1:{letter(len(labels))}{end}'
    for c, label in enumerate(labels):
        col = letter(c+1)
        dim = ws.column_dimensions[col]
        dim.width = (21, 44, 22, 18)[c] if c < 4 else (43, 20, 18)[(c-4) % 3]
        if c >= 2:
            dim.protection = unlocked
        dim.number_format = 'General' if is_weight(c) else '@'
        h = ws.cell(1, c+1)
        _text(h, label)
        h.font = Font(name='Calibri', size=11, color='FFFFFF', bold=True)
        h.fill = PatternFill('solid', fgColor='153649' if c < 4 else
                             ('007A6C' if ((c-4)//3)%2 == 0 else '24566A'))
        h.alignment = Alignment(vertical='center', indent=1)
        if end > 1 and c >= 3 and not is_weight(c):
            rule = mat_rule if c % 3 == 1 else unit_rule
            if rule is not None:
                rule.add(f'{col}2:{col}{end}')
    precise = {}
    # Explicit unlocked blanks also work in spreadsheet readers that ignore
    # inherited column styles. Keep very wide, sparse templates bounded.
    materialize_blanks = len(labels) * len(rows) <= 180000
    for r, values in enumerate(rows, 2):
        if materialize_blanks:
            for c in range(2, len(labels)):
                if c >= len(values) or not values[c]:
                    blank = ws.cell(r, c+1)
                    blank.protection = unlocked
                    if not is_weight(c):
                        blank.number_format = '@'
        for c, value in enumerate(values):
            if not value:
                continue
            cell = ws.cell(r, c+1)
            if is_weight(c):
                try:
                    number = _decimal(value)
                except ValueError as exc:
                    raise ValueError(at(r, c, str(exc))) from None
                cell.value = number
                # Restore exact decimals when Excel returns their numeric projection.
                if len(number.normalize().as_tuple().digits) > 15:
                    precise[cell.coordinate] = format_qty(number)
            else:
                _text(cell, value)
            if c < 2:
                cell.fill = PatternFill('solid', fgColor='E8F4F3')
                cell.font = Font(name='Calibri', size=11, color='125A55', bold=c == 0)
            else:
                cell.protection = unlocked
    key = book.create_sheet(_KEY)
    key.sheet_state = 'veryHidden'
    token = pack(dict(manifest, precise=precise))
    for offset in range(0, len(token), 20000):
        _text(key.cell(1 + offset // 20000, 1), token[offset:offset+20000])
    out = BytesIO()
    book.save(out)
    if out.tell() > MAX_FILE:
        raise ValueError('This workbook exceeds 8 MB. Narrow the product filters and try again.')
    out.seek(0)
    with ZipFile(out) as archive:
        if sum(m.file_size for m in archive.infolist()) > _LIMIT:
            raise ValueError('This workbook exceeds the expanded file limit. Narrow the product filters.')
    out.seek(0)
    return out


def _check_package(data):
    with ZipFile(BytesIO(data)) as archive:
        files = archive.infolist()
        if (len(files) > 128 or len(set(archive.namelist())) != len(files)
                or sum(m.file_size for m in files) > _LIMIT):
            raise ValueError('Use the generated .xlsx with at most 32 MB of expanded data.')
        for entry in files:
            name = entry.filename.lower()
            if (name.endswith('.bin') or 'vbaproject' in name or name.startswith(
                    ('xl/externallinks/', 'xl/embeddings/', 'xl/activex/', 'xl/macrosheets/'))):
                raise ValueError('Macros and external workbooks are not supported.')
            if name.endswith(('.xml', '.rels')):
                xml = archive.read(entry).replace(b'\x00', b'').lower()
                if (b'<!entity' in xml or b'<!doctype' in xml or b'macroenabled' in xml
                        or re.search(br'targetmode\s*=\s*["\']external', xml)):
                    raise ValueError('Use a macro-free workbook without external links.')


def _value(cell, r, c, precise):
    v = cell.value
    if v is None:
        return ''
    if cell.data_type in ('f', 'e', 'b', 'd') or not isinstance(v, (str, int, float)):
        raise ValueError(at(r, c, 'Use literal values. Formulas, dates and errors are not supported.'))
    if isinstance(v, (int, float)):
        if c < 2:
            raise ValueError(at(r, c, 'Keep the original text identity including leading zeros.'))
        v = Decimal(str(v))
        if not v.is_finite() or abs(v.adjusted()) > 40:
            raise ValueError(at(r, c, 'Invalid number.'))
        old = precise.get(cell.coordinate)
        if old and v in {Decimal(format(Decimal(old), f'.{n}g')) for n in (15, 16, 17)} | {
                Decimal(format(float(old), '.16g')), Decimal(str(float(old)))}:
            return old
        return format_qty(v)
    if len(v) > 1024:
        raise ValueError(at(r, c, 'The cell is too long.'))
    return v if c < 2 else v.strip()


def _read(book):
    if set(book.sheetnames) != {TITLE, _LIST, _KEY}:
        raise ValueError('Use the original BOM workbook with its unmodified sheets.')
    key = book[_KEY]
    key.reset_dimensions()
    parts = []
    for row in key.iter_rows(max_col=1, max_row=MAX_FILE // 20000 + 2, values_only=True):
        if not row[0]:
            break
        parts.append(str(row[0]))
    manifest = unpack(''.join(parts))
    precise = manifest.pop('precise', {})
    headers = headings(manifest['groups'])
    ws = book[TITLE]
    ws.reset_dimensions()
    records = []
    for r, cells in enumerate(ws.iter_rows(), 1):
        if r > MAX_ROWS + 1:
            raise ValueError(f'Use at most {MAX_ROWS:,} product rows per workbook.')
        if len(cells) > 4+3*MAX_GROUPS:
            raise ValueError(f'Row {r} exceeds the material limit.')
        values = [_value(cell, r, c, precise) for c, cell in enumerate(cells)]
        while values and not values[-1]:
            values.pop()
        if r == 1:
            if values != headers:
                raise ValueError('Row 1 must match the template. Use + Add Raw Material in APEX to add complete groups.')
        elif len(values) > len(headers):
            raise ValueError(at(r, len(headers), 'Add the material group in APEX first.'))
        elif r <= len(manifest['products']) + 1:
            records.append(values)
        elif values:
            raise ValueError(at(r, 0, 'Unexpected product. Download the filtered list again.'))
    if len(records) != len(manifest['products']):
        raise ValueError('Product rows are missing. Keep the original rows and leave unused recipes blank.')
    return manifest, records


def read_sheet(file):
    if not file or not file.filename.lower().endswith('.xlsx'):
        raise ValueError('Choose a BOM .xlsx file.')
    data = file.read(MAX_FILE + 1)
    if not data or len(data) > MAX_FILE:
        raise ValueError('Choose a non-empty .xlsx file of at most 8 MB.')
    book = None
    try:
        _check_package(data)
        book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
        return _read(book)
    except ValueError:
        raise
    except Exception:
        raise ValueError('Cannot read this workbook. Use the original macro-free BOM Excel Template.') from None
    finally:
        if book is not None:
            book.close()

