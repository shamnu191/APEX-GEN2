"""Parent products carry commercial identity. A receipt has at most one flavour."""
from collections import defaultdict
import json

from sqlalchemy import select, func
from ...extensions import db
from .models import Item, ItemFlavour


def stock_name(item, flavour=None):
    return f'{item.item_name} — {flavour.name}' if flavour else item.item_name


def stock_code(item, flavour=None):
    return flavour.code if flavour else item.item_code


def choices_for(item_ids, active_only=True, *, lock=False):
    keys = sorted({int(key) for key in item_ids if key})
    found = defaultdict(list)
    for offset in range(0, len(keys), 5000):
        ids = keys[offset:offset + 5000]
        if lock:
            # Serialize with master editing, including adding the first flavour.
            db.session.execute(select(Item.id).where(Item.id.in_(ids)).order_by(Item.id)
                               .with_for_update(read=True)).all()
        stmt = select(ItemFlavour).where(ItemFlavour.item_id.in_(ids))
        if active_only:
            stmt = stmt.where(ItemFlavour.is_active.is_(True))
        if lock:
            stmt = stmt.execution_options(populate_existing=True).with_for_update(read=True)
        for row in db.session.scalars(stmt.order_by(ItemFlavour.item_id, ItemFlavour.id)):
            found[row.item_id].append(row)
    return found


def resolve_choice(options, flavour_id):
    if flavour_id in ('', None):
        if options:
            raise ValueError('Choose a specific flavour for this item. Use its flavour Item Code in Excel.')
        return None
    value = next((row for row in options if str(row.id) == str(flavour_id) and row.is_active), None)
    if not value:
        raise ValueError('The selected flavour is inactive or does not belong to this item.')
    return value


def resolve_flavour(item_id, flavour_id, *, lock=False):
    return resolve_choice(choices_for([item_id], active_only=False, lock=lock).get(int(item_id), ()), flavour_id)


def serial(row):
    return {'id': str(row.id), 'code': row.code, 'name': row.name, 'is_active': row.is_active}


def clean_fields(name, code):
    name, code = str(name or '').strip(), str(code or '').strip()
    for value, label, size in ((name, 'Flavour Name', 150), (code, 'Flavour Code', 100)):
        if not value or len(value) > size or any(ord(c) < 32 for c in value):
            raise ValueError(f'{label} is required and must contain at most {size} printable characters.')
    return name, code


def code_owners(codes):
    folded = sorted({code.lower() for code in codes if code})
    owners = {}
    for off in range(0, len(folded), 5000):
        chunk = folded[off:off + 5000]
        for key, child in db.session.execute(select(func.lower(ItemFlavour.code), ItemFlavour.id)
                 .where(func.lower(func.btrim(ItemFlavour.code)).in_(chunk))):
            owners[key] = child
        for key in db.session.scalars(select(func.lower(func.btrim(Item.item_code)))
                 .where(func.lower(func.btrim(Item.item_code)).in_(chunk))):
            owners[key] = 0
    return owners


def prepare(item, raw, parent_code):
    """Change only explicitly supplied children. Historical IDs can never be removed."""
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise ValueError('Review the flavour information.') from None
    if not isinstance(raw, list) or any(not isinstance(row, dict) for row in raw):
        raise ValueError('Review the flavour information.')
    current = {str(f.id): f for f in choices_for([item.id], active_only=False, lock=True)[item.id]}
    changes = []
    codes, names, keys = set(), set(), set()
    owners = code_owners([str(x.get('code') or '').strip() for x in raw])
    for data in raw:
        key = str(data.get('id') or '')
        row = current.get(key)
        if key and (not row or key in keys):
            raise ValueError('Review the selected flavours. Reopen the current item.')
        keys.add(key)
        name, code = clean_fields(data.get('name'), data.get('code'))
        active = data.get('is_active', True)
        if type(active) is not bool:
            raise ValueError('Choose Active or Inactive for each flavour.')
        if code.lower() in codes or code.lower() == parent_code.lower() or owners.get(code.lower()) not in (None, row.id if row else None):
            raise ValueError(f'Flavour Code {code} is already in use.')
        if name.casefold() in names:
            raise ValueError(f'Flavour Name {name} is repeated on this item.')
        names.add(name.casefold())
        codes.add(code.lower())
        values = dict(name=name, code=code, is_active=active)
        if not row or any(getattr(row, k) != v for k, v in values.items()):
            changes.append((row, values))
    return changes


def apply(item, changes):
    saved = []
    for child, values in changes:
        old = serial(child) if child else None
        if child is None:
            child = ItemFlavour(item_id=item.id)
            db.session.add(child)
        for key, value in values.items():
            setattr(child, key, value)
        saved.append((child, old))
    return saved

