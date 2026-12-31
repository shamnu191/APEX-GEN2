"""Canonical location-specific expired Inventory clearance using Stock Activity."""
from sqlalchemy import select,func
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize,begin_action
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt,InventoryReceiptLocation,StockActivity
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
from SIERRA_HEALTHCARE.app.modules.inventory.services import record_stock_activity
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.accounting import whole,required_text


def clear_expired_stock(user,receipt_id,payload):
    authorize(user,'inventory_expired_stock');authorize(user,'inventory_expired_clearance',True)
    action,replay=begin_action(user,'expired_clearance',{**payload,'receipt_id':str(receipt_id)})
    if replay:return action.result
    if payload.get('physical_clearance_verified') is not True:raise ValueError('Confirm that the selected quantities were physically removed from these locations.')
    reason=required_text(payload.get('remarks'),'Clearance Remarks')
    raw=payload.get('lines')
    if not isinstance(raw,list) or not 1<=len(raw)<=500:raise ValueError('Select between 1 and 500 locations.')
    receipts,positions=lock_inventory_receipts([receipt_id]);receipt=receipts[int(receipt_id)]
    dated = receipt.exp_date < business_today()
    if receipt.stock_removed:raise ValueError('Only expired, physically present stock can be cleared here.')
    balance=inventory_location_balance_subquery('expired_clearance_locked',receipt_ids=[receipt.id])
    current={int(r.allocation_id):r for r in db.session.execute(select(balance).where(balance.c.receipt_id==receipt.id)).mappings()}
    parsed=[];seen=set()
    for row in raw:
        if not isinstance(row,dict):raise ValueError('Invalid location entry.')
        aid=whole(row.get('allocation_id'),'Location source');qty=whole(row.get('quantity'),'Clearance Quantity')
        if aid in seen or aid not in positions:raise ValueError('Duplicate or incorrect lot/location identity.')
        seen.add(aid);stock=current[aid]
        physical=int(stock.remaining_qty)
        free=max(0, physical-int(stock.set_aside_qty))
        eligible=free if dated else min(free,int(stock.classified_qty))
        if int(row.get('expected_qty',-1)) != eligible:
            raise ValueError('Expired quantity changed. Refresh and verify the selected location.')
        if qty>eligible:
            raise ValueError('Clearance exceeds the expired quantity at this location.')
        protected=int(stock.warehouse_held_qty)+int(stock.allocated_qty)
        if (dated and protected) or free-protected < qty:
            raise ValueError('Reconcile the active holding or booking before clearing protected stock.')
        parsed.append((positions[aid],stock,qty))
    from ..hospital_return.models import ExpiryPortion
    from collections import defaultdict
    by_position=defaultdict(list)
    for part in db.session.scalars(select(ExpiryPortion).where(
            ExpiryPortion.position_id.in_(seen),ExpiryPortion.pending_qty>0)
            .order_by(ExpiryPortion.position_id,ExpiryPortion.id).with_for_update()):
        by_position[part.position_id].append(part)
    movements=[]
    for position,stock,qty in parsed:
        left=qty
        cleared=[]
        for part in by_position[position.id]:
            if not left:break
            used=min(left,part.pending_qty)
            part.pending_qty-=used
            left-=used
            cleared.append({'portion_id':str(part.id),'quantity':used})
        if left and not dated:raise ValueError('Review the classified stock again.')
        activity=record_stock_activity(receipt=receipt,activity_type='EXPIRED_CLEARANCE',reason=reason,actor_id=user.id,
            old_quantity=int(stock.remaining_qty),new_quantity=int(stock.remaining_qty)-qty,quantity_out=qty,
            from_location_id=position.location_id,metadata={'portions':cleared,'clearance_action_id':action.id,'inventory_allocation_id':position.id,'quantity':qty,'physical_clearance_verified':True,'batch':receipt.batch,'expiry':receipt.exp_date.isoformat()})
        activity.clearance_action_id=action.id;activity.clearance_inventory_allocation_id=position.id
        db.session.flush();movements.append(activity.activity_ref)
    db.session.flush()
    remaining=int(db.session.scalar(select(func.coalesce(func.sum(balance.c.remaining_qty),0)).where(balance.c.receipt_id==receipt.id)))
    expected=sum(int(x.remaining_qty) for x in current.values())-sum(q for _,_,q in parsed)
    if remaining!=expected:raise ValueError('Canonical stock reconciliation failed; no clearance was saved.')
    if not dated:
        remaining=int(db.session.scalar(select(func.coalesce(func.sum(ExpiryPortion.pending_qty),0)).where(ExpiryPortion.receipt_id==receipt.id)))
    action.result={'receipt_id':str(receipt.id),'quantity':sum(q for _,_,q in parsed),'remaining':remaining,'status':'Cleared from Warehouse' if remaining==0 else 'Pending to Clear','movement_references':movements}
    add_audit_event(module='inventory',action='expired_stock_cleared',summary=f'Expired stock cleared for {receipt.inventory_ref}.',entity_type='inventory_receipt',entity_id=receipt.id,reference=receipt.inventory_ref,actor_id=user.id,metadata={**action.result,'remarks':reason,'action_id':action.id})
    return action.result
