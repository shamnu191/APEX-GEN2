"""Item Master fields. nupco_code always means the legacy unique trade identifier."""
from decimal import Decimal, InvalidOperation
from sqlalchemy import select, or_, func
from sqlalchemy.dialects.postgresql import insert
from ...extensions import db
from ...core.timezone import utcnow
from ...core.audit import add_audit_event
from ..item_types.models import ItemType
from .models import Item

LABELS = {'nupco_shared_code':'NUPCO Code','pack_size':'Pack Size','pallet_capacity':'Pallet Capacity','product_net_weight':'Product Net Weight',
          'barcode':'Barcode','sfda':'SFDA','shelf_life_days':'Shelf Life (days)'}


def neutral(actor_id):
    # Preserve the established mandatory ItemType relationship for all consumers.
    from .services import ItemValidationError
    code = 'UNASSIGNED'
    row = db.session.scalar(select(ItemType).where(ItemType.code==code))
    if row is None:
        now = utcnow()
        pk = db.session.scalar(insert(ItemType).values(code=code,name='Unassigned',is_active=True,
            raw_material=False,created_at=now,updated_at=now,created_by=actor_id,updated_by=actor_id)
            .on_conflict_do_nothing(index_elements=['code']).returning(ItemType.id))
        row = db.session.scalar(select(ItemType).where(ItemType.code==code))
        if pk:
            add_audit_event(module='item_types',action='item_type_created',entity_type='item_type',
                entity_id=pk,reference=code,actor_id=actor_id,summary='Unassigned classification created for unclassified items.')
    if row.raw_material:
        raise ItemValidationError('UNASSIGNED cannot represent a raw material. Review Item Type Master.')
    return row


def read(data):
    return {k:data[k] for k in LABELS if k in data}


def capacity(value):
    """Validate before NUMERIC storage. Never quantize user input to fit."""
    import re
    from .services import ItemValidationError
    raw = str(value).strip()
    # Text cells preserve all 24 digits. Excel may encode small numbers with exponents.
    if len(raw) <= 64 and re.fullmatch(r'[+]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[Ee][+-]?[0-9]{1,3})?', raw):
        amount = Decimal(raw)
        if 0 < amount < 10**15 and amount == amount.quantize(Decimal('0.000000001')):
            return amount
    raise ItemValidationError('Pallet Capacity must be positive with up to 15 whole and 9 decimal digits.')


def validate_capacity(value, unit, raw):
    from .services import ItemValidationError
    if value is None:
        return
    if not unit:
        raise ItemValidationError('Select the Stock UOM before entering Pallet Capacity.')
    if (unit == 'H87' or not raw) and value != value.to_integral_value():
        raise ItemValidationError('Pallet Capacity must be a whole number for PCS and other whole-unit items.')


def excel_value(value):
    # Excel cannot round-trip more than 15 significant digits in a numeric cell.
    if value is not None and len(value.normalize().as_tuple().digits) > 15:
        return show(value)
    return value


def normalize(data):
    from .services import ItemValidationError
    result={}
    for k,label in LABELS.items():
        if k not in data:
            continue
        value = str(data[k] if data[k] is not None else '').strip()
        if not value:
            result[k]=None
            continue
        if k=='pallet_capacity':
            result[k]=capacity(value)
        elif k=='product_net_weight':
            try:
                weight=Decimal(value)
                if (not weight.is_finite() or weight<=0 or weight>=10**15 or weight!=weight.quantize(Decimal('0.000000001'))):
                    raise InvalidOperation
                result[k]=weight
            except (InvalidOperation,ValueError):
                raise ItemValidationError('Product Net Weight must be positive with up to 15 whole and 9 decimal digits.') from None
        elif k=='shelf_life_days':
            if not (len(value)<=10 and value.isascii() and value.isdigit() and 0<int(value)<2**31):
                raise ItemValidationError('Shelf Life (days) must be a positive whole number.')
            result[k]=int(value)
        else:
            if len(value)>getattr(Item,k).type.length or '\x00' in value:
                raise ItemValidationError(f'{label} exceeds the permitted length or contains invalid text.')
            result[k]=value
    return result


def show(value):
    if value is None:
        return ''
    if isinstance(value,Decimal):
        return format(value.normalize(),'f')
    return str(value)


def missing(values, raw):
    keys = [('item_code','Item Code'),('item_name','Item Name'),('supplier_id','Supplier'),
            ('stock_uom','Stock UOM') if raw else ('nupco_code','NUPCO Trade Code')]
    return [label for key,label in keys if not str(values.get(key) or '').strip()]


def review(item):
    return missing(vars(item),bool(item.item_type_master and item.item_type_master.raw_material))


def predicate():
    raw=Item.item_type_master.has(ItemType.raw_material.is_(True))
    def empty(col):
        return func.btrim(func.coalesce(col,''))==''
    return or_(empty(Item.item_code),empty(Item.item_name),Item.supplier_id.is_(None),
               raw & empty(Item.stock_uom),~raw & empty(Item.nupco_code))


def validate(values, kind, item=None):
    from .services import ItemValidationError
    validate_capacity(values.get('pallet_capacity', getattr(item, 'pallet_capacity', None)),
                      values.get('stock_uom'), bool(kind and kind.raw_material))
    labels=missing(values,bool(kind and kind.raw_material))
    if item:
        previous=review(item)
        labels=[name for name in labels if name not in previous]
    if labels:
        raise ItemValidationError('Required fields missing — '+', '.join(labels)+'.')


def audit_json(value):
    if isinstance(value, Decimal):
        return show(value)
    if isinstance(value,dict):
        return {k:audit_json(v) for k,v in value.items()}
    return value
