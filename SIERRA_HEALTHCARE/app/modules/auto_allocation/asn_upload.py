"""Bounded XLSX input for the Healthcare Excel planner. Everything is per request."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
import re
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .asn_plan import MAX_QTY, Demand, Stock, item_key

FILES = {'po': 'PO Requirements', 'stock': 'Available Stock'}
HEADERS = {'po': ('PO', 'Line', 'Item Name', 'Qty', 'Priority'),
           'stock': ('Item Name', 'Batch', 'MFG', 'EXP', 'Qty')}
ALIASES = {'po number': 'PO', 'po line': 'Line', 'line number': 'Line',
           'item': 'Item Name', 'product name': 'Item Name', 'batch number': 'Batch',
           'quantity': 'Qty'}
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 20000


def _present(cell):
    return cell.value is not None and str(cell.value).strip() != ''


def _columns(cells, fields):
    labels = {**ALIASES, **{field.casefold(): field for field in fields}}
    found, titles = {}, {}
    for column, cell in enumerate(cells, 1):
        if not _present(cell):
            continue
        label = ' '.join(str(cell.value).split())
        titles[str(column)] = f'{get_column_letter(column)} · {label[:90]}'
        match = labels.get(label.casefold())
        if match in fields:
            found[match] = str(column) if match not in found else ''
    return titles, found


def _header(book, fields, custom):
    # Prefer the first complete header over any title, cover or instructions sheet.
    best = None
    for sheet in book.worksheets:
        if custom and sheet.title != custom.get('sheet'):
            continue
        sheet.reset_dimensions()
        for row, cells in enumerate(sheet.iter_rows(), 1):
            if row > 1048576:
                break
            if custom and row != custom.get('row'):
                continue
            optional_area = fields == HEADERS['po']
            titles, found = _columns(cells, fields + ('Area',) if optional_area else fields)
            area_index = found.get('Area')
            if not titles:
                continue
            if custom:
                found = custom.get('columns', {})
                if not isinstance(found, dict):
                    found = {}
            data = dict(sheet=sheet.title, row=row, titles=titles, fields=fields, columns=found)
            selected = [str(found.get(f, '')) for f in fields]
            if all(i in titles for i in selected) and len(set(selected)) == len(fields):
                if optional_area and area_index and area_index not in selected:
                    data['area_column'] = int(area_index) - 1
                return sheet, data, [int(i)-1 for i in selected]
            if custom:
                return sheet, data, None
            if 'Area' in fields and len(titles) == 5 and all(selected[:-1]) and not selected[-1]:
                # A five-column template may have zero demand. Check only positive rows.
                return sheet, data, [int(i)-1 for i in selected[:-1]] + [None]
            if len(titles) >= len(fields):
                score = len(found)
                if best is None or score > best[0]:
                    best = (score, sheet, data)
                # A header with custom names can be mapped on screen.
                break
    if best:
        return best[1], best[2], None
    return None, None, None


def _parse(field, cell):
    if cell is None or not _present(cell):
        raise ValueError('Required')
    if cell.data_type in ('f', 'e', 'b'):
        raise ValueError('Use a value without a formula, error or checkbox')
    value = cell.value
    text = str(value).strip()
    if field in ('MFG', 'EXP'):
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if re.fullmatch(r'\d{2}-\d{2}-\d{4}', text):
            try:
                return datetime.strptime(text, '%d-%m-%Y').date()
            except ValueError:
                pass
        raise ValueError('Use an Excel date or DD-MM-YYYY')
    if field in ('Qty', 'Priority'):
        try:
            number = Decimal(text)
        except InvalidOperation:
            number = Decimal('NaN')
        if (len(text) > 64 or not number.is_finite() or number < (1 if field == 'Priority' else 0)
                or number != number.to_integral_value() or number > MAX_QTY or '_' in text):
            raise ValueError('Use a positive whole priority' if field == 'Priority' else 'Use a nonnegative whole quantity')
        return int(number)
    if len(text) > 500:
        raise ValueError('Use at most 500 characters')
    if field != 'Item Name' and isinstance(value, (int, float)):
        if value != int(value) or abs(value) >= 10**15:
            raise ValueError('Enter this identifier as text to retain its exact digits')
        mask = cell.number_format.split(';', 1)[0]
        return str(int(value)).zfill(len(mask) if re.fullmatch('0+', mask) else 0)
    return text


def _read(book, kind, filename, custom, today, errors, mappings, sharing):
    fields = HEADERS[kind] + (('Area',) if sharing and kind == 'po' else ())
    sheet, header, indices = _header(book, fields, custom)
    if sheet is None:
        errors.append([filename, ', '.join(book.sheetnames[:5]), '—', 'Headers',
                       'Include a header row with ' + ', '.join(fields)])
        return []
    title, start = sheet.title, header['row']
    if not indices:
        mappings[kind] = header
        missing = [f for f in fields if not header['columns'].get(f)]
        errors.append([filename, title, start, ', '.join(missing) or 'Headers',
                       'Select a different source column for each field below and allocate again.'])
        return []
    # Retain a supplied Area for reporting even when quotas are disabled.
    # Optional here, so the legacy template and its mapping remain valid.
    if 'area_column' in header:
        fields += ('Area',)
        indices.append(header['area_column'])
    seen, dates, totals, demand = {}, {}, {}, []
    used = 0
    width = max(i for i in indices if i is not None) + 1
    for row, cells in enumerate(sheet.iter_rows(min_row=start+1, max_col=width), start+1):
        if not any(_present(c) for c in cells):
            continue
        used += 1
        if used > MAX_ROWS:
            errors.append([filename, title, row, 'Rows', 'Use at most 20,000 data rows per workbook'])
            break
        values = {}
        for key, i in zip(fields, indices):
            if key == 'Area':
                if values.get('Qty') == 0 or (not sharing and (i >= len(cells) or not _present(cells[i]))):
                    values[key] = ''
                    continue
                if i is None or i >= len(cells) or not _present(cells[i]):
                    errors.append([filename, title, row, key,
                                   'Enter Area for this PO line to share excess stock between areas.'])
                    continue
            try:
                values[key] = _parse(key, cells[i] if i < len(cells) else None)
            except ValueError as exc:
                errors.append([filename, title, row, key, str(exc)])
        if len(values) != len(fields):
            continue
        name, qty = values['Item Name'], values['Qty']
        if kind == 'po':
            if not qty:
                continue
            key = (values['PO'], values['Line'])
            if key in seen:
                errors.append([filename, title, row, 'PO + Line', f'Duplicate of row {seen[key]}'])
                continue
            seen[key] = row
            demand.append(Demand(*key, name, qty, values['Priority'], values.get('Area', '')))
            continue
        batch, mfg, exp = values['Batch'], values['MFG'], values['EXP']
        if mfg > today:
            errors.append([filename, title, row, 'MFG', 'Manufacture date is in the future'])
        if exp <= mfg:
            errors.append([filename, title, row, 'EXP', 'Expiry must be after manufacture'])
        key = (item_key(name), batch)
        signature = (key, mfg, exp, qty)
        if key in dates and dates[key][:2] != (mfg, exp):
            errors.append([filename, title, row, 'MFG / EXP', f'Dates conflict with row {dates[key][2]} for this item and batch'])
            continue
        if signature in seen:
            errors.append([filename, title, row, 'Batch + Qty', f'Duplicate stock row {seen[signature]}. Review and consolidate.'])
            continue
        seen[signature] = row
        dates.setdefault(key, (mfg, exp, row))
        original, total = totals.get(key, (name, 0))
        if total + qty > MAX_QTY:
            errors.append([filename, title, row, 'Qty', 'Combined batch quantity exceeds Excel integer precision'])
        totals[key] = (original, total + qty)
    if not used:
        errors.append([filename, title, start+1, 'Rows', 'Add at least one data row'])
    if kind == 'po':
        return demand
    return [Stock(name, key[1], *dates[key][:2], qty) for key, (name, qty) in totals.items()]


def inputs(files, form, today, *, sharing=False):
    errors, mappings, result = [], {}, {}
    for kind, label in FILES.items():
        upload = files.get(kind)
        filename = f'{label} · {upload.filename[:160]}' if upload and upload.filename else label
        if not upload or not upload.filename.casefold().endswith('.xlsx'):
            errors.append([filename, '—', '—', 'File', 'Select an .xlsx workbook'])
            continue
        data = upload.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            errors.append([filename, '—', '—', 'File', 'Use a workbook no larger than 2 MB'])
            continue
        stream = BytesIO(data)
        try:
            custom = json.loads(form.get(kind + '_mapping', '{}'))
            if not isinstance(custom, dict):
                raise ValueError()
            with ZipFile(stream) as archive:
                parts = archive.infolist()
                if (len(parts) > 1000 or sum(f.file_size for f in parts) > 32*1024*1024
                        or any(f.filename.lower().endswith('vbaproject.bin') or f.flag_bits & 1 for f in parts)):
                    errors.append([filename, '—', '—', 'File', 'Use a standard .xlsx workbook of up to 32 MB unpacked'])
                    continue
            stream.seek(0)
            book = load_workbook(stream, read_only=True, data_only=False, keep_links=False)
            try:
                result[kind] = _read(book, kind, filename, custom, today, errors, mappings, sharing)
            finally:
                book.close()
        except Exception:
            # Malformed OOXML can raise several different XML, ZIP and style exceptions.
            errors.append([filename, '—', '—', 'File', 'Cannot read this workbook. Save it as a valid .xlsx file and retry.'])
        finally:
            stream.close()
    return result, errors, mappings
