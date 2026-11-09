"""Compare in batches; lock canonical Items to serialize absent/present targets."""
from collections import Counter
from decimal import Decimal, InvalidOperation
from io import BytesIO
import re
from zipfile import ZipFile, BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from sqlalchemy import select, insert, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.import_identifiers import nupco_identifier
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from .models import MinimumStockLevel, MinimumStockImport, MinimumStockImportRow

HEADERS = ('Item Code', 'NUPCO Code', 'Item Name', 'Minimum Stock Level')
MAX_ROWS = 100000
MAX_QTY = 9223372036854775807


class StockConflict(ValueError):
    pass


def authorize(actor_id, capability='edit'):
    actor = db.session.get(User, int(actor_id))
    if not actor or not actor.is_active or actor.access_status != 'ACTIVE' or not getattr(module_permissions(actor, 'minimum_stock'), capability):
        raise PermissionError('Minimum Stock Levels access is required.')
    return actor


def quantity(value, *, blank_unchanged=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        return 'UNCHANGED' if blank_unchanged else None
    if isinstance(value, str) and value.strip().upper() == '[CLEAR]':
        return None
    if isinstance(value, bool):
        raise ValueError('Enter zero or a positive whole-number quantity.')
    try:
        # Thousands separators are accepted, but only in correctly grouped input.
        text = str(value).strip()
        if ',' in text:
            if not re.fullmatch(r'\d{1,3}(,\d{3})+', text):
                raise ValueError('Invalid thousands separators.')
            text = text.replace(',', '')
        number = Decimal(text)
        if not number.is_finite() or number < 0 or number != number.to_integral_value() or number > MAX_QTY:
            raise ValueError('Enter zero or a positive whole-number quantity within the supported range.')
        return int(number)
    except (InvalidOperation, TypeError):
        raise ValueError('Enter zero or a positive whole-number quantity.') from None


def _audit(item, old, new, actor_id, import_id=None):
    add_audit_event(module='minimum_stock', action='minimum_stock_updated',
        summary=f'{item.item_code}: Minimum Stock Level updated.', entity_type='item', entity_id=item.id,
        reference=item.item_code, actor_id=actor_id,
        metadata={'item_id': item.id, 'old_minimum': old, 'new_minimum': new, 'import_id': import_id})


def save_single(*, item_id, actor_id, value, expected_version):
    try:
        authorize(actor_id)
        new = quantity(value)
        item = db.session.scalar(select(Item).where(Item.id == item_id).with_for_update())
        if item is None:
            raise ValueError('Item was not found.')
        current = db.session.get(MinimumStockLevel, item_id, populate_existing=True)
        if int(expected_version) != (current.version if current else 0):
            raise StockConflict('The minimum level changed. Reload the item before saving.')
        old = current.quantity if current else None
        if old != new:
            if current:
                current.quantity, current.version = new, current.version + 1
                current.updated_by, current.updated_at = actor_id, utcnow()
            else:
                db.session.add(MinimumStockLevel(item_id=item_id, quantity=new, updated_by=actor_id))
            _audit(item, old, new, actor_id)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


def _code(cell):
    if cell.data_type == 'f':
        raise ValueError('Item Code must be literal text, not a formula.')
    if isinstance(cell.value, str):
        value = cell.value.strip()
    else:
        value = nupco_identifier(cell)
    if not value or len(value) > 100:
        raise ValueError('A valid Item Code is required.')
    return value


def compare_workbook(file, actor_id):
    authorize(actor_id)
    raw = file.read(20 * 1024 * 1024 + 1)
    if len(raw) > 20 * 1024 * 1024:
        raise ValueError('Excel upload is limited to 20 MB.')
    try:
        with ZipFile(BytesIO(raw)) as archive:
            if sum(row.file_size for row in archive.infolist()) > 150 * 1024 * 1024:
                raise ValueError('Expanded workbook exceeds the supported size.')
        wb = load_workbook(BytesIO(raw), read_only=True, data_only=False)
    except (BadZipFile, KeyError, OSError):
        raise ValueError('Upload a valid .xlsx workbook.') from None
    try:
        ws = wb['Minimum Stock Levels'] if 'Minimum Stock Levels' in wb.sheetnames else wb.worksheets[0]
        iterator = ws.iter_rows()
        headings = [str(c.value or '').strip() for c in next(iterator, [])]
        if any(headings.count(name) != 1 for name in HEADERS):
            raise ValueError('Use the template headers: ' + ', '.join(HEADERS))
        indexes = [headings.index(h) for h in HEADERS]
        rows = []
        for number, cells in enumerate(iterator, 2):
            if all(c.value is None for c in cells):
                continue
            if len(rows) >= MAX_ROWS:
                raise ValueError(f'Upload at most {MAX_ROWS:,} item rows.')
            row = dict(row_number=number, item_id=None, item_code='', nupco_code='', item_name='',
                old_quantity=None, new_quantity=None, expected_version=0, result='Invalid', remarks='')
            try:
                a, b, c, d = [cells[i] for i in indexes]
                row.update(item_code=_code(a), nupco_code=nupco_identifier(b), item_name=str(c.value or '')[:300])
                if d.data_type == 'f':
                    raise ValueError('Minimum Stock Level must be a value, not a formula.')
                # Excel cannot preserve arbitrary BIGINT numbers beyond 15 digits.
                if isinstance(d.value, (int, float)) and len(str(int(d.value))) > 15:
                    raise ValueError('Store quantities longer than 15 digits as Text.')
                row['input'] = quantity(d.value, blank_unchanged=True)
                row['result'] = 'Unchanged'
            except (ValueError, TypeError, IndexError, OverflowError) as exc:
                row['remarks'] = str(exc)
            rows.append(row)
    finally:
        wb.close()
    if not rows:
        raise ValueError('The workbook contains no item rows.')
    codes = Counter(row['item_code'] for row in rows if row['item_code'])
    nupcos = Counter(row['nupco_code'] for row in rows if row['nupco_code'])
    canonical = {}
    code_list = list(codes)
    for offset in range(0, len(code_list), 1000):
        for item, target in db.session.execute(select(Item, MinimumStockLevel).outerjoin(
                MinimumStockLevel, MinimumStockLevel.item_id == Item.id).where(Item.item_code.in_(code_list[offset:offset+1000]))):
            canonical[item.item_code] = (item, target)
    for row in rows:
        if row['result'] == 'Invalid':
            continue
        if codes[row['item_code']] > 1 or nupcos[row['nupco_code']] > 1:
            row.update(result='Conflict', remarks='Duplicate item identity in workbook; remove duplicate rows.')
            continue
        match = canonical.get(row['item_code'])
        if match is None:
            row.update(result='Invalid', remarks='Item Code was not found. This import does not create items.')
            continue
        item, target = match
        if item.nupco_code != row['nupco_code']:
            row.update(result='Conflict', remarks='Item Code and NUPCO Code do not identify the same Item Master record.')
            continue
        row.update(item_id=item.id, item_name=item.item_name, old_quantity=target.quantity if target else None,
            expected_version=target.version if target else 0)
        new = row['input']
        row['new_quantity'] = row['old_quantity'] if new == 'UNCHANGED' else new
        row['result'] = 'Unchanged' if row['new_quantity'] == row['old_quantity'] else 'Changed'
        row['remarks'] = 'Blank: no change.' if new == 'UNCHANGED' else ('Clear to Not Set.' if new is None else '')
    counts = dict(Counter(row['result'] for row in rows))
    counts['Total Rows'] = len(rows)
    try:
        preview = MinimumStockImport(actor_id=actor_id, counts=counts)
        db.session.add(preview)
        db.session.flush()
        values = [{k: v for k, v in row.items() if k != 'input'} | {'import_id': preview.id} for row in rows]
        for offset in range(0, len(values), 1000):
            db.session.execute(insert(MinimumStockImportRow), values[offset:offset+1000])
        db.session.commit()
        return preview
    except Exception:
        db.session.rollback()
        raise


def owned_import(import_id, actor_id, *, lock=False):
    authorize(actor_id)
    stmt = select(MinimumStockImport).where(MinimumStockImport.id == import_id, MinimumStockImport.actor_id == actor_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    result = db.session.scalar(stmt)
    if not result:
        raise PermissionError('This preview is unavailable or belongs to another user.')
    return result


def apply_import(import_id, actor_id):
    try:
        preview = owned_import(import_id, actor_id, lock=True)
        if preview.status == 'APPLIED':
            db.session.commit()
            return 0
        if preview.counts.get('Invalid', 0) or preview.counts.get('Conflict', 0):
            raise ValueError('Correct all Invalid and Conflict rows, then upload again. No changes were applied.')
        changed = list(db.session.scalars(select(MinimumStockImportRow).where(
            MinimumStockImportRow.import_id == import_id, MinimumStockImportRow.result == 'Changed').order_by(MinimumStockImportRow.item_id)))
        for offset in range(0, len(changed), 500):
            batch = changed[offset:offset+500]
            ids = [row.item_id for row in batch]
            items = {item.id: item for item in db.session.scalars(select(Item).where(Item.id.in_(ids)).order_by(Item.id).with_for_update())}
            targets = {row.item_id: row for row in db.session.scalars(select(MinimumStockLevel).where(
                MinimumStockLevel.item_id.in_(ids)).execution_options(populate_existing=True))}
            updates = []
            for row in batch:
                item, target = items.get(row.item_id), targets.get(row.item_id)
                if not item or item.item_code != row.item_code or item.nupco_code != row.nupco_code or (
                        target.version if target else 0) != row.expected_version:
                    raise StockConflict(f'{row.item_code} changed after preview. Upload again to compare current values; nothing was applied.')
                updates.append(dict(item_id=item.id, quantity=row.new_quantity, version=row.expected_version + 1,
                    updated_by=actor_id, updated_at=utcnow()))
                _audit(item, row.old_quantity, row.new_quantity, actor_id, import_id)
            if updates:
                stmt = pg_insert(MinimumStockLevel).values(updates)
                db.session.execute(stmt.on_conflict_do_update(index_elements=['item_id'], set_={
                    name: getattr(stmt.excluded, name) for name in ('quantity','version','updated_by','updated_at')}))
        preview.status, preview.applied_at = 'APPLIED', utcnow()
        db.session.commit()
        return len(changed)
    except Exception:
        db.session.rollback()
        raise


def workbook_bytes(headers, rows, sheet='Minimum Stock Levels', instructions=None):
    wb = Workbook(write_only=True)
    ws = wb.create_sheet(sheet)
    ws.freeze_panes = 'A2'
    for i, width in enumerate((24,24,50,24,24,24,24,65), 1):
        from openpyxl.utils import get_column_letter
        ws.column_dimensions[get_column_letter(i)].width = width
    title = []
    for value in headers:
        cell = WriteOnlyCell(ws, value=value)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='233D57')
        title.append(cell)
    ws.append(title)
    for row in rows:
        cells = []
        for value in row:
            cell = WriteOnlyCell(ws, value=str(value) if isinstance(value, int) and value > 999999999999999 else value)
            if isinstance(cell.value, str):
                cell.data_type, cell.number_format = 's', '@'
            cells.append(cell)
        ws.append(cells)
    if instructions:
        info = wb.create_sheet('Instructions')
        info.column_dimensions['A'].width = 110
        for line in instructions:
            info.append([line])
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output
