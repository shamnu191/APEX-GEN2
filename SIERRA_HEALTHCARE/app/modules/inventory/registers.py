"""ID-first Inventory pages over the existing authoritative stock projections.

Membership is separate from page detail. Calculated filters/sorts retain their
complete SQL scope; only display-only aggregates are postponed until IDs exist.
"""

from sqlalchemy import exists, func, or_, select

from SIERRA_HEALTHCARE.app.core.pagination import Page
from SIERRA_HEALTHCARE.app.core.queue_sort import chronological, current_order, item_queue_order
from SIERRA_HEALTHCARE.app.core.reference_presentation import inventory_search
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .queries import _inventory_summary_conditions, inventory_summary_statement
from .item_analysis import item_analysis_statement, selected_products
from . import product_scope as products


def summary_id_statement(filters):
    """Only physical membership is necessary to count/search stock-bearing Items."""
    if filters.get('qty_value') is not None:
        matched = inventory_summary_statement(**filters,include_booked=False).order_by(None)
        return matched.with_only_columns(matched.selected_columns.item_id,maintain_column_froms=True)
    predicates={key:value for key,value in filters.items() if key not in ('sort','direction','qty_metric','qty_compare','qty_value')}
    source_ids=None
    if any(predicates.values()):
        # Text/date/master filters narrow source identities before movement
        # arithmetic. The authoritative positive-balance test still follows.
        source_ids=(select(InventoryReceiptLocation.id).select_from(InventoryReceipt)
            .join(Item,Item.id==InventoryReceipt.item_id).outerjoin(Supplier,Supplier.id==Item.supplier_id)
            .join(ItemType,ItemType.id==Item.item_type_id)
            .join(InventoryReceiptLocation,InventoryReceiptLocation.receipt_id==InventoryReceipt.id)
            .join(Location,Location.id==InventoryReceiptLocation.location_id)
            .outerjoin(Warehouse,Warehouse.id==Location.warehouse_id)
            .where(*_inventory_summary_conditions(None,include_physical=False,**predicates)))
    balances=operational_location_balance_subquery('inventory_summary_membership',include_reservations=False,allocation_ids=source_ids)
    conditions=_inventory_summary_conditions(balances,**predicates)
    links = products.mapping()
    return (select(links.c.pool_id.label('item_id')).select_from(InventoryReceipt)
        .join(links, links.c.item_id==InventoryReceipt.item_id)
        .join(Item,Item.id==InventoryReceipt.item_id)
        .outerjoin(Supplier,Supplier.id==Item.supplier_id)
        .join(ItemType,ItemType.id==Item.item_type_id)
        .join(balances,balances.c.receipt_id==InventoryReceipt.id)
        .join(Location,Location.id==balances.c.location_id)
        .outerjoin(Warehouse,Warehouse.id==Location.warehouse_id)
        .where(*conditions).distinct())


def analysis_id_statement(user,filters):
    """Metadata membership, used only without quantity-dependent filters."""
    links = products.mapping()
    return select(Item.id.label('item_id')).where(Item.id.in_(selected_products(user,filters,links)))


def _identity_order(statement,filters):
    source=statement.order_by(None).subquery('inventory_matching_items')
    statement=select(source.c.item_id).join(Item,Item.id==source.c.item_id)
    if current_order():return chronological(statement,Item.created_at,Item.id,retain_priority=False)
    key=str(filters.get('sort') or 'ITEM_NAME').upper()
    column={'ITEM_NAME':Item.item_name,'ITEM_CODE':Item.item_code,'NUPCO':Item.nupco_code}.get(key,Item.item_name)
    return statement.order_by(column.desc() if str(filters.get('direction') or 'ASC').upper()=='DESC' else column.asc(),Item.id.asc())


def _computed_page(query,page,size):
    query=query.add_columns(func.count().over().label('matching_count')).limit(size)
    rows=list(db.session.execute(query.offset((page-1)*size)))
    if not rows and page>1:
        page=1
        rows=list(db.session.execute(query))
    return Page(items=rows,page=page,per_page=size,total=int(rows[0].matching_count) if rows else 0)


def summary_page(user,filters,*,include_booked,page,per_page):
    page=max(1,int(page or 1))
    # A complete projection with a window count avoids recomputing receipt
    # membership, filters and normalized product keys in a second query.
    query = inventory_summary_statement(**filters,booked_user=user,include_booked=include_booked)
    return _computed_page(item_queue_order(query),page,per_page)


def analysis_page(user,filters,*,include_operations,page,per_page):
    calculated_filter=bool(filters.get('stock_status') or filters.get('requirement_status'))
    numeric_sort=str(filters.get('sort') or 'ITEM_NAME').upper() not in {'ITEM_NAME','ITEM_CODE','NUPCO'} and not current_order()
    projection=None
    if calculated_filter or numeric_sort:
        projection=item_analysis_statement(user,filters=filters,include_operations=include_operations,
            lifecycle_columns=filters['lifecycle_columns'])
    if projection is not None:
        return _computed_page(item_queue_order(projection),max(1,int(page or 1)),per_page)
    page=max(1,int(page or 1))
    identities=_identity_order(analysis_id_statement(user,filters),filters)
    window=identities.add_columns(func.count().over().label('matching_count'))
    selected=list(db.session.execute(window.limit(per_page).offset((page-1)*per_page)))
    if not selected and page>1:
        page=1
        selected=list(db.session.execute(window.limit(per_page)))
    total=int(selected[0].matching_count) if selected else 0
    ids=[int(row[0]) for row in selected]
    details=item_analysis_statement(user,filters=filters,include_operations=include_operations,
        lifecycle_columns=filters['lifecycle_columns'],item_ids=ids)
    rows={int(row.item_id):row for row in db.session.execute(details)} if ids else {}
    return Page(items=[rows[i] for i in ids if i in rows],page=page,per_page=per_page,total=total)


def _unit_totals(source,unit,keys):
    from apex_runtime.stock_units import label
    from ..items.stock_match import sql_unit
    code = sql_unit(unit)
    rows = db.session.execute(select(code,func.count(source.c.item_id),
        *[func.sum(source.c[key]) for key in keys]).group_by(code).order_by(code)).all()
    totals = {'total_items':sum(int(row[1]) for row in rows)}
    for index,key in enumerate(keys,2):
        if len(rows) < 2:
            totals[key] = int(rows[0][index] or 0) if rows else 0
        else:
            totals[key] = ' · '.join(f"{int(row[index] or 0):,} {label(row[0]) if row[0] else 'unspecified'}"
                                     for row in rows)
    return totals


def summary_totals(user,filters,*,include_booked):
    source=inventory_summary_statement(**filters,booked_user=user,include_booked=include_booked).order_by(None).subquery('inventory_requested_totals')
    keys=('total_qty','available_qty','booked_qty','on_hold_qty','held_stock')
    return _unit_totals(source,source.c.stock_unit,keys)


def analysis_totals(user,filters,*,include_operations):
    source=item_analysis_statement(user,filters=filters,include_operations=include_operations,
        lifecycle_columns=()).order_by(None).subquery('inventory_requested_analysis_totals')
    keys=('inventory_qty','available_qty','booked_qty','on_hold_qty','remaining_requirement','shortfall','surplus','held_stock')
    return _unit_totals(source,source.c.stock_uom,keys)
