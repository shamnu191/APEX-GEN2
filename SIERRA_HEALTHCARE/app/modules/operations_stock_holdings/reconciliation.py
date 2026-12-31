"""Explicit return of historical relocated Operations stock, preserving history.

Nothing runs during migration/startup. Preview and confirmation require a
dedicated movement permission, exact movement evidence, current locks, a matching
review digest and the user's verification of the real physical return.
"""
import hashlib
import json
from ..items.flavours import stock_code, stock_name
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceiptLocation,StockActivity
from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import post_internal_movement,validate_return_location
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings import services as canonical
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHoldingPosition as Position
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.accounting import HoldingError,required_text,whole


def reviewed_state(holding_id,actor_id):
    canonical._authorize(actor_id,'RECONCILE',permission_scope='operations',holding_id=holding_id)
    holding,lines,positions=canonical._locked_holding(whole(holding_id,'Holding'))
    if holding.reservation_mode!='PHYSICAL':raise HoldingError('This Operations Holding already reserves stock in place.')
    rows=[]
    for p in positions:
        if not p.allocated_qty:continue
        line=lines[p.holding_line_id]
        movement=db.session.get(StockActivity,p.movement_activity_id)
        source=db.session.get(InventoryReceiptLocation,movement.from_inventory_allocation_id) if movement else None
        destination=db.session.get(Location,p.return_location_id) if p.return_location_id else None
        if (not movement or not source or not destination or movement.internal_quantity is None
            or int(movement.internal_quantity)<int(p.allocated_qty)
            or movement.to_inventory_allocation_id!=p.inventory_allocation_id
            or source.receipt_id!=p.inventory_receipt_id or source.location_id!=destination.id
            or source.id!=line.original_allocation_id
            or movement.from_location_id!=destination.id
            or str((movement.activity_metadata or {}).get('holding_line_id'))!=str(line.id)
            or str((movement.activity_metadata or {}).get('holding_id'))!=str(holding.id)):
            raise HoldingError('The exact original movement/source evidence is incomplete. Review this record manually; no locations were guessed.')
        validate_return_location(destination,holding.warehouse_id)
        rows.append({'position_id':str(p.id),'line_id':str(line.id),'source_id':str(p.inventory_allocation_id),
            'return_source_id':str(source.id),'destination_id':str(destination.id),
            'movement_id':str(movement.id),'movement_reference':movement.activity_ref,
            'quantity':int(p.allocated_qty),'batch':line.receipt.batch,'item':stock_name(line.item,line.receipt.flavour)+' - '+stock_code(line.item,line.receipt.flavour),
            'current_location':p.location.display_name,'original_location':destination.display_name})
    if not rows:raise HoldingError('This Holding has no remaining physical stock to reconcile.')
    fingerprint=hashlib.sha256(json.dumps({'holding_id':str(holding.id),'rows':rows},sort_keys=True).encode()).hexdigest()
    return holding,positions,{'holding_id':str(holding.id),'holding_ref':holding.holding_ref,'rows':rows,'review_hash':fingerprint}


def reconcile(*,holding_id,actor_id,data):
    try:
        actor=canonical._authorize(actor_id,'RECONCILE',permission_scope='operations',holding_id=holding_id)
        reason=required_text(data.get('reason'),'Physical reconciliation reason')
        payload={'holding_id':str(holding_id),'reason':reason,'review_hash':data.get('review_hash'),
                 'physical_return_verified':data.get('physical_return_verified')}
        token,digest,previous=canonical._request(actor,data.get('idempotency_key'),'RECONCILE',payload)
        if previous:return canonical._finish(previous,True,replay=True)
        if data.get('physical_return_verified') is not True:raise HoldingError('Verify the physical return to the reviewed original locations.')
        holding,positions,review=reviewed_state(holding_id,actor)
        if review['review_hash']!=data.get('review_hash'):raise HoldingError('The Holding changed after preview. Review the current positions again.')
        action=canonical._new_action(holding,actor,'RECONCILE',token,digest,reason)
        by_id={p.id:p for p in positions};changes=[]
        for row in review['rows']:
            old=by_id[int(row['position_id'])]
            target,movement=post_internal_movement(source=db.session.get(InventoryReceiptLocation,old.inventory_allocation_id),
                destination=db.session.get(Location,int(row['destination_id'])),quantity=int(old.allocated_qty),actor_id=actor,
                reason=reason,metadata={'movement_type':'OPERATIONS_HOLDING_RECONCILE','holding_id':holding.id,
                    'holding_ref':holding.holding_ref,'holding_line_id':old.holding_line_id,
                    'holding_position_id':old.id,'holding_action_id':action.id,'original_movement_id':int(row['movement_id'])})
            # Preserve the old position and every action FK. Move ownership only
            # after an actual canonical physical return has been posted.
            qty=int(old.allocated_qty);old.allocated_qty=0
            new=next((p for p in positions if p.holding_line_id==old.holding_line_id
                and p.inventory_allocation_id==target.id and p.physical_moved_at is None),None)
            if new is None:
                new=Position(holding_line_id=old.holding_line_id,inventory_receipt_id=old.inventory_receipt_id,
                    inventory_allocation_id=target.id,location_id=target.location_id,allocated_qty=0,
                    return_location_id=target.location_id)
                db.session.add(new);positions.append(new)
            new.allocated_qty+=qty
            changes.append({**row,'return_movement_reference':movement.activity_ref,'return_movement_id':movement.id,
                            'held_before':qty,'held_after':qty})
        holding.reservation_mode='IN_PLACE';db.session.flush()
        canonical._validate_physical_positions(holding,positions)
        canonical._validate_reconciliation(holding.id)
        canonical._audit(holding,action,changes)
        return canonical._finish(action,True)
    except Exception:
        db.session.rollback()
        raise
