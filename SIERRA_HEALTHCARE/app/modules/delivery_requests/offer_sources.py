"""Canonical physical scope for both Warehouse preview and commitment."""
from sqlalchemy import select
from sqlalchemy.orm import joinedload
from ..inventory.models import InventoryReceipt as Receipt, InventoryReceiptLocation as Position
from ..locations.models import Location
from ..items.models import Item
from ..items.stock_match import resolve
from ..transfer_out.queries import product_source_scope
from ...core.delivery_cost_access import item_cost_visibility_predicate


def eligible_items(row, ids, *, lock=False):
    if row.is_private:
        return {i:{i} for i in ids}
    return resolve(ids, lock=lock)


def position_statement(row, actor, ids):
    stmt = (select(Position).join(Receipt, Receipt.id == Position.receipt_id)
            .join(Item, Item.id == Receipt.item_id).join(Location, Location.id == Position.location_id)
            .where(Position.id.in_(ids), item_cost_visibility_predicate(row.requested_by)))
    if row.is_celiac:
        from .celiac import celiac_tender_item_predicate
        stmt = stmt.where(celiac_tender_item_predicate())
    return product_source_scope(stmt, actor).options(
        joinedload(Position.location).joinedload(Location.warehouse),
        joinedload(Position.receipt).joinedload(Receipt.item),
        joinedload(Position.receipt).joinedload(Receipt.stock_removal)
    ).execution_options(populate_existing=True)
