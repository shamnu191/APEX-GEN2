"""Accepted Private/Cash allocations used by the existing delivery action.

This is a projection of permanent offer allocations, not a second reservation
ledger. Callers authorize and lock the request before accepting or delivering.
"""
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.timezone import business_today, format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
from SIERRA_HEALTHCARE.app.modules.locations.models import Location


def pending_private_delivery(row):
    return bool(row.is_private and row.status == 'ACCEPTED' and row.offer
        and row.offer.status == 'ACCEPTED' and row.offer.requires_delivery_confirmation)


def private_stock_context(row, *, transfer_date=None, lock=False, error_type=ValueError):
    """Resolve exact accepted source IDs and include only this offer's own hold."""
    offer = row.offer
    if (not row.is_private or offer is None or not offer.requires_delivery_confirmation
            or offer.status not in {'AWAITING_RESPONSE', 'ACCEPTED'}
            or int(offer.workflow_cycle) != int(row.workflow_cycle)):
        raise error_type('This Private response has no pending delivery allocation.')
    from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import remaining_allocation, offer_physical_outstanding
    totals, expected, references = defaultdict(int), {}, defaultdict(list)
    for line in offer.lines:
        if line.disposition != 'STOCK_PROPOSED':
            continue
        line_total = 0
        if line.fulfillment_owner_line_id is not None:
            raise error_type('This Private response has an unsupported shared allocation.')
        for allocation in line.allocation_lines:
            quantity = remaining_allocation(allocation)
            if quantity == 0:
                continue
            if allocation.inventory_removal_run_id is not None:
                raise error_type('The accepted Private stock allocation is no longer valid.')
            identity = int(allocation.inventory_allocation_id)
            source_key = (int(allocation.inventory_receipt_id), int(allocation.location_id))
            if identity in expected and expected[identity] != source_key:
                raise error_type('The accepted Batch/Location mapping is inconsistent.')
            expected[identity] = source_key
            totals[identity] += quantity
            line_total += quantity
            references[identity].append({'request_line_id': str(line.delivery_request_line_id),
                'offer_line_id': str(line.id), 'allocation_id': str(allocation.id),
                'mapping_mode': 'ITEM_BY_ITEM', 'quantity': quantity})
        if line_total != offer_physical_outstanding(line):
            raise error_type('The accepted Private delivery quantity no longer matches its stock.')
    if not totals:
        raise error_type('This Private response has no stock to deliver.')
    if lock:
        from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
        try:
            lock_inventory_receipts(receipt for receipt, _ in expected.values())
        except ValueError as exc:
            raise error_type(str(exc)) from exc
    sources = {int(source.id): source for source in db.session.scalars(
        select(InventoryReceiptLocation).where(InventoryReceiptLocation.id.in_(totals))
        .options(joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
                 joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse))
        .execution_options(populate_existing=True)).unique()}
    balances = inventory_location_balance_subquery('private_delivery_sources', exclude_offer_id=offer.id)
    available = {int(result.allocation_id): (max(0, int(result.raw_remaining_qty or 0)-int(result.unavailable_shelf_qty)-int(result.allocated_qty or 0)-int(result.warehouse_held_qty or 0)) if sources[int(result.allocation_id)].location.location_kind == 'WAREHOUSE_HOLDING' else int(result.available_qty or 0))
        for result in db.session.execute(select(balances.c.allocation_id, balances.c.available_qty, balances.c.raw_remaining_qty, balances.c.allocated_qty, balances.c.warehouse_held_qty, balances.c.unavailable_shelf_qty)
            .where(balances.c.allocation_id.in_(totals)))}
    lines = []
    for identity, quantity in sorted(totals.items()):
        source = sources.get(identity)
        if source is None or (int(source.receipt_id), int(source.location_id)) != expected[identity]:
            raise error_type('An accepted Private Batch/Location mapping has changed.')
        receipt = source.receipt
        ensure_receipt_eligible(receipt, source.location,
            today=max(business_today(), transfer_date or business_today()), error_type=error_type)
        if receipt.stock_removal is not None or not receipt.item.is_active or not source.location.is_active:
            raise error_type(f'Batch {receipt.batch} is no longer eligible for delivery.')
        if available.get(identity, 0) < quantity:
            raise error_type(f'Batch {receipt.batch} has only {available.get(identity, 0):,} available units; {quantity:,} were accepted.')
        lines.append({'allocation_id': str(identity), 'inventory_id': str(receipt.id),
            'inventory_ref': receipt.display_reference, 'item_id': str(receipt.item_id),
            'item_code': receipt.item.item_code, 'nupco_code': receipt.item.nupco_code,
            'item_name': receipt.item.item_name, 'batch': receipt.batch,
            'mfg_date': format_business_date(receipt.mfg_date), 'exp_date': format_business_date(receipt.exp_date),
            'location_id': str(source.location_id), 'main_location': source.location.main_location,
            'warehouse_code': source.location.warehouse_code, 'rack': source.location.rack,
            'level': source.location.level, 'location': location_display_name(source.location),
            'quantity': str(quantity), 'available_qty': available[identity],
            'allocation_references': references[identity]})
    return lines
