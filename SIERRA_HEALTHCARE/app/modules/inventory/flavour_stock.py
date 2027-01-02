"""Receipt identifiers. Selection never writes a new stock or sales line."""
import hashlib
import json

from flask import abort, url_for
from flask_login import current_user
from sqlalchemy import select, func, or_, exists
from apex_runtime.submodule_access import submodule_permissions
from apex_runtime.stock_units import label
from ...core.audit import add_audit_event
from ...extensions import db
from ..items.models import Item, ItemFlavour as F
from ..items.flavours import choices_for, resolve_choice, stock_name
from ..locations.models import Location
from ..warehouses.models import Warehouse
from ..stock_adjustment.services import item_scope
from .models import InventoryReceipt as R
from .balances import live_position_balances


def match(pattern):
    return exists(select(F.id).where(F.id==R.flavour_id,or_(F.code.ilike(pattern),
        F.name.ilike(pattern),(Item.item_name+' — '+F.name).ilike(pattern))).correlate(R,Item))


def may_assign():
    return all(submodule_permissions(current_user,'healthcare',key)[right] for key,right in
        [('inventory.list_inventory','edit'), ('inventory.inventory_summary','view')])


def product_flavours(item_id):
    from .product_scope import members
    return list(db.session.scalars(select(F).where(F.item_id.in_(members([item_id])))
                                 .order_by(F.name, F.id)))


def describe(item, query, options=None, receipt_scope=None):
    from .queries import inventory_summary_detail_statement
    flavours=product_flavours(item.id)
    if not flavours:
        return {}
    scoped = dict(options or {})
    # Use the complete authorized source query, never the page's batch rows.
    data = inventory_summary_detail_statement(item.id,**scoped,exact_positions=True,
        include_lot_references=False).order_by(None)
    if receipt_scope is not None:
        data=data.where(R.id.in_(receipt_scope))
    data=data.subquery()
    totals=dict(db.session.execute(select(R.flavour_id,func.sum(data.c.qty))
        .select_from(data).join(R,R.id==data.c.receipt_id).group_by(R.flavour_id)).all())
    groups=[]
    for f in [*flavours,None]:
        key=f.id if f else None
        amount=totals.get(key,0)
        if not amount and (not f or not f.is_active):
            continue
        identity=str(key or 0)
        params={k:v for k,v in query.items() if k not in ('_batch_id','_location_page','_detail_page','_stock','_flavour','_folio','_p','_item','_receipt','_pos')}
        groups.append(dict(id=identity,name=stock_name(item,f) if f else 'Unassigned Flavour',
            code=f.code if f else '',quantity=str(int(amount)), unit=label(item.stock_uom) if item.stock_uom else '',
            url=url_for('inventory.inventory_summary_details',item_id=item.id,**params,
                        _stock='1',_flavour=identity,_detail_page=1)))
    if not groups:
        return {}
    return dict(flavour_groups=groups)


def in_scope(item_id):
    return bool(db.session.scalar(select(exists().where(Item.id==item_id,item_scope(current_user)))))


def authorized_item(item_id):
    item=db.session.scalar(select(Item).where(Item.id==item_id,item_scope(current_user)))
    if not item:abort(404)
    return item


def assignment(item_id,receipt_id,data=None):
    from .internal_movements import lock_inventory_receipts
    if not may_assign():abort(403)
    item=authorized_item(item_id)
    writing=data is not None
    if writing:
        if not isinstance(data,dict) or set(data)!={'flavour_id','review'}:abort(400)
        receipts,_=lock_inventory_receipts([receipt_id])
        receipt=receipts.get(receipt_id)
    else:
        receipt=db.session.get(R,receipt_id)
    if not receipt or receipt.item_id!=item_id:abort(404)
    if receipt.flavour_id is not None or receipt.stock_removed:
        raise ValueError('This receipt is no longer unassigned. Refresh its stock details.')
    flavours=choices_for([item_id],lock=writing).get(item_id,[])
    if not flavours:raise ValueError('No active flavour remains for this product.')
    b=live_position_balances('identify_receipt',receipt_ids=[receipt_id])
    rows=db.session.execute(select(b.c.allocation_id,Location,Warehouse.warehouse_code,b.c.remaining_qty)
        .select_from(b).join(Location,Location.id==b.c.location_id)
        .outerjoin(Warehouse,Warehouse.id==Location.warehouse_id)
        .where(b.c.remaining_qty>0).order_by(b.c.allocation_id)).all()
    if not rows:raise ValueError('No stock remains on this receipt.')
    scope=getattr(current_user,'warehouse_ids',None)
    if scope is not None and any(loc.warehouse_id not in scope for _,loc,_,_ in rows):abort(403)
    positions=[dict(id=str(pid),location_id=str(loc.id),warehouse=wh or loc.main_location,
        location=loc.display_name,quantity=str(int(amount))) for pid,loc,wh,amount in rows]
    choices=[dict(id=str(f.id),code=f.code,name=f.name) for f in flavours]
    record=dict(receipt=str(receipt.id),reference=receipt.display_reference,item=item.item_name,
        code=item.item_code,batch=receipt.batch,unit=label(item.stock_uom) if item.stock_uom else '',
        locations=positions,flavours=choices,quantity=str(sum(int(x['quantity']) for x in positions)))
    review=hashlib.sha256(json.dumps([current_user.id,item_id,record],sort_keys=True).encode()).hexdigest()
    if not writing:
        return dict(record,review=review)
    if review!=data['review']:raise ValueError('Stock or flavours changed. Open Assign Flavour again.')
    flavour=resolve_choice(flavours,data['flavour_id'])
    if not may_assign():abort(403)
    receipt.flavour_id=flavour.id
    add_audit_event(module='inventory',action='receipt_flavour_assigned',entity_type='inventory_receipt',
        entity_id=receipt.id,reference=receipt.display_reference,actor_id=current_user.id,
        summary=f'{receipt.display_reference} · {stock_name(item,flavour)} ({flavour.code})',
        metadata=dict(item_id=str(item_id),flavour_id=str(flavour.id),receipt_id=str(receipt.id),
                      code=flavour.code,name=flavour.name,positions=positions))
    db.session.commit()
    return dict(assigned=str(flavour.id))

