"""Shared metadata-only cascading-filter policy for both independent workspaces.

UI drafts never request quantity, stock, reconciliation or lifecycle calculations.
Committed Search still uses every canonical page predicate. Values below are
technical filter keys, not business record identities or authorization grants.
"""
from __future__ import annotations

# These filters require authoritative aggregate projections and are applied only
# by the owning register Search. Their existing controls/options remain intact.
DERIVED_FILTERS = frozenset({
    'home_filter', 'stock_status', 'requirement_status', 'current_state',
    'qty', 'qty_op', 'qty_value', 'quantity_operator', 'quantity_value',
    'cf_invoiced_qty', 'cf_booked', 'cf_on_hold', 'cf_remaining',
    'cf_total_price_on_hold', 'cf_total_price_booked', 'cf_total_price_remaining',
    'cf_stock_availability_qty', 'sort', 'dir', 'direction',
})
# Order is explicit where a hierarchy exists. Unrelated filters remain intact.
DEPENDENCY_GROUPS = (
    ('area_id', 'area', 'cf_area'),
    ('facility_id', 'facility_name', 'hospital', 'cf_hospital'),
    ('po_type_id', 'tender_type_id', 'type', 'cf_type', 'cf_po_type'),
    ('item_type_id', 'item_type', 'cf_item_type'),
    ('item_id', 'product_id'),
)


def metadata_args(args):
    return {key:value for key,value in args.items()
            if key not in DERIVED_FILTERS and not key.startswith('_facet') and key != '_smart'}


def cascade_args(args, field, aliases=()):
    """Constrain a menu by ancestors, preserving unrelated query controls."""
    keys = {field, *aliases}
    rank = next((i for i,group in enumerate(DEPENDENCY_GROUPS) if keys.intersection(group)), None)
    if rank is not None:
        keys.update(key for group in DEPENDENCY_GROUPS[rank:] for key in group)
    return {key:value for key,value in args.items() if key not in keys}


def inventory_metadata_statement(workspace, values, user, *, summary=False):
    """Authorized receipt/master relationships, with no stock-balance graph."""
    from importlib import import_module
    from sqlalchemy import select
    if workspace not in ('SIERRA_HEALTHCARE','SIERRA_LIFE'):
        raise ValueError('Unknown workspace.')
    def module(name):return import_module(workspace+'.app.'+name)
    inventory = module('modules.inventory.models')
    R, Position = inventory.InventoryReceipt, inventory.InventoryReceiptLocation
    Item = module('modules.items.models').Item
    Supplier = module('modules.suppliers.models').Supplier
    ItemType = module('modules.item_types.models').ItemType
    Location = module('modules.locations.models').Location
    Warehouse = module('modules.warehouses.models').Warehouse
    args = metadata_args(values)
    if not summary:args = {**args, 'q':args.get('q','')}
    routes = module('modules.inventory.routes')
    filters = routes._inventory_summary_filter_values(args)
    for key in ('sort','direction','qty_metric','qty_compare','qty_value'):
        filters.pop(key,None)
    conditions = module('modules.inventory.queries')._inventory_summary_conditions(None,include_physical=False,**filters)
    visibility = module('core.delivery_cost_access').item_cost_visibility_predicate(user)
    return (select(R.id).select_from(R).join(Item,Item.id==R.item_id)
        .join(Supplier,Supplier.id==Item.supplier_id).outerjoin(ItemType,ItemType.id==Item.item_type_id)
        .join(Position,Position.receipt_id==R.id).join(Location,Location.id==Position.location_id)
        .outerjoin(Warehouse,Warehouse.id==Location.warehouse_id).where(visibility,*conditions))
