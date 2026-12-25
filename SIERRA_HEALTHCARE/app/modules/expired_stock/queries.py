from apex_runtime.action_registry import destination as action_destination
from SIERRA_HEALTHCARE.app.core.reference_presentation import inventory_search
from sqlalchemy import select,func,or_,exists
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt as Lot,StockActivity
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse

def lots(filters,*,status=True,receipt_ids=None,include_held=True):
    expired_ids=select(Lot.id).where(Lot.exp_date<business_today())
    if receipt_ids is not None:expired_ids=expired_ids.where(Lot.id.in_(receipt_ids))
    b=inventory_location_balance_subquery('expired_lot_stock',receipt_ids=expired_ids,include_reservations=include_held)
    totals=select(b.c.receipt_id,func.sum(b.c.remaining_qty).label('physical_qty'),func.sum(b.c.held_stock_qty).label('held_qty')).group_by(b.c.receipt_id).subquery()
    cleared=exists(select(StockActivity.id).where(StockActivity.inventory_receipt_id==Lot.id,StockActivity.activity_type=='EXPIRED_CLEARANCE'))
    q=select(Lot.id,Lot.display_reference.label("inventory_ref"),Lot.batch,Lot.mfg_date,Lot.exp_date,Item.item_name,Item.item_code,Item.nupco_code,totals.c.physical_qty,totals.c.held_qty).join(Item,Item.id==Lot.item_id).join(totals,totals.c.receipt_id==Lot.id).where(Lot.exp_date<business_today(),or_(totals.c.physical_qty>0,cleared))
    if filters.get('q'):
        pat='%'+str(filters['q']).replace('%','\\%').replace('_','\\_')+'%'
        q=q.where(or_(*[col.ilike(pat,escape='\\') for col in (Item.item_name,Item.item_code,Item.nupco_code,Item.nupco_shared_code,Lot.batch)], inventory_search(Lot.inventory_ref,pat,escape="\\")))
    if filters.get('warehouse_id'):
        q=q.where(Lot.id.in_(select(b.c.receipt_id).join(Location,Location.id==b.c.location_id).where(Location.warehouse_id==int(filters['warehouse_id']))))
    from datetime import date
    if filters.get('expiry_from'):q=q.where(Lot.exp_date>=date.fromisoformat(filters['expiry_from']))
    if filters.get('expiry_to'):q=q.where(Lot.exp_date<=date.fromisoformat(filters['expiry_to']))
    state = filters.get('status') or 'all'
    if state not in ('all','pending','cleared'):raise ValueError('Choose All, Pending to Clear or Cleared from Warehouse.')
    if status and state != 'all':q=q.where(totals.c.physical_qty==0 if state=='cleared' else totals.c.physical_qty>0)
    return action_destination((q.order_by(Lot.exp_date,Lot.id)), 'inventory_receipt', Lot.id)

def locations(receipt_id=None,*,receipt_ids=None):
    ids=[receipt_id] if receipt_id is not None else list(receipt_ids or [])
    if not ids:return []
    b=inventory_location_balance_subquery('expired_location_stock',receipt_ids=ids)
    return list(db.session.execute(select(b,Location.location_kind,Location.rack,Location.level,Location.aisle_name,Warehouse.warehouse_code).join(Location,Location.id==b.c.location_id).outerjoin(Warehouse,Warehouse.id==Location.warehouse_id).where(b.c.receipt_id.in_(ids)).order_by(b.c.receipt_id,b.c.allocation_id)).mappings())
