"""Read compatible Healthcare stock sources without changing commercial identities."""
from sqlalchemy import column, table, and_, case, exists, func, literal_column, or_, select
from sqlalchemy.orm import aliased
from apex_runtime.stock_keys import SPACE
from ...extensions import db
from .models import Item, ItemFlavour


def sql_name(value):
    # Use constants in the query tree so generic prepared plans can use the
    # PRE_DEPLOY expression index. No user text is interpolated here.
    def const(s):
        return literal_column("'" + s + "'")
    key = func.lower(func.btrim(func.regexp_replace(value, const(SPACE), const(' '), const('g'))))
    return func.replace(func.replace(key, const('ß'), const('ss')), const('ς'), const('σ'))


def sql_unit(value):
    # Stock UOM is stored as a catalogue code. Older receipt snapshots may
    # carry a display label. Leave unknown and custom codes distinct.
    unit = func.btrim(value)
    return case((unit.in_(('PCS','pcs','Pcs','Piece','piece','Pieces','pieces')), 'H87'),
                (unit.in_(('kg','KG','Kg')), 'KGM'), (unit.in_(('g','gram','grams')), 'GRM'), (unit == 'mg', 'MGM'),
                (unit.in_(('mL','ml','ML')), 'MLT'), (unit == 'L','LTR'), else_=unit)


def same_product(left, right):
    # Keep equality visible to PostgreSQL even on scoped single-item lookups.
    return and_(sql_name(left.item_name) == sql_name(right.item_name),
                or_(left.id == right.id,
                    and_(left.is_active.is_(True), right.is_active.is_(True),
                         sql_name(left.item_name) != '', func.btrim(left.stock_uom) != '',
                         sql_unit(left.stock_uom) == sql_unit(right.stock_uom))))


def _reviewed_label(receipt, source):
    # Only a continuous history of applied label corrections is equivalent.
    reviews = table('item_stock_unit_reviews', *(column(k) for k in (
        'id','item_id','old_unit','new_unit','applied_at','evidence')))
    r, later = reviews.alias(), reviews.alias()
    breaks = exists(select(later.c.id).where(later.c.item_id == r.c.item_id,
        later.c.applied_at.is_not(None), later.c.id > r.c.id,
        later.c.old_unit.is_distinct_from(later.c.new_unit),
        later.c.evidence.op('->>')('purpose').is_distinct_from('label_correction')))
    return exists(select(r.c.id).where(r.c.item_id == receipt.item_id,
        r.c.applied_at.is_not(None), r.c.old_unit == receipt.stock_uom,
        r.c.evidence.op('->>')('purpose') == 'label_correction', ~breaks))


def receipt_compatible(receipt, source):
    f = aliased(ItemFlavour)
    return and_(source.is_active.is_(True), source.id == receipt.item_id,
                or_(receipt.stock_uom.is_(None), func.btrim(receipt.stock_uom) == '',
                    sql_unit(receipt.stock_uom) == sql_unit(source.stock_uom), _reviewed_label(receipt, source)),
                or_(receipt.flavour_id.is_(None), exists(select(f.id).where(
                    f.id == receipt.flavour_id, f.item_id == receipt.item_id, f.is_active.is_(True)))))


def members_statement(ids=None, *, active=False):
    wanted, source = aliased(Item), aliased(Item)
    stmt = select(wanted.id.label('item_id'), source.id.label('source_id')).select_from(
        wanted).join(source, same_product(wanted, source))
    if active:
        stmt = stmt.where(source.is_active.is_(True))
    return stmt.where(wanted.id.in_(ids)) if ids is not None else stmt


def pairs(ids=None):
    """One row per authorized-scope candidate and eligible item. Filter positions separately."""
    return members_statement(ids, active=True)


def groups(ids=None):
    """Transient grouping key for arithmetic only. Never persist as an owner."""
    if ids is None:
        key = sql_name(Item.item_name)
        single = case((or_(~Item.is_active, key == '', func.coalesce(func.btrim(Item.stock_uom),'') == ''), Item.id))
        return select(Item.id.label('item_id'), func.min(Item.id).over(
            partition_by=(key,sql_unit(Item.stock_uom),single)).label('pool_id'))
    members = members_statement(ids, active=False).subquery()
    return select(members.c.item_id, func.min(members.c.source_id).label('pool_id')).group_by(members.c.item_id)


def resolve(ids, lock=False):
    keys = sorted({int(i) for i in ids if i is not None})
    if not keys:
        return {}
    if lock:
        scope = pairs(keys).subquery()
        locked = set(db.session.scalars(select(Item.id).where(or_(Item.id.in_(keys),
                      Item.id.in_(select(scope.c.source_id)))).order_by(Item.id).with_for_update(of=Item)))
    result = {key:set() for key in keys}
    for owner, source in db.session.execute(pairs(keys)):
        if lock and source not in locked:
            raise ValueError('The product or unit changed during selection. Refresh and select stock again.')
        result[owner].add(source)
    return {i:frozenset(values) for i,values in result.items()}


def expand(ids, lock=False):
    return set().union(*resolve(ids,lock=lock).values())


def conflicts(ids):
    ids = list(ids)
    if not ids:
        return set()
    other = aliased(Item)
    return set(db.session.scalars(select(Item.id).join(other, sql_name(Item.item_name) == sql_name(other.item_name))
        .where(Item.id.in_(ids), Item.is_active.is_(True), other.is_active.is_(True),
               sql_name(Item.item_name) != '', sql_unit(Item.stock_uom).is_distinct_from(sql_unit(other.stock_uom)))
        .distinct()))

