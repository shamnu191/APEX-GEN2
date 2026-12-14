"""Move physical raw stock under the same material lock as booking and issue."""
from sqlalchemy import exists, select
from sqlalchemy.orm import joinedload

from ...extensions import db
from ...core.references import next_serial_reference
from ..inventory.relocation_input import request_fingerprint
from ..inventory.models import InventoryStockRemoval, StockActivity
from .common import raw_scope, audit, serialize
from .material_inventory import with_balances, current_quantity, free_quantity, physical_clause
from .materials import Receipt, Position, RawLot, Warehouse, Location, Item, _lock, _balances, measure, actor
from .material_routes import _identifier, _material_recalculate
from .uom_conversion import format_qty


def relocate_material(*, allocation_id, destination_id, quantity, actor_id, retry_id,
                      expected_source_location_id, expected_warehouse_id, reason):
    """Move canonical quantity between two exact positions. Caller commits.

    A split position inherits the source owner, identity and quality status.
    Keep zero positions for prior production records and possible material
    returns. Neither hard bookings nor quality holds may be bypassed by a move.
    """
    from flask_login import current_user
    from ...core.security import module_permissions
    if not module_permissions(current_user, 'inventory').edit or actor_id != actor():
        raise ValueError('Inventory edit access is required to relocate material.')
    if not isinstance(quantity,(int,str)):
        raise ValueError('Enter the exact relocation quantity in the material stock unit.')
    amount=measure(quantity)
    source_id=_identifier(expected_source_location_id,'source location')
    warehouse_id=_identifier(expected_warehouse_id,'warehouse')
    if destination_id==source_id:
        raise ValueError('Select a different physical destination.')
    serialize()
    _lock()
    statement=(select(RawLot,Position,Receipt).select_from(RawLot)
        .join(Position,RawLot.allocation_id==Position.id)
        .join(Receipt,Receipt.id==Position.receipt_id)
        .where(Position.id==allocation_id,raw_scope(),
               ~exists(select(1).where(InventoryStockRemoval.inventory_receipt_id==Receipt.id)))
        .options(joinedload(Receipt.item).joinedload(Item.uom))
        .with_for_update(of=(RawLot,Position,Receipt))
        .execution_options(populate_existing=True))
    row=db.session.execute(with_balances(statement, allocation_ids=[allocation_id])).one_or_none()
    if not row or row[1].location_id!=source_id:
        raise ValueError('The source location changed or is no longer accessible.')
    source,pos,receipt=row
    # Bind the existing retry fingerprint to an integer number of nano-units.
    fingerprint=request_fingerprint(allocation_id=allocation_id,destination_id=destination_id,
        quantity=int(amount.scaleb(9)),source_location_id=source_id,warehouse_id=warehouse_id,reason=reason)
    saved=db.session.scalar(select(StockActivity.activity_metadata).where(
        StockActivity.inventory_receipt_id==receipt.id,StockActivity.activity_type=='RELOCATION',
        StockActivity.performed_by==actor_id,
        StockActivity.activity_metadata['relocation_request_id'].astext==retry_id).limit(1))
    if saved:
        if saved.get('relocation_fingerprint')!=fingerprint or not isinstance(saved.get('relocation_result'),dict):
            raise ValueError('Relocation confirmation already used. Review the lot and try again.')
        return {**saved['relocation_result'],'replayed':True}

    locations={loc.id:loc for loc in db.session.scalars(select(Location)
        .join(Warehouse,Warehouse.id==Location.warehouse_id)
        .where(Location.id.in_((source_id,destination_id)),Warehouse.id==warehouse_id,physical_clause())
        .order_by(Location.id).with_for_update(of=(Location,Warehouse)))}
    if len(locations)!=2:
        raise ValueError('Select active physical locations in the same active warehouse.')
    before=pos.quantity
    physical_before=current_quantity(pos)
    if amount>free_quantity(pos)-_balances([source.id]).get(source.id,0):
        raise ValueError('Insufficient material after active commitments. Move only unbooked stock.')
    target_statement=(select(Position,RawLot).join(Receipt, Receipt.id==Position.receipt_id)
        .outerjoin(RawLot,RawLot.allocation_id==Position.id)
        .where(Position.receipt_id==receipt.id,Position.location_id==destination_id)
        .with_for_update(of=Position))
    target=db.session.execute(with_balances(target_statement, item_ids=[receipt.item_id])).one_or_none()
    if target:
        dest,lot=target
        if not lot or any(getattr(lot,key)!=getattr(source,key) for key in
                          ('owner','customer_id','supplier_id','status','received_on','inventory_review_reason')):
            raise ValueError('Destination has a different owner or quality status for this lot.')
    else:
        dest=Position(receipt_id=receipt.id,location_id=destination_id,quantity=0)
        lot=RawLot(allocation=dest,owner=source.owner,customer_id=source.customer_id,
                   supplier_id=source.supplier_id,status=source.status,received_on=source.received_on,
                   notes=source.notes,inventory_verified_at=source.inventory_verified_at,
                   inventory_review_reason=source.inventory_review_reason)
        db.session.add(lot)
    original=dest.quantity
    destination_before=current_quantity(dest) if target else 0
    db.session.flush()
    item=receipt.item
    result=dict(inventory_allocation_id=str(pos.id),destination_inventory_allocation_id=str(dest.id),
        source_remaining_qty=format_qty(physical_before-amount),destination_current_qty=format_qty(destination_before+amount),
        request_id=retry_id,replayed=False,inventory_receipt_id=str(receipt.id),
        inventory_ref=receipt.inventory_ref,item_id=str(item.id),item_code=item.item_code,
        item_name=item.item_name,batch=receipt.batch,quantity=format_qty(amount),stock_uom=item.uom.display,
        source_location_id=str(source_id),source_location=locations[source_id].display_name,
        destination_location_id=str(destination_id),destination_location=locations[destination_id].display_name,
        warehouse_id=str(warehouse_id),purchase_order_id=str(receipt.purchase_order_id) if receipt.purchase_order_id else None,
        activity_ref=next_serial_reference('RMA'),source_lot_id=str(source.id),destination_lot_id=str(lot.id))
    # One canonical internal delta; base allocations and prior history stay
    # unchanged, including positions created by earlier internal movements.
    metadata=dict(result,movement_type='RELOCATION',relocation_request_id=retry_id,
        relocation_fingerprint=fingerprint,relocation_result=result,
        from_location_id=str(source_id),from_location=result['source_location'],
        to_location_id=str(destination_id),to_location=result['destination_location'],
        source_physical_before=str(physical_before),source_physical_after=str(physical_before-amount),
        destination_physical_before=str(destination_before),destination_physical_after=str(destination_before+amount))
    db.session.add(StockActivity(activity_ref=result['activity_ref'],inventory_receipt_id=receipt.id,
        activity_type='RELOCATION',item_id=receipt.item_id,source_reference=receipt.inventory_ref,
        purchase_order_id=receipt.purchase_order_id,performed_by=actor_id,reason=reason,
        old_quantity=amount,new_quantity=amount,from_location_id=source_id,to_location_id=destination_id,
        from_inventory_allocation_id=pos.id,to_inventory_allocation_id=dest.id,internal_quantity=amount,
        activity_metadata=metadata))
    audit('Raw material relocated',source,after=result,reason=reason)
    _material_recalculate([receipt.item_id])
    return result
