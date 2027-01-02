"""Read-only exact batch lineage for Warehouse offers and their PDFs.

All values originate from the selected, persisted Inventory allocation and
its InventoryReceipt/Location relationships, never an arbitrary item lookup.
This module performs no SQL and no stock mutation.
"""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name


def selected_batch_details(allocations):
    records = []
    seen = set()
    for allocation in allocations or ():
        receipt = getattr(allocation, 'inventory_receipt', None)
        location = getattr(allocation, 'location', None)
        if receipt is None:
            raise ValueError('Selected stock has no canonical Inventory receipt.')
        receipt_id = int(getattr(receipt, 'id'))
        location_id = int(getattr(location, 'id')) if location is not None else int(getattr(allocation, 'location_id', 0) or 0)
        if receipt_id != int(allocation.inventory_receipt_id) or location_id != int(allocation.location_id):
            raise ValueError('Selected batch or location lineage changed.')
        source_id = int(getattr(allocation, 'inventory_allocation_id', 0) or 0)
        quantity = int(getattr(allocation, 'allocated_qty', 0) or 0)
        if quantity <= 0 or not source_id or not location_id or (source_id in seen):
            raise ValueError('Selected Batch/Location source or quantity is invalid.')
        seen.add(source_id)
        warehouse = getattr(location, 'warehouse', None) if location is not None else None
        records.append({
            'inventory_receipt_id': receipt_id,
            'flavour': receipt.flavour.name if getattr(receipt, 'flavour', None) else '',
            'item_code': receipt.flavour.code if getattr(receipt, 'flavour', None) else receipt.item.item_code,
            'inventory_allocation_id': source_id,
            'item_id': int(receipt.item_id),
            'location_id': location_id,
            'batch': str(getattr(receipt, 'batch', '') or '—'),
            'mfg_date': getattr(receipt, 'mfg_date', None),
            'exp_date': getattr(receipt, 'exp_date', None),
            'selected_qty': quantity,
            'warehouse': (getattr(warehouse, 'warehouse_code', None)
                          or getattr(location, 'main_location', None) or '—'),
            'location': location_display_name(location) if location is not None else '—',
        })
    return records


def attach_selected_batches(groups):
    """Enrich a scoped proposal comparison with physical batch details."""
    for group in groups:
        if group.get('partial_scope'):
            continue
        for item in group.get('items', ()):  # one physical group per actual Item
            if item.get('suggestion_only'):
                item['batch_details'] = []
                continue
            details = selected_batch_details(item.get('allocations', ()))
            if sum(row['selected_qty'] for row in details) != int(item['quantity']):
                raise ValueError('The recorded batch quantities do not reconcile with the physical proposal.')
            item['batch_details'] = details
    return groups
