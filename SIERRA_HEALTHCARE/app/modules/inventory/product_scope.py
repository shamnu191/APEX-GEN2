"""Scope stock views by eligible permanent members before reading balances.

pool_id identifies a row of the read model only. Writes and links always
keep the original item, receipt, flavour and location identifiers.
"""
from flask import has_request_context
from flask_login import current_user
from sqlalchemy import String, and_, case, cast, func, or_, select, true
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import aliased

from apex_runtime.sql_cte import materialized_cte
from ..items.models import Item
from ..items.stock_match import members_statement, groups, receipt_compatible, sql_unit
from ..locations.models import Location
from ..warehouses.models import Warehouse
from .models import InventoryReceipt


def viewer(user=None):
    return current_user if user is None and has_request_context() else user


def warehouse_scope(user=None):
    allowed = getattr(viewer(user), 'warehouse_ids', None)
    return Location.warehouse_id.in_(allowed) if allowed is not None else true()


def item_scope(user=None):
    from ...core.delivery_cost_access import item_cost_visibility_predicate
    actor = viewer(user)
    return item_cost_visibility_predicate(actor) if actor is not None else true()


def eligible_quantity(balances):
    # Physical remaining and held stock stay visible even when unusable.
    return case((and_(Location.is_active.is_(True),
        or_(Warehouse.id.is_(None),Warehouse.is_active.is_(True)),
        receipt_compatible(InventoryReceipt, Item)), balances.c.available_qty), else_=0)


def members(ids):
    """Expand an ID filter before receipt, position or PO aggregation.

    An archived/incomplete item can still be inspected by its own ID.
    Its stock is never promoted to available for an active equivalent.
    """
    links = members_statement(ids).subquery()
    rows = materialized_cte(select(links.c.source_id).distinct().cte())
    return select(rows.c.source_id)


def mapping(ids=None):
    if ids is None:
        return materialized_cte(groups().cte())
    # One lookup for all requested IDs. If multiple aliases arrive in the
    # same filter, collapse duplicate member rows before any physical join.
    links = members_statement(ids).subquery()
    mapping = select(links.c.source_id.label('item_id'),
        func.min(links.c.source_id).over(partition_by=links.c.item_id).label('pool_id')).distinct()
    return materialized_cte(mapping.cte())


def code_match(pattern):
    """Search by any matching commercial code while retaining source IDs."""
    alias = aliased(Item)
    seeds = select(alias.id).where(or_(alias.item_code.ilike(pattern),
        alias.nupco_code.ilike(pattern),alias.nupco_shared_code.ilike(pattern),
        alias.item_name.ilike(pattern)))
    return Item.id.in_(members(seeds))


def labels(col):
    """Order distinct commercial labels deterministically for cards and exports."""
    value = cast(col, String)
    return func.string_agg(value.distinct(), aggregate_order_by(' / ', value))


def product_labels(links,eligible=None):
    # No physical join. This also shows the code whose open PO has no receipt.
    return (select(links.c.pool_id, labels(Item.item_code).label('item_code'),
        func.max(Item.item_name).filter(Item.id==links.c.pool_id).label('item_name'),
        labels(Item.nupco_code).label('nupco_code'),
        labels(Item.nupco_shared_code).label('shared_code'))
        .select_from(links).join(Item, Item.id == links.c.item_id)
        .where(links.c.pool_id.in_(eligible) if eligible is not None else True)
        .group_by(links.c.pool_id).subquery())


def grouped(source, links, *keys):
    """source already has at most one row per permanent item ID."""
    return (select(links.c.pool_id.label('item_id'),
                  *(func.sum(source.c[key]).label(key) for key in keys))
        .select_from(links).join(source, source.c.item_id == links.c.item_id)
        .group_by(links.c.pool_id).subquery())

