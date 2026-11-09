"""Update canonical offer source rows without delete/reinsert collisions.

This helper neither commits nor queries. The caller locks the request and stock,
validates the complete proposal, and owns the atomic transaction.
"""

def reconcile_offer_allocations(line, desired, sources, now, row_factory):
    existing = {int(row.inventory_allocation_id): row for row in line.allocation_lines}
    desired_map = {}
    for source_id, quantity in desired:
        if int(source_id) in desired_map:
            raise ValueError("The same source appears twice in the normalized offer line.")
        desired_map[int(source_id)] = int(quantity)
    for source_id, row in tuple(existing.items()):
        if source_id not in desired_map:
            line.allocation_lines.remove(row)
    for source_id, quantity in desired_map.items():
        source = sources[source_id]
        row = existing.get(source_id)
        if row is None:
            row = row_factory(inventory_receipt_id=int(source.receipt_id),
                inventory_allocation_id=source_id, location_id=int(source.location_id),
                allocated_qty=quantity, created_at=now)
            line.allocation_lines.append(row)
        else:
            # Preserve allocation row identity for unchanged and quantity-only
            # revisions. Its immutable prior values already live in snapshots.
            row.inventory_receipt_id = int(source.receipt_id)
            row.location_id = int(source.location_id)
            row.allocated_qty = quantity
