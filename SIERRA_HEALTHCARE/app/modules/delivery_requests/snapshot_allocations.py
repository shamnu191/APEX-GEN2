"""Pure source attribution for immutable relational Warehouse snapshots.

Active reservations retain the canonical collective owner. Snapshot sources
attribute exact original-stock quantities back to their actual request lines,
while substitution stock remains with the group owner. Each physical unit is
stored once per revision, with its original Inventory/Location BIGINT FKs.
"""

def attribute_snapshot_sources(offer_lines, original_sources):
    by_request = {int(line.delivery_request_line_id): line for line in offer_lines}
    by_id = {int(line.id): line for line in offer_lines}
    attributed = {rid: [(source, int(source.allocated_qty)) for source in line.allocation_lines] for rid, line in by_request.items()}
    grouped_sources = {}
    for rid, selected in (original_sources or {}).items():
        rid = int(rid)
        line = by_request[rid]
        owner = by_id[int(line.fulfillment_owner_line_id)] if line.fulfillment_owner_line_id else line
        if not line.replacement_group_id or owner.replacement_group_id != line.replacement_group_id:
            raise ValueError("Original-stock snapshot must belong to its canonical replacement group.")
        owner_rid = int(owner.delivery_request_line_id)
        grouped_sources.setdefault(owner_rid, []).append((rid, selected))
    from ..items.stock_match import resolve
    members = resolve(by_request[int(rid)].request_line.item_id for rid in (original_sources or {}))
    for owner_rid, contributions in grouped_sources.items():
        pool = {int(source.inventory_allocation_id): [source, amount] for source, amount in attributed[owner_rid]}
        attributed[owner_rid] = []
        for rid, selected in contributions:
            for row in selected:
                aid, amount = int(row["allocation_id"]), int(row["quantity"])
                source = pool.get(aid)
                if source is None or not 0 < amount <= source[1]:
                    raise ValueError("Original-stock attribution exceeds the saved collective source.")
                if int(source[0].inventory_receipt.item_id) not in members[by_request[rid].request_line.item_id]:
                    raise ValueError("Original-stock snapshot source does not match the requested item.")
                attributed[rid].append((source[0], amount))
                source[1] -= amount
        attributed[owner_rid].extend((source, amount) for source, amount in pool.values() if amount)
    return attributed
