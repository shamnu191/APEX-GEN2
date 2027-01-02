"""Issue selected quantities from a validated booked delivery atomically."""
from collections import defaultdict
from sqlalchemy import select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceiptLocation
from .models import OperationsBatchAllocation, OperationsBatchAllocationLine
from .delivery_progress import remaining_allocation, booking_outstanding, booking_physical_outstanding


def consume_booking_allocations(owner, selected, *, actor_id):
    """Release only quantities about to be issued; retain exact source history."""
    from .booking_services import BookingValidationError
    parents = list(db.session.scalars(select(OperationsBatchAllocation).where(
        OperationsBatchAllocation.operations_booking_id == owner.id,
        OperationsBatchAllocation.status == 'ACTIVE').order_by(OperationsBatchAllocation.id)
        .with_for_update().execution_options(populate_existing=True)))
    children = list(db.session.scalars(select(OperationsBatchAllocationLine).where(
        OperationsBatchAllocationLine.allocation_id.in_([p.id for p in parents]))
        .order_by(OperationsBatchAllocationLine.id).with_for_update().execution_options(populate_existing=True)))
    missing_capacity = max(0, booking_physical_outstanding(owner) - sum(remaining_allocation(c) for c in children))
    extras = defaultdict(list)
    for source_id, quantity in sorted(selected.items()):
        outstanding = int(quantity)
        for child in children:
            if child.inventory_allocation_id != source_id:
                continue
            amount = min(outstanding, remaining_allocation(child))
            child.issued_qty = int(child.issued_qty or 0) + amount
            outstanding -= amount
            if not outstanding:
                break
        if outstanding:
            if outstanding > missing_capacity:
                raise BookingValidationError('This stock is not part of the booking’s remaining allocation.')
            missing_capacity -= outstanding
            source = db.session.get(InventoryReceiptLocation, source_id)
            extras[int(source.receipt.item_id if owner.fulfillment_mode=='REPLACEMENT' else owner.item_id)].append((source, outstanding))
    for item_id, sources in sorted(extras.items()):
        parent = OperationsBatchAllocation(allocation_ref=next_reference('OBA'),
            operations_booking_id=owner.id, operations_entry_id=owner.operations_entry_id,
            item_id=item_id, allocated_qty=sum(q for _, q in sources), status='CONSUMED', created_by=actor_id)
        db.session.add(parent)
        owner.batch_allocations.append(parent)
        db.session.flush()
        for source, quantity in sources:
            parent.lines.append(OperationsBatchAllocationLine(inventory_receipt_id=source.receipt_id,
                inventory_allocation_id=source.id, location_id=source.location_id,
                allocated_qty=quantity, issued_qty=quantity))
        parents.append(parent)
    db.session.flush()
    for parent in parents:
        if all(remaining_allocation(child) == 0 for child in parent.lines):
            parent.status = 'CONSUMED'
    db.session.flush()
    return parents


def deliver_validated_booking(owner, members, capability, *, actor_id, destination_type,
        destination_name, external_reference, transfer_date, remarks):
    from .booking_services import BookingValidationError
    from .booking_quantities import deliver_booking
    from .stock_lifecycle import lifecycle
    from SIERRA_HEALTHCARE.app.modules.transfer_out.services import confirm_transfer_out
    if owner.status != 'AWAITING_DELIVERY':
        raise BookingValidationError('This booking is no longer awaiting delivery.')
    group = capability.groups[0]
    coverage = defaultdict(int)
    for row in group['coverage']:
        coverage[row['source']['operations_line_id']] += int(row['qty'])
    quantities = {}
    for member in sorted(members, key=lambda row: row.id):
        quantity = min(booking_outstanding(member), coverage[member.operations_entry_id])
        quantities[member.id] = quantity
        coverage[member.operations_entry_id] -= quantity
    if any(coverage.values()):
        raise BookingValidationError('Original coverage no longer matches the active booking lines.')
    parents = consume_booking_allocations(owner, capability.stock, actor_id=actor_id)
    transfer = confirm_transfer_out(actor_id=actor_id, destination_type=destination_type,
        destination_name=destination_name, external_reference=external_reference or owner.booking_ref,
        transfer_date=transfer_date, remarks=remarks,
        lines=[{'allocation_id': identity, 'quantity': quantity} for identity, quantity in sorted(capability.stock.items())],
        replacement_mode=False, commit=False, source_type='Customer Delivery',
        source_record_id=owner.id, _customer_delivery=capability)
    transfer.replacement_mode = group['method'] == 'REPLACEMENT'
    if capability.context.get('request'):
        transfer.delivery_request_id = capability.context['request'].id
    lifecycle.bind_delivery(owner, transfer)
    if owner.transfer_out_id is None:
        owner.transfer_out = transfer
    now = utcnow()
    for member in members:
        quantity = quantities[member.id]
        if quantity:
            line = member.operations_entry
            previous_updated = line.updated_at
            deliver_booking(line, quantity)
            line.updated_at = previous_updated
            member.delivered_coverage_qty = int(member.delivered_coverage_qty or 0) + quantity
        member.updated_at = now
    complete = booking_physical_outstanding(owner) == 0 and all(booking_outstanding(b) == 0 for b in members)
    for member in members:
        if complete:
            member.status = 'DELIVERED'
            member.delivered_at = now
            member.delivered_by = actor_id
        add_audit_event(module='operations', action='operations_booking_delivery_progress',
            summary=f'{member.booking_ref}: {quantities[member.id]:,} original units delivered through {transfer.transfer_ref}.',
            entity_type='operations_booking', entity_id=member.id, reference=member.booking_ref, actor_id=actor_id,
            metadata={'booking_id': member.id, 'transfer_out_id': transfer.id,
                'physical_owner_booking_id': owner.id, 'original_qty': quantities[member.id],
                'delivered_coverage_qty': int(member.delivered_coverage_qty or 0),
                'outstanding_qty': booking_outstanding(member), 'complete': complete})
    for parent in parents:
        if parent.status == 'CONSUMED':
            parent.consumed_transfer_out_id = transfer.id
    db.session.flush()
    lifecycle.synchronize(transfer, actor_id=actor_id)
    return transfer
