"""Stock-neutral internal movement through canonical Inventory + StockActivity.

No independent stock ledger, engine or commit. The caller holds the receipt and
position locks and owns the transaction. Historical received allocations and
external Transfer Out/Return rows are never rewritten to move returned stock.
"""
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload, lazyload, selectinload
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_HOLDING
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse


def lock_inventory_receipts(receipt_ids):
    ids = tuple(sorted({int(x) for x in receipt_ids}))
    if not ids:
        return {}, {}
    receipts = list(db.session.scalars(select(InventoryReceipt).where(InventoryReceipt.id.in_(ids))
        .order_by(InventoryReceipt.id).options(lazyload("*"), selectinload(InventoryReceipt.item),
                                              selectinload(InventoryReceipt.stock_removal))
        .with_for_update(key_share=True, of=InventoryReceipt).execution_options(populate_existing=True)))
    if len(receipts) != len(ids):
        raise ValueError("A canonical Inventory receipt no longer exists.")
    if any(row.inventory_reset_run_id is not None for row in receipts):
        raise ValueError("This historical stock source was closed by an administrator reset. Receive new stock through the current receiving workflow.")
    positions = list(db.session.scalars(select(InventoryReceiptLocation)
        .where(InventoryReceiptLocation.receipt_id.in_(ids)).order_by(InventoryReceiptLocation.id)
        .options(joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse))
        .with_for_update(key_share=True, of=InventoryReceiptLocation).execution_options(populate_existing=True)))
    return {int(x.id): x for x in receipts}, {int(x.id): x for x in positions}


def ensure_holding_location(warehouse_id, actor_id):
    # Namespace plus warehouse ID: serialize only system-position creation for
    # this warehouse, never the global Inventory dataset.
    key = f"apex:holding-location:{int(warehouse_id)}"
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    warehouse = db.session.get(Warehouse, int(warehouse_id))
    if warehouse is None or not warehouse.is_active:
        raise ValueError("Select an active Warehouse.")
    row = db.session.scalar(select(Location).where(Location.warehouse_id == warehouse.id,
                                                   Location.location_kind == LOCATION_KIND_HOLDING))
    if row is not None:
        if not row.is_active or not row.is_system:
            raise ValueError("The protected Holding Area needs Admin review.")
        return row
    row = Location(location_ref=next_serial_reference("LOC", pad=6), warehouse_id=warehouse.id,
        main_location=warehouse.warehouse_code, location_kind=LOCATION_KIND_HOLDING,
        rack=None, level=None, is_system=True, allocation_eligible=False, is_active=True,
        created_by=actor_id, updated_by=actor_id)
    db.session.add(row)
    db.session.flush()
    return row


def validate_return_location(location, warehouse_id):
    if location is None or not location.is_active or int(location.warehouse_id or 0) != int(warehouse_id):
        raise ValueError("Original return location is unavailable. Select an authorized active destination in the same Warehouse.")
    if not location.warehouse or not location.warehouse.is_active:
        raise ValueError("The destination Warehouse is inactive.")
    if location.location_kind == "AISLE":
        from SIERRA_HEALTHCARE.app.modules.locations.selection import require_eligible_aisle
        require_eligible_aisle(location)
    elif location.location_kind != "PHYSICAL" or location.is_system:
        raise ValueError("Release requires a physical shelf/root or approved storage aisle, not Holding, Unallocated or Damage.")
    elif location.warehouse.is_rack_based and (not location.rack or not location.level):
        raise ValueError("Select a valid physical rack/shelf destination.")


def post_internal_movement(*, source, destination, quantity, actor_id, reason, metadata):
    """Append one canonical movement. Caller owns locks, permission and commit."""
    from SIERRA_HEALTHCARE.app.modules.inventory.services import record_stock_activity
    if type(quantity) is not int or quantity <= 0:
        raise ValueError("Movement quantity must be a positive integer.")
    if int(source.location_id) == int(destination.id):
        raise ValueError("Source and destination must be different.")
    if int(source.location.warehouse_id or 0) != int(destination.warehouse_id or 0):
        raise ValueError("Holding movements must stay within the same Warehouse.")
    receipt = source.receipt
    if receipt.stock_removed:
        raise ValueError("Removed stock cannot be moved.")
    balances = inventory_location_balance_subquery("holding_internal_move_balances")
    before, pending = db.session.execute(select(balances.c.raw_remaining_qty, balances.c.unavailable_shelf_qty)
        .where(balances.c.allocation_id == source.id)).one()
    if before is None or int(before) - int(pending or 0) < quantity:
        raise ValueError("Physical source stock is insufficient. No quantities were changed.")
    target = db.session.scalar(select(InventoryReceiptLocation).where(
        InventoryReceiptLocation.receipt_id == source.receipt_id,
        InventoryReceiptLocation.location_id == destination.id))
    if target is None:
        target = InventoryReceiptLocation(receipt_id=source.receipt_id, location_id=destination.id, quantity=0)
        db.session.add(target)
        db.session.flush()
    destination_before = int(db.session.scalar(select(balances.c.raw_remaining_qty).where(balances.c.allocation_id == target.id)) or 0)
    if destination_before < 0:
        raise ValueError("The destination stock ledger requires Admin review.")
    details = {**metadata, "quantity": quantity, "inventory_allocation_id": int(source.id),
        "destination_inventory_allocation_id": int(target.id), "inventory_receipt_id": int(source.receipt_id),
        "item_id": int(receipt.item_id), "batch": receipt.batch,
        "from_location_id": int(source.location_id), "to_location_id": int(destination.id),
        "from_location": source.location.display_name, "to_location": destination.display_name,
        "warehouse_id": int(destination.warehouse_id),
        "source_physical_before": int(before), "source_physical_after": int(before) - quantity,
        "destination_physical_before": destination_before, "destination_physical_after": destination_before + quantity}
    activity = record_stock_activity(receipt=receipt, activity_type="RELOCATION", reason=reason,
        actor_id=actor_id, old_quantity=quantity, new_quantity=quantity,
        from_location_id=source.location_id, to_location_id=destination.id, metadata=details)
    activity.from_inventory_allocation_id = source.id
    activity.to_inventory_allocation_id = target.id
    activity.internal_quantity = quantity
    source.updated_at = target.updated_at = utcnow()
    db.session.flush()
    actual = dict(db.session.execute(select(balances.c.allocation_id, balances.c.raw_remaining_qty)
                  .where(balances.c.allocation_id.in_((source.id, target.id)))).all())
    if int(actual[source.id]) != int(before) - quantity or int(actual[target.id]) != destination_before + quantity:
        raise ValueError("Internal movement conservation failed; the complete transaction must be rolled back.")
    return target, activity
