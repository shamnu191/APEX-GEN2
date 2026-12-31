"""Source-connected customer delivery using the existing Holding transaction.

The shared preparation remains read-only. Final confirmation locks document
coverage first and lets mutate_holding consume its exact current positions;
Transfer Out, coverage and Holding links either commit together or all roll back.
"""
from collections import defaultdict
from sqlalchemy import select
from sqlalchemy.orm import joinedload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut
from .accounting import HoldingError, whole, request_token
from .models import WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line, WarehouseStockHoldingPosition as Position, WarehouseHoldingAction as Action
from .services import _authorize, _locked_holding, _validate_physical_positions, mutate_holding


def customer_holding_context(user, holding_id, holding_scope='warehouse', lock=False):
    """Authorize and project only real, eligible positions owned by this Holding."""
    identity=whole(holding_id,'Holding')
    _authorize(user.id,'TRANSFER',permission_scope=holding_scope,holding_id=identity)
    if lock:
        holding,lines,positions=_locked_holding(identity)
    else:
        holding=db.session.scalar(select(Holding).where(Holding.id==identity)
            .options(joinedload(Holding.hospital),joinedload(Holding.warehouse)))
        if holding is None:raise HoldingError('Stock Holding was not found.')
        if holding.status not in {'ACTIVE','PARTIALLY TRANSFERRED'}:raise HoldingError('This Holding has no active stock to deliver.')
        lines={int(line.id):line for line in db.session.scalars(select(Line).where(Line.holding_id==identity))}
        positions=list(db.session.scalars(select(Position).where(Position.holding_line_id.in_(lines),Position.allocated_qty>0)
            .order_by(Position.id)))
        _validate_physical_positions(holding,positions)
    active=[position for position in positions if int(position.allocated_qty)>0]
    ids={int(position.inventory_allocation_id) for position in active}
    allocations={int(row.id):row for row in db.session.scalars(select(InventoryReceiptLocation)
        .join(InventoryReceipt,InventoryReceipt.id==InventoryReceiptLocation.receipt_id)
        .join(Item,Item.id==InventoryReceipt.item_id).where(InventoryReceiptLocation.id.in_(ids),item_cost_visibility_predicate(user))
        .options(joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
                 joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal),
                 joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse))).unique()}
    totals=defaultdict(int)
    for position in active:totals[int(position.inventory_allocation_id)]+=int(position.allocated_qty)
    stock=[]
    for aid,allocation in sorted(allocations.items()):
        receipt=allocation.receipt;location=allocation.location
        try:ensure_receipt_eligible(receipt,location,today=business_today(),error_type=HoldingError)
        except HoldingError:continue
        stock.append({'allocation_id':str(aid),'inventory_id':str(receipt.id),'item_id':str(receipt.item_id),
            'item_name':receipt.stock_name,'item_code':receipt.stock_code,'flavour':receipt.flavour.name if receipt.flavour else None,'nupco_code':receipt.item.nupco_code or '',
            'batch':receipt.batch,'mfg_date':receipt.mfg_date.isoformat() if receipt.mfg_date else None,
            'exp_date':receipt.exp_date.isoformat() if receipt.exp_date else None,
            'warehouse_id':str(location.warehouse_id),'warehouse':location.warehouse.warehouse_code,
            'location_id':str(location.id),'location':location_display_name(location),'available_qty':str(totals[aid])})
    customer=str(holding.hospital.name if holding.hospital else holding.held_for).strip()
    if not customer:raise HoldingError('The Holding requires its canonical customer or facility before delivery.')
    return {'holding':holding,'holding_id':str(identity),'holding_scope':holding_scope,'holding_ref':holding.holding_ref,
        'customer_name':customer,'customer_key':' '.join(customer.split()).casefold(),'destination':customer,
        'destination_name':customer,'stock_rows':stock,'positions':active,'lines':lines}


def confirm_customer_holding(user,payload,commit=False):
    """Compose the existing Holding consumption with the canonical source ledger."""
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import lock_delivery_sources
    if not isinstance(payload,dict):raise HoldingError('A source-connected delivery is required.')
    identity=whole(payload.get('holding_id'),'Holding');scope=payload.get('holding_scope') or 'warehouse'
    _authorize(user.id,'TRANSFER',permission_scope=scope,holding_id=identity)
    token=request_token(payload.get('request_key'))
    if payload.get('booking_header_id') or payload.get('request_id'):
        raise HoldingError('A Holding delivery cannot consume a different booking or request commitment.')
    lock_delivery_sources(user,payload)
    # Reconstruct a committed retry from its immutable action lines. This works
    # even when the original Holding is now completely transferred.
    previous=db.session.scalar(select(Action).where(Action.actor_id==user.id,Action.idempotency_key==token))
    selected=[]
    if previous is not None:
        selected=[{'holding_line_id':int(line.holding_line_id),'position_id':int(line.holding_position_id),'quantity':int(line.quantity)} for line in previous.lines]
    else:
        context=customer_holding_context(user,identity,scope,lock=True)
        wanted=defaultdict(int)
        groups=payload.get('groups')
        if not isinstance(groups,list) or not groups:raise HoldingError('Prepare source coverage and physical stock before confirming delivery.')
        for group in groups:
            if not isinstance(group,dict) or not isinstance(group.get('stock'),list):raise HoldingError('The selected stock is invalid.')
            for row in group['stock']:
                aid=whole(row.get('allocation_id'),'Inventory source');wanted[aid]+=whole(row.get('qty',row.get('quantity')),'Delivery Qty')
                whole(wanted[aid],'Combined Delivery Qty')
        permitted={int(row['allocation_id']):int(row['available_qty']) for row in context['stock_rows']}
        if not wanted or any(aid not in permitted or amount>permitted[aid] for aid,amount in wanted.items()):
            raise HoldingError('Selected physical stock exceeds the eligible quantity owned by this Holding.')
        for position in context['positions']:
            aid=int(position.inventory_allocation_id);amount=min(wanted.get(aid,0),int(position.allocated_qty))
            if amount:
                selected.append({'holding_line_id':int(position.holding_line_id),'position_id':int(position.id),'quantity':amount})
                wanted[aid]-=amount
        if any(wanted.values()):raise HoldingError('The selected Holding positions changed. Review current stock before confirming.')
    reason=str(payload.get('remarks') or '').strip() or 'Customer delivery against connected source documents.'
    result=mutate_holding(holding_id=identity,actor_id=user.id,kind='TRANSFER',lines=selected,reason=reason,
        idempotency_key=token,transfer_date=payload.get('delivery_date'),permission_scope=scope,
        delivery_payload=payload,commit=False)
    transfer=db.session.get(TransferOut,int(result['transfer_id']))
    if transfer is None:raise HoldingError('The completed Holding Transfer Out could not be reloaded.')
    response={'ok':True,'transfer_ids':[str(transfer.id)],'transfer_id':str(transfer.id),'transfer_ref':transfer.transfer_ref,
        'transfers':[{'id':str(transfer.id),'reference':transfer.transfer_ref}], 'replayed':bool(result.get('replayed')),
        'redirect_url':f'/transfer-out/?open_transfer={transfer.id}','holding_result':result}
    db.session.commit() if commit else db.session.flush()
    return response
