"""ID-first Inventory pages over the existing authoritative stock projections.

Membership is separate from page detail. Calculated filters/sorts retain their
complete SQL scope; only display-only aggregates are postponed until IDs exist.
"""
from math import ceil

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
from .item_analysis import item_analysis_statement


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
            .join(Item,Item.id==InventoryReceipt.item_id).join(Supplier,Supplier.id==Item.supplier_id)
            .join(ItemType,ItemType.id==Item.item_type_id)
            .join(InventoryReceiptLocation,InventoryReceiptLocation.receipt_id==InventoryReceipt.id)
            .join(Location,Location.id==InventoryReceiptLocation.location_id)
            .outerjoin(Warehouse,Warehouse.id==Location.warehouse_id)
            .where(*_inventory_summary_conditions(None,include_physical=False,**predicates)))
    balances=operational_location_balance_subquery('inventory_summary_membership',include_reservations=False,allocation_ids=source_ids)
    conditions=_inventory_summary_conditions(balances,**predicates)
    return (select(Item.id.label('item_id')).select_from(InventoryReceipt)
        .join(Item,Item.id==InventoryReceipt.item_id)
        .join(Supplier,Supplier.id==Item.supplier_id)
        .join(ItemType,ItemType.id==Item.item_type_id)
        .join(balances,balances.c.receipt_id==InventoryReceipt.id)
        .join(Location,Location.id==balances.c.location_id)
        .outerjoin(Warehouse,Warehouse.id==Location.warehouse_id)
        .where(*conditions).distinct())


def analysis_id_statement(user,filters):
    """Metadata membership, used only without quantity-dependent filters."""
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
    stmt=select(Item.id.label('item_id')).where(item_cost_visibility_predicate(user))
    q=str(filters.get('search') or '').strip()
    if q:
        pattern=f'%{q}%'
        stmt=stmt.where(or_(Item.item_code.ilike(pattern),(Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),Item.item_name.ilike(pattern),
            exists(select(InventoryReceipt.id).where(InventoryReceipt.item_id==Item.id,
                inventory_search(InventoryReceipt.inventory_ref,pattern)).correlate(Item))))
    if filters.get('supplier_id'):stmt=stmt.where(Item.supplier_id==int(filters['supplier_id']))
    if filters.get('item_type_id'):stmt=stmt.where(Item.item_type_id==int(filters['item_type_id']))
    if filters.get('item_status')=='ACTIVE':stmt=stmt.where(Item.is_active.is_(True))
    if filters.get('item_status')=='INACTIVE':stmt=stmt.where(Item.is_active.is_(False))
    return stmt


def _identity_order(statement,filters):
    source=statement.order_by(None).subquery('inventory_matching_items')
    statement=select(source.c.item_id).join(Item,Item.id==source.c.item_id)
    if current_order():return chronological(statement,Item.created_at,Item.id,retain_priority=False)
    key=str(filters.get('sort') or 'ITEM_NAME').upper()
    column={'ITEM_NAME':Item.item_name,'ITEM_CODE':Item.item_code,'NUPCO':Item.nupco_code}.get(key,Item.item_name)
    return statement.order_by(column.desc() if str(filters.get('direction') or 'ASC').upper()=='DESC' else column.asc(),Item.id.asc())


def _window(total,page,per_page):
    pages=max(1,ceil(total/per_page))
    page=max(1,int(page or 1))
    return page if page<=pages else 1


def summary_page(user,filters,*,include_booked,page,per_page):
    matches=summary_id_statement(filters)
    page=max(1,int(page or 1))
    numeric=str(filters.get('sort') or '').upper() in {'TOTAL_QTY','AVAILABLE_QTY','BOOKED_QTY','ON_HOLD_QTY'}
    if numeric and not current_order():
        ordered=inventory_summary_statement(**filters,booked_user=user,include_booked=include_booked)
        identities=ordered.with_only_columns(ordered.selected_columns.item_id,maintain_column_froms=True)
    else:
        identities=_identity_order(matches,filters)
    # Count unique parent identities once while choosing their page. Repeating
    # the positive-stock membership query for a separate count doubled work.
    window=identities.add_columns(func.count().over().label('matching_count'))
    selected=list(db.session.execute(window.limit(per_page).offset((page-1)*per_page)))
    if not selected and page>1:
        page=1;selected=list(db.session.execute(window.limit(per_page)))
    total=int(selected[0].matching_count) if selected else 0
    ids=[int(row[0]) for row in selected]
    details=inventory_summary_statement(**filters,booked_user=user,include_booked=include_booked,item_ids=ids)
    rows={int(row.item_id):row for row in db.session.execute(details)} if ids else {}
    return Page(items=[rows[i] for i in ids if i in rows],page=page,per_page=per_page,total=total)


def analysis_page(user,filters,*,include_operations,page,per_page):
    calculated_filter=bool(filters.get('stock_status') or filters.get('requirement_status'))
    numeric_sort=str(filters.get('sort') or 'ITEM_NAME').upper() not in {'ITEM_NAME','ITEM_CODE','NUPCO'} and not current_order()
    projection=None
    if calculated_filter or numeric_sort:
        projection=item_analysis_statement(user,filters=filters,include_operations=include_operations,
            lifecycle_columns=filters['lifecycle_columns'])
    matches=(projection.order_by(None).with_only_columns(projection.selected_columns.item_id,maintain_column_froms=True)
             if calculated_filter else analysis_id_statement(user,filters))
    total=int(db.session.scalar(select(func.count()).select_from(matches.subquery())) or 0)
    page=_window(total,page,per_page)
    if numeric_sort:
        identities=projection.with_only_columns(projection.selected_columns.item_id,maintain_column_froms=True)
    else:
        identities=_identity_order(matches,filters)
    ids=list(db.session.scalars(identities.limit(per_page).offset((page-1)*per_page))) if total else []
    details=item_analysis_statement(user,filters=filters,include_operations=include_operations,
        lifecycle_columns=filters['lifecycle_columns'],item_ids=ids)
    rows={int(row.item_id):row for row in db.session.execute(details)} if ids else {}
    return Page(items=[rows[i] for i in ids if i in rows],page=page,per_page=per_page,total=total)


def summary_totals(user,filters,*,include_booked):
    source=inventory_summary_statement(**filters,booked_user=user,include_booked=include_booked).order_by(None).subquery('inventory_requested_totals')
    keys=('total_qty','available_qty','booked_qty','on_hold_qty','held_stock')
    row=db.session.execute(select(func.count(source.c.item_id),*[func.coalesce(func.sum(source.c[key]),0) for key in keys])).one()
    return {'total_items':int(row[0]),**{key:int(row[index+1] or 0) for index,key in enumerate(keys)}}


def analysis_totals(user,filters,*,include_operations):
    source=item_analysis_statement(user,filters=filters,include_operations=include_operations,
        lifecycle_columns=()).order_by(None).subquery('inventory_requested_analysis_totals')
    keys=('inventory_qty','available_qty','booked_qty','on_hold_qty','remaining_requirement','shortfall','surplus','held_stock')
    row=db.session.execute(select(func.count(source.c.item_id),*[func.coalesce(func.sum(source.c[key]),0) for key in keys])).one()
    return {'total_items':int(row[0]),**{key:int(row[index+1] or 0) for index,key in enumerate(keys)}}
