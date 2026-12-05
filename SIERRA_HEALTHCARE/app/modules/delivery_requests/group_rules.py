"""Pure validation for collective replacement proposals.

The selected originals and the selected physical basket form one substitution
proposal. No per-product conversion ratio is invented. Requester approval
accepts that proposal as a unit. One deterministic owner carries physical stock;
other original lines carry coverage only and reference that owner relationally.
"""
from __future__ import annotations
from collections.abc import Mapping, Sequence

MAX_BIGINT = 9223372036854775807


def positive_int64(value, label: str) -> int:
    text = str(value if value is not None else '').strip()
    if not text.isascii() or not text.isdigit() or not 0 < int(text) <= MAX_BIGINT:
        raise ValueError(f'{label} must be a positive whole number within the supported range.')
    return int(text)


def normalize_collective_groups(raw_groups, request_lines) -> tuple[list[dict], list[dict], dict[int, int]]:
    """Return canonical decisions, normalized group records, and trusted owners.

    ``request_lines`` are already-authorized, locked canonical request records.
    This function never queries or writes stock and never distributes its
    quantities over unrelated originals.
    """
    if not isinstance(raw_groups, list) or not 1 <= len(raw_groups) <= 2000:
        raise ValueError('Select between 1 and 2,000 replacement groups.')
    by_id = {int(line.id): line for line in request_lines}
    used = set()
    decisions, plans, owners = [], [], {}
    for position, raw in enumerate(raw_groups, 1):
        if not isinstance(raw, dict) or raw.get('mapping_mode') != 'COLLECTIVE':
            raise ValueError('Invalid replacement group format. Reload the reply screen.')
        originals_raw, items_raw = raw.get('originals'), raw.get('items')
        if not isinstance(originals_raw, list) or not 1 <= len(originals_raw) <= 2000:
            raise ValueError('Select at least one original line for each group (maximum 2,000).')
        if not isinstance(items_raw, list) or not 1 <= len(items_raw) <= 200:
            raise ValueError('Choose at least one replacement item (maximum 200 per group).')
        originals, order_ids = {}, set()
        for original in originals_raw:
            if not isinstance(original, dict):
                raise ValueError('Invalid original selection.')
            rid = positive_int64(original.get('request_line_id'), 'Original line')
            if rid not in by_id or rid in used or rid in originals:
                raise ValueError('Each original must belong to this request and appear in one group only.')
            line = by_id[rid]
            if line.operations_entry is None:
                raise ValueError('Collective PO replacements require canonical Sales Order line relationships.')
            qty = positive_int64(original.get('qty_to_satisfy'), 'Quantity to Satisfy')
            if qty > int(line.requested_qty):
                raise ValueError(f'Original line {line.operations_entry.line_number}: Quantity to Satisfy exceeds the request.')
            originals[rid] = qty
            order_ids.add(int(line.operations_entry.operations_order_id))
        if len(order_ids) != 1:
            raise ValueError('A replacement group cannot contain unrelated POs.')
        owner = min(originals)
        used.update(originals)
        owners.update({rid: owner for rid in originals})
        seen_items, seen_sources, children, items = set(), set(), [], []
        for item_raw in items_raw:
            if not isinstance(item_raw, dict):
                raise ValueError('Invalid replacement item.')
            iid = positive_int64(item_raw.get('item_id'), 'Replacement Item')
            qty = positive_int64(item_raw.get('quantity'), 'Replacement Quantity')
            if iid in seen_items:
                raise ValueError('Combine repeated replacement items into one row.')
            seen_items.add(iid)
            raw_allocations = item_raw.get('allocations')
            if not isinstance(raw_allocations, list) or not 1 <= len(raw_allocations) <= 1000:
                raise ValueError('Select exact Batch / Location quantities for every replacement item.')
            allocations = []
            for source in raw_allocations:
                if not isinstance(source, dict):
                    raise ValueError('Invalid stock selection.')
                sid = positive_int64(source.get('allocation_id'), 'Inventory source')
                amount = positive_int64(source.get('quantity'), 'Stock Quantity')
                if sid in seen_sources:
                    raise ValueError('An exact stock source may appear only once within a replacement group.')
                seen_sources.add(sid)
                allocations.append({'allocation_id': sid, 'quantity': amount})
            if sum(a['quantity'] for a in allocations) != qty:
                raise ValueError('Batch / Location quantities must equal Replacement Quantity.')
            children.append({'item_id': iid, 'physical_qty': qty, 'allocations': allocations})
            items.append({'item_id': iid, 'quantity': qty, 'mappings': []})
        original_items = {int(by_id[rid].item_id) for rid in originals}
        explicit_replacement = raw.get("preparation_method") == "REPLACEMENT"
        if not explicit_replacement and len(original_items) == 1 and seen_items == original_items:
            # Identical canonical products have known identical units, unlike
            # arbitrary substitutes. Do not overstate coverage even in a group.
            if sum(c['physical_qty'] for c in children) != sum(originals.values()):
                raise ValueError('When supplying only the original item, physical Quantity must equal Quantity to Satisfy.')
        if sum(c['physical_qty'] for c in children) > MAX_BIGINT:
            raise ValueError('The group physical quantity exceeds the supported range.')
        for rid, qty in sorted(originals.items()):
            decisions.append({'request_line_id': rid, 'original_qty_consumed': qty,
                              'preparation_method': 'REPLACEMENT' if explicit_replacement else None,
                              'fulfillments': children if rid == owner else []})
        plans.append({'position': position, 'order_id': next(iter(order_ids)), 'originals': originals,
                      'items': items, 'mapping_mode': 'COLLECTIVE', 'owner_request_line_id': owner,
                      'remarks': 'Collective proposal: original coverage and physical quantities are recorded separately; no conversion ratio is assumed.'})
    return decisions, plans, owners
