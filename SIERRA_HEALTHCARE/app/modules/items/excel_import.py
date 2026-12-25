"""Compare Item Master workbooks by permanent identity before authorizing a write."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import hmac
import json
import re
from zipfile import ZipFile

from flask import current_app, has_request_context
from flask_login import current_user
from openpyxl import load_workbook
from sqlalchemy import BigInteger, Text, any_, bindparam, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import IntegrityError, OperationalError

from apex_runtime.product_supplier import matches_catalog
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, is_delivery_cost_label
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import reserve_serial_references
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.suppliers.services import supplier_identity_key
from . import excel_units as units, attributes
from sqlalchemy.orm import selectinload
from .models import Item
from .services import (ImportPreview, ImportRow, ItemValidationError, _cell_text, _factory_unit,
                       _friendly_integrity_error, _require_factory_editor, normalize_item_values)

LABELS = {'item_ref': 'Item ID', 'item_code': 'Item Code', 'nupco_shared_code':'NUPCO Code','nupco_code': 'NUPCO Trade Code', **attributes.LABELS,
          'item_name': 'Item Name', 'supplier_id': 'Supplier', 'item_type_id': 'Item Type',
          'stock_uom': 'Stock UOM', 'factory_order_uom': 'Factory Order UOM', 'is_active': 'Status'}
_KEYS = {label.casefold(): key for key, label in LABELS.items()}
_KEYS.update({'uom':'stock_uom','item reference':'item_ref','item ref':'item_ref','supplier name': 'supplier_id', 'item_ref': 'item_ref'})
_READ_ONLY = {'supplier email (current)', 'created date (asia/riyadh)', 'updated date (asia/riyadh)'}
_IDENTIFIERS = ('item_ref', 'item_code', 'nupco_code')
_PACK = {'XCT': 'Carton', 'XPK': 'Pack', 'XBX': 'Box', 'H87': 'PCS'}


def _cell(cell, key):
    if cell.data_type == 'f':
        raise ValueError('Paste the value instead of a formula.')
    if cell.data_type in ('b', 'e', 'd'):
        raise ValueError('Enter a text value or code.')
    value = cell.value
    if key in (*_IDENTIFIERS,"nupco_shared_code","barcode","sfda") and isinstance(value, (float, int)):
        if not 0 <= value < 10**15 or int(value) != value:
            raise ValueError('Enter the exact identifier as text to preserve all digits.')
        fmt = (cell.number_format or '').split(';')[0]
        if re.fullmatch('0{1,100}', fmt):
            return str(int(value)).zfill(len(fmt))
        if fmt.lower() not in ('', 'general', '@', '#,##0'):
            raise ValueError('Use text or a whole number with a simple zero format.')
    value = _cell_text(value)
    if len(value) > 1000 or '\x00' in value:
        raise ValueError('Invalid value or too many characters.')
    return value


class HeaderChoice(ItemValidationError):
    def __init__(self, rows):
        self.rows=rows
        super().__init__('Choose the meaning of NUPCO Code for this workbook.')


def read_workbook(path, *, meaning=None):
    """Read either upload layout, a partial update sheet or a full APEX export."""
    wb = None
    try:
        with ZipFile(path) as source:
            parts = source.infolist()
            if (len(parts) > 512 or sum(p.file_size for p in parts) > 96 * 1024 * 1024 or
                    any(p.filename.lower().endswith('.bin') for p in parts)):
                raise ItemValidationError('Choose a macro-free .xlsx workbook under 96 MB expanded.')
            for part in parts:
                if part.filename.lower().endswith('.xml'):
                    chunk = source.read(part).replace(b'\0', b'').lower()
                    if b'<!entity' in chunk or b'<!doctype' in chunk:
                        raise ItemValidationError('Invalid workbook content.')
        wb = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        ws = wb.active
        ws.reset_dimensions()
        columns = None
        rows = []
        for number, cells in enumerate(ws.iter_rows(), 1):
            if number > 50015:
                raise ItemValidationError('Split the file into sheets of at most 50,000 rows.')
            if columns is None:
                labels = [' '.join(_cell_text(c.value).casefold().split()) for c in cells]
                if not any(_KEYS.get(s) in (*_IDENTIFIERS,'nupco_shared_code') for s in labels):
                    if number >= 15:
                        break
                    continue
                lone = 'nupco code' in labels and 'nupco trade code' not in labels
                legacy = (ws.title=='Items' and (
                    (set(('_SUPPLIERS','_ITEM_TYPES')).issubset(wb.sheetnames) and
                     labels[:5]==['item code','nupco code','item name','supplier','item type']) or
                    (labels[:4]==['item id','item code','nupco code','item name'] and _READ_ONLY.issubset(labels))))
                modern = str(wb.properties.identifier or '').startswith('APEX-ITEMS-0373')
                ambiguous = lone and not legacy and not modern and meaning not in ('shared','trade')
                columns = {}
                for pos, label in enumerate(labels):
                    if not label or label in _READ_ONLY:
                        continue
                    key = _KEYS.get(label)
                    if lone and label=='nupco code' and (legacy or meaning=='trade'):
                        key='nupco_code' 
                    if key is None:
                        raise ItemValidationError(f'Row {number} — Unsupported column "{label[:80]}".')
                    if key in columns.values():
                        raise ItemValidationError(f'Row {number} — {LABELS[key]} appears more than once.')
                    columns[pos] = key
                ignored = {i for i, s in enumerate(labels) if s in _READ_ONLY}
                continue
            raw = dict.fromkeys(LABELS, '')
            problems = []
            for pos, cell in enumerate(cells):
                if cell.value is None or pos in ignored:
                    continue
                key = columns.get(pos)
                if not key:
                    if _cell_text(cell.value):
                        problems.append(f'Column {cell.column_letter} — Add a supported header.')
                    continue
                try:
                    raw[key] = _cell(cell, key)
                except ValueError as exc:
                    problems.append(f'{LABELS[key]} — {exc}')
            if any(raw.values()) or problems:
                rows.append(dict(raw, excel_row=number, problems=problems))
        if columns is None:
            raise ItemValidationError('Include an Item ID, Item Code or NUPCO Trade Code column.')
        if not rows:
            raise ItemValidationError('The workbook has no item rows.')
        if ambiguous:
            raise HeaderChoice(rows)
        return rows
    except ItemValidationError:
        raise
    except Exception:
        raise ItemValidationError('Unable to read the workbook. Save a valid .xlsx file and try again.') from None
    finally:
        if wb is not None:
            wb.close()


def _load_items(rows, lock):
    # Bound IN lists for PostgreSQL and lock permanent IDs in one order.
    identifiers = {k: sorted({r[k] for r in rows if r[k]}) for k in _IDENTIFIERS}
    ids = {int(ref) for ref in identifiers['item_ref']
           if ref.isascii() and ref.isdigit() and len(ref)<=19 and 0<int(ref)<2**63}
    for start in range(0, max(map(len, identifiers.values())), 6000):
        ids.update(db.session.scalars(select(Item.id).where(or_(*[
            getattr(Item, k).in_(v[start:start+6000]) for k, v in identifiers.items()]))))
    ordered = sorted(ids)
    items = {}
    for start in range(0, len(ordered), 6000):
        stmt = select(Item).options(selectinload(Item.item_type_master)).where(Item.id.in_(ordered[start:start+6000])).order_by(Item.id)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        items.update({item.id: item for item in db.session.scalars(stmt)})
    return items


class Catalog:
    def __init__(self, rows, actor_id, lock):
        if actor_id is None and has_request_context() and current_user.is_authenticated:
            actor_id = current_user.id
        self.actor_id = actor_id
        actor = db.session.get(User, actor_id) if actor_id else None
        self.actor = actor
        self.cost_access = bool(actor and delivery_cost_allowed(actor))
        self.items = _load_items(rows, lock)
        self.by_key = {k: {getattr(x, k): x for x in self.items.values()} for k in _IDENTIFIERS}
        supplier_keys = {supplier_identity_key(r['supplier_id']) for r in rows if r['supplier_id']}
        supplier_ids = {i.supplier_id for i in self.items.values()}
        # Keep large workbooks below the PostgreSQL bind parameter limit.
        supplier_query = select(Supplier).where(or_(
            Supplier.id == any_(bindparam('item_supplier_ids', sorted(supplier_ids), type_=ARRAY(BigInteger))),
            Supplier.identity_key == any_(bindparam('item_supplier_keys', sorted(supplier_keys), type_=ARRAY(Text)))
        )).order_by(Supplier.id)
        types = select(ItemType).order_by(ItemType.id)
        if lock:
            supplier_query = supplier_query.with_for_update(read=True).execution_options(populate_existing=True)
            types = types.with_for_update(read=True).execution_options(populate_existing=True)
        self.suppliers = {s.id: s for s in db.session.scalars(supplier_query)}
        self.supplier_by_name = {s.identity_key: s for s in self.suppliers.values()}
        self.types = {k.id: k for k in db.session.scalars(types)}
        self.type_by_name = defaultdict(set)
        for kind in self.types.values():
            for label in (kind.code, f'{kind.code} — {kind.name}', f'{kind.code} - {kind.name}', kind.name):
                self.type_by_name[label.casefold()].add(kind.id)
        self.by_type_code = {k.code.casefold(): k for k in self.types.values()}
        self.custom = dict(db.session.execute(text('SELECT code, name FROM stock_custom_units')).all())

    def identify(self, raw, problems):
        matches = {k: self.by_key[k].get(raw[k]) for k in _IDENTIFIERS if raw[k]}
        ref = raw['item_ref']
        if ref.isascii() and ref.isdigit() and len(ref)<=19:
            by_id = self.items.get(int(ref))
            if matches.get('item_ref') and by_id and matches['item_ref'].id!=by_id.id:
                problems.append('Ambiguous Item ID. Use the permanent Item Master reference.')
                return None
            matches['item_ref'] = matches.get('item_ref') or by_id
        if not matches:
            problems.append('Supply an Item ID, Item Code or NUPCO Trade Code. A shared NUPCO Code cannot identify a record for updates.')
            return None
        if raw['item_ref'] and not matches['item_ref']:
            problems.append('Item ID — No existing item has this reference. Check the exported Item ID.')
            return None
        if any(i and is_delivery_cost_label(i.item_name) and not self.cost_access for i in matches.values()):
            problems.append('Item ID / codes — This item is unavailable to your account.')
            return None
        owners = {x.id for x in matches.values() if x}
        if len(owners) > 1:
            if raw['item_ref']:
                for k, item in matches.items():
                    if item and item.id != matches['item_ref'].id:
                        problems.append(f'{LABELS[k]} — Already belongs to another item.')
            else:
                problems.append('Item Code and NUPCO Trade Code belong to different items.')
            return None
        return self.items[next(iter(owners))] if owners else None

    def resolve_fields(self, raw, item, errors):
        parent = self.suppliers.get(item.supplier_id) if item else None
        supplier = self.supplier_by_name.get(supplier_identity_key(raw['supplier_id'])) if raw['supplier_id'] else parent
        if not supplier or (not supplier.is_active and supplier != parent):
            errors.append('Supplier — Select an active Supplier Master record.')
        old_type = self.types.get(item.item_type_id) if item else None
        kind = old_type
        if raw['item_type_id']:
            key = raw['item_type_id'].casefold()
            ids = self.type_by_name.get(key, set())
            kind = self.by_type_code.get(key) or (self.types[next(iter(ids))] if len(ids) == 1 else None)
        if (not kind and raw["item_type_id"]) or (kind and not kind.is_active and kind != old_type):
            errors.append('Item Type — Choose an active Item Type code or its unique display name.')
        values = {k: raw[k] or (getattr(item, k) if item else '') for k in ('item_code', 'nupco_code', 'item_name')}
        try:
            values.update(normalize_item_values(**values,allow_blank=True,current=item))
            values.update({k:getattr(item,k) if item else None for k in attributes.LABELS})
            values.update(attributes.normalize({k:raw[k] for k in attributes.LABELS if raw.get(k)}))
        except ItemValidationError as exc:
            errors.append(str(exc))
        if is_delivery_cost_label(values['item_name']) and not self.cost_access:
            errors.append('Item Name — This item is unavailable to your account.')
        values['supplier_id'] = supplier.id if supplier else None
        values['item_type_id'] = kind.id if kind else None
        status = raw['is_active'].casefold()
        if status and status not in ('active', 'inactive'):
            errors.append('Status — Use Active or Inactive.')
        values['is_active'] = status == 'active' if status else item.is_active if item else True
        if not item and status == 'inactive':
            errors.append('Status — A new item starts active.')
        stock = item.stock_uom if item else (None if kind and kind.raw_material else 'H87')
        confirmed = item.stock_confirmed if item else False
        if raw['stock_uom']:
            try:
                code = units.resolve_stock(raw['stock_uom'], self.custom)
                if not item or code != stock:
                    stock, confirmed = code, True
            except ValueError as exc:
                errors.append(f'Stock UOM — “{raw["stock_uom"][:75]}”. {exc}')
        values.update(stock_uom=stock, stock_confirmed=confirmed)
        try:
            attributes.validate(values,kind,item)
        except ItemValidationError as exc:
            errors.append(str(exc))
        factory = item.factory_order_uom if item else 'H87'
        if raw['factory_order_uom']:
            requested = raw['factory_order_uom'].upper()
            if _PACK.get(factory, '').upper() != requested and requested != factory:
                try:
                    factory = _factory_unit(requested, supplier, values['item_name'])
                    if item and supplier and not matches_catalog(supplier.name):
                        raise ItemValidationError('Only Sierra Life catalog products support Order UOM amendments.')
                except ItemValidationError as exc:
                    errors.append(f'Factory Order UOM — {exc}')
        values['factory_order_uom'] = factory
        return values

    def display(self, key, value):
        if value is None:
            return 'Unassigned'
        if key == 'item_type_id':
            return self.types[value].code
        if key == 'supplier_id':
            return self.suppliers[value].name
        if key == 'is_active':
            return 'Active' if value else 'Inactive'
        if key == 'factory_order_uom':
            return _PACK.get(value, value)
        if key == 'stock_uom':
            return units.display(value, self.custom)
        return attributes.show(value)


@dataclass
class Plan:
    raw: dict
    item: Item | None
    values: dict
    errors: list
    usage: dict | None = None
    review: bool = False
    notice: str = ''

    def describe(self, context):
        item, raw, values = self.item, self.raw, self.values
        changes = []
        if item:
            for key in LABELS:
                if key in values and getattr(item, key) != values[key]:
                    changes.append(dict(field=LABELS[key], old=context.display(key, getattr(item, key)),
                                        new=context.display(key, values[key])))
        action = 'error' if self.errors else 'new' if not item else 'updated' if changes else 'unchanged'
        shown = {k: context.display(k, values[k]) if values.get(k) is not None else raw[k] for k in LABELS}
        # Bind confirmation to the source, permanent item, reviewed targets, user
        # and the original database version, including changes outside the sheet.
        stamp = None
        if item:
            stamp = [item.id, item.item_ref, item.updated_at, item.stock_confirmed,
                     {k: getattr(item, k) for k in values}]
        digest = json.dumps([context.actor_id, raw, stamp, action, values, changes, self.usage, self.review,
                             self.notice, shown], sort_keys=True, default=str, ensure_ascii=False).encode()
        secret = current_app.secret_key
        snapshot = hmac.new(secret.encode() if isinstance(secret, str) else secret, digest, sha256).hexdigest()
        return ImportRow(excel_row=raw['excel_row'], item_ref=item.item_ref if item else raw['item_ref'],
            item_code=shown['item_code'], nupco_code=shown['nupco_code'], item_name=shown['item_name'],
            item_type=shown['item_type_id'], supplier_name=shown['supplier_id'],
            stock_uom=values.get('stock_uom') or '', factory_order_uom=shown['factory_order_uom'],
            active_display=shown['is_active'], stock_display=shown['stock_uom'] or 'Unassigned',
            extra={k:shown[k] for k in attributes.LABELS},
            missing=attributes.missing(values,bool(context.types.get(values.get('item_type_id')) and
                context.types[values['item_type_id']].raw_material)) if values and item else [],
            status=action, errors=tuple(dict.fromkeys(self.errors)), changes=changes, submitted=raw,
            review=self.review, notice=self.notice, snapshot=snapshot)



def compare(rows, *, actor_id=None, lock=False):
    context = Catalog(rows, actor_id, lock)
    plans, grouped = [], defaultdict(list)
    for row in rows:
        problems = list(row['problems'])
        item = context.identify(row, problems)
        proposed = context.resolve_fields(row, item, problems) if not problems else {}
        plan = Plan(row, item, proposed, problems)
        plans.append(plan)
        if item:
            grouped[('item_ref', item.id)].append(plan)
        if proposed:
            for key in ('item_code', 'nupco_code'):
                if proposed[key]:
                    grouped[(key, proposed[key])].append(plan)
    for (key, _), group in grouped.items():
        if len(group) <= 1 or (key != 'item_ref' and group[0].item is not None and
                               all(p.item is group[0].item for p in group)):
            continue
        numbers = ', '.join(str(p.raw['excel_row']) for p in group[:6])
        if len(group) > 6:
            numbers += '…'
        for p in group:
            p.errors.append(f'{LABELS[key]} — Conflicting workbook rows {numbers}. Keep one row per item.')
    targets = {p.item.id: p.item.stock_uom for p in plans
               if p.item and not p.errors and p.item.stock_uom != p.values['stock_uom']}
    usage = units.impact(targets, lock=lock)
    scope = units.visible_scope(context.actor) if targets else None
    for p in plans:
        if p.item and not p.errors and p.item.id in targets:
            p.usage = usage[p.item.id]
            try:
                p.review, p.notice = units.review_unit(p.item, p.values['stock_uom'], p.usage, context.custom, scope)
            except ValueError as exc:
                p.errors.append(f'Stock UOM — {exc}')
    return ImportPreview(tuple(p.describe(context) for p in plans)), (plans, context)


def _unit_evidence(plans, actor_id, reason):
    pending = []
    for p in plans:
        item = p.item
        if not item:
            continue
        unit = p.values['stock_uom']
        # Preserve the exact existing blank/default across a type edit. A
        # spreadsheet omission never opts the item into a new default unit.
        preserve = (item.item_type_id != p.values['item_type_id'] and item.stock_uom == unit
                    and not item.stock_confirmed)
        if not preserve and not p.review:
            continue
        pending.append(units.review_record(item, unit, actor_id, p.usage, row=p.raw['excel_row'],
                                           preserve=preserve, reason=reason))
    return units.record_reviews(pending)


def _store(plans, context, reason):
    actor_id = context.actor_id
    new_count = sum(p.item is None for p in plans)
    refs = iter(reserve_serial_references('ITM', new_count, pad=6) if new_count else ())
    pending = _unit_evidence(plans, actor_id, reason)
    saved = []
    events = []
    neutral=None
    for p in plans:
        item, values = p.item, p.values
        if not values['item_type_id']:
            neutral=neutral or attributes.neutral(actor_id)
            values['item_type_id']=neutral.id
            context.types[neutral.id]=neutral
        supplier, kind = context.suppliers[values['supplier_id']], context.types[values['item_type_id']]
        audit = dict(excel_row=p.raw['excel_row'], source='item_master_excel')
        if item is None:
            item = Item(item_ref=next(refs), **values, item_type=kind.code, manufacturer=supplier.name,
                        created_by=actor_id, updated_by=actor_id)
            db.session.add(item)
            audit.update(values, item_type=kind.code)
            action = 'item_imported'
        else:
            changes = {k: {'old': getattr(item, k), 'new': v} for k, v in values.items()
                       if getattr(item, k) != v}
            for key in changes:
                setattr(item, key, values[key])
            if 'supplier_id' in changes:
                item.manufacturer = supplier.name
            if 'item_type_id' in changes:
                item.item_type = kind.code
            item.updated_by, item.updated_at = actor_id, utcnow()
            unit_only = p.review and not (changes.keys() - {'stock_uom','stock_confirmed'})
            audit.update(changes=changes, changed_fields=list(changes),
                         edit_reason=units.AUTO_REASON if unit_only else reason)
            if p.review:
                audit.update(unit_review=True, stock_reason=units.AUTO_REASON, quantities_unchanged=True)
            action = 'item_edited'
        saved.append(item)
        events.append((item, action, audit))

    db.session.flush()
    units.verify_reviews(pending)
    for item, action, audit in events:
        verb = 'created' if action == 'item_imported' else 'updated'
        add_audit_event(module='items', action=action, entity_type='item', entity_id=item.id,
            reference=item.item_ref, actor_id=actor_id, metadata=attributes.audit_json(audit),
            summary=f'Item {item.item_ref} was {verb} from Excel row {audit["excel_row"]}.')
        status = audit.get('changes', {}).get('is_active')
        if status:
            add_audit_event(module='items', action='item_status_changed', entity_type='item', entity_id=item.id,
                reference=item.item_ref, actor_id=actor_id, summary=f'Item {item.item_ref} status changed.',
                metadata=dict(old_status='Active' if status['old'] else 'Inactive',
                              new_status='Active' if status['new'] else 'Inactive', edit_reason=reason))
    add_audit_event(module='items', action='item_import_batch', entity_type='item_import', actor_id=actor_id,
        summary=f'Item Excel import created {new_count} and updated {len(saved) - new_count} items.',
        metadata=dict(imported_count=len(saved), created_count=new_count, updated_count=len(saved)-new_count))
    # Ordinary item writes trigger the existing transactional dirty queues.
    # The signed worker can only read the resulting change set after commit.
    db.session.commit()
    return saved


def apply_review(rows, actor_id, reason, stock_action, token):
    try:
        selected = [r for r in rows if r.get('status') in ('new', 'updated') and not r.get('errors')]
        if not selected:
            if rows and all(r.get('status')=='unchanged' for r in rows):
                return []
            raise ItemValidationError('There are no new or updated rows to import.')
        if any(not r.get('snapshot') or not r.get('submitted') for r in selected):
            raise ItemValidationError('Upload the workbook again to create a current review.')
        db.session.execute(text("SET LOCAL lock_timeout = '8s'"))
        if token:
            db.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 362))"),
                               dict(key='items.excel.' + token))
        _require_factory_editor(actor_id)
        review, (plans, context) = compare([r['submitted'] for r in selected], actor_id=actor_id, lock=True)
        if stock_action and stock_action != units.CONFIRM:
            raise ItemValidationError('This import cannot convert quantities.')
        for expected, current in zip(selected, review.rows, strict=True):
            if (not current.valid or current.status != expected['status']
                    or not hmac.compare_digest(expected['snapshot'], current.snapshot)):
                why = current.errors[0] if current.errors else 'The item, identifier or reviewed values changed.'
                raise ItemValidationError(f'Excel row {current.excel_row} — {why} Upload again for a fresh review.')
            if current.review and stock_action != units.CONFIRM:
                raise ItemValidationError(f'Excel row {current.excel_row} — Confirm the Stock UOM review.')
        if review.requires_reason:
            try:
                reason = normalize_reason(reason, label='Reason for Edit')
            except ChangeReasonError as exc:
                raise ItemValidationError(str(exc)) from None
        else:
            reason = units.AUTO_REASON if review.unit_reviews else None
        return _store(plans, context, reason)
    except IntegrityError as exc:
        db.session.rollback()
        raise _friendly_integrity_error(exc) from None
    except OperationalError as exc:
        db.session.rollback()
        if getattr(exc.orig, 'sqlstate', None) in ('55P03', '57014', '40P01', '40001'):
            raise ItemValidationError('The item or stock is busy. Review the current data and retry.') from None
        raise
    except Exception:
        db.session.rollback()
        raise

