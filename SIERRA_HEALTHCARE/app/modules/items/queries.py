from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.items.models import Item, ItemFlavour
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier


def item_list_statement(search: str = "", *, include_inactive: bool = True, status: str = "", user=None):
    stmt = select(Item).options(joinedload(Item.supplier), joinedload(Item.item_type_master))
    if user is not None:
        stmt = stmt.where(item_cost_visibility_predicate(user))
    if status == "REVIEW":
        from .attributes import predicate
        stmt=stmt.where(predicate())
    if not include_inactive:
        stmt = stmt.where(Item.is_active.is_(True))
    elif status == "ACTIVE":
        stmt = stmt.where(Item.is_active.is_(True))
    elif status == "INACTIVE":
        stmt = stmt.where(Item.is_active.is_(False))
    q=(search or "").strip()
    if q:
        pattern=f"%{q}%"
        stmt=stmt.where(or_(
            Item.item_ref.ilike(pattern), Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern),
            Item.flavours.any(or_(ItemFlavour.code.ilike(pattern), ItemFlavour.name.ilike(pattern))),
            Item.item_type_master.has(or_(ItemType.code.ilike(pattern), ItemType.name.ilike(pattern))),
            Item.supplier.has(or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern))),
        ))
    return stmt.order_by(Item.created_at.desc(),Item.id.desc())
