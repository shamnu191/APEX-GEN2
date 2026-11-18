"""Explicit substitution equivalence, projected into the canonical offer rows.

Group records are audit lineage only. Inventory reservations remain exclusively
in DeliveryRequestOfferAllocationLine and become ordinary Booking allocations.
"""
from collections import defaultdict
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.revision_models import (
    DeliveryReplacementGroup, DeliveryReplacementOriginal, DeliveryReplacementItem, DeliveryReplacementMapping,
)


def _qty(value, label):
    raw = str(value or '').strip()
    if not raw.isascii() or not raw.isdigit() or not 0 < int(raw) <= 9223372036854775807:
        raise ValueError(f'{label} must be a positive whole number.')
    return int(raw)


def _expand_explicit_group_payload(payload, request_lines):
    groups = payload.get('groups') or []
    if not isinstance(groups, list) or len(groups) > 2000:
        raise ValueError('Replacement groups are invalid.')
    if not isinstance(payload.get('lines') or [],list):raise ValueError('Response lines must be a list.')
    by_id = {int(row.id): row for row in request_lines}
    used_originals = set()
    normalized_groups, decisions = [], list(payload.get('lines') or [])
    for position, group in enumerate(groups, 1):
        if not isinstance(group, dict) or group.get('equivalence_confirmed') is not True:
            raise ValueError('Confirm the explicit substitution mapping; unlike products are not automatically equivalent.')
        remarks = str(group.get('equivalence_remarks') or '').strip()
        if not remarks or len(remarks) > 2000:
            raise ValueError('Explain the substitution equivalence (up to 2,000 characters).')
        for field in ('originals','items'):
            if not isinstance(group.get(field),list) or not 1 <= len(group[field]) <= (2000 if field == 'originals' else 200):raise ValueError('Invalid group entries.')
            if any(not isinstance(entry,dict) for entry in group[field]):raise ValueError('Invalid group entry.')
        originals = {}
        for entry in group.get('originals') or []:
            rid = _qty(entry.get('request_line_id'), 'Original line')
            if rid not in by_id or rid in originals or rid in used_originals:
                raise ValueError('An original line is duplicated or does not belong to this Delivery Request.')
            line = by_id[rid]
            if line.operations_entry is None:
                raise ValueError('Group replacement requires original Sales Order lines.')
            qty = _qty(entry.get('qty_to_satisfy'), 'Quantity to Satisfy')
            if qty > int(line.requested_qty):
                raise ValueError('Quantity to Satisfy cannot exceed the original requested quantity.')
            originals[rid] = qty
        if not originals:
            raise ValueError('Select at least one original item.')
        order_ids = {int(by_id[rid].operations_entry.operations_order_id) for rid in originals}
        if len(order_ids) != 1:
            raise ValueError('A replacement group must belong to exactly one PO.')
        used_originals.update(originals)
        fulfilled, children, seen_items, prepared_items = defaultdict(int), defaultdict(list), set(), []
        for item in group.get('items') or []:
            for field in ('allocations','mappings'):
                if not isinstance(item.get(field),list) or len(item[field])>2000 or any(not isinstance(entry,dict) for entry in item[field]):raise ValueError('Invalid allocation or mapping.')
            iid = _qty(item.get('item_id'), 'Replacement Item')
            if iid in seen_items:
                raise ValueError('Combine duplicate replacement items into one row.')
            seen_items.add(iid)
            quantity = _qty(item.get('quantity'), 'Replacement Quantity')
            allocations, seen_sources = [], set()
            for allocation in item.get('allocations') or []:
                aid = _qty(allocation.get('allocation_id'), 'Stock source')
                if aid in seen_sources:
                    raise ValueError('A stock source occurs twice in the same replacement item.')
                seen_sources.add(aid)
                allocations.append([aid, _qty(allocation.get('quantity'), 'Stock quantity')])
            if sum(qty for _, qty in allocations) != quantity:
                raise ValueError('Batch / Location quantities must equal Replacement Quantity.')
            mappings, mapped_qty, seen_mappings = [], 0, set()
            for mapping in item.get('mappings') or []:
                rid = _qty(mapping.get('request_line_id'), 'Mapped original')
                if rid not in originals or rid in seen_mappings:
                    raise ValueError('Each replacement-to-original mapping must be unique and reference a selected original.')
                seen_mappings.add(rid)
                physical = _qty(mapping.get('physical_qty'), 'Mapped replacement quantity')
                satisfied = _qty(mapping.get('satisfied_qty'), 'Original quantity satisfied')
                fulfilled[rid] += satisfied
                mapped_qty += physical
                mapped_sources, outstanding = [], physical
                for source in allocations:
                    take = min(source[1], outstanding)
                    if take:
                        mapped_sources.append({'allocation_id':source[0], 'quantity':take})
                        source[1] -= take
                        outstanding -= take
                if outstanding:
                    raise ValueError('Mapped replacement quantity exceeds its selected stock.')
                children[rid].append({'item_id':iid,'physical_qty':physical,'allocations':mapped_sources})
                mappings.append({'request_line_id':rid,'physical_qty':physical,'satisfied_qty':satisfied})
            if mapped_qty != quantity:
                raise ValueError('Map every replacement unit explicitly to its original requirement.')
            prepared_items.append({'item_id':iid,'quantity':quantity,'mappings':mappings})
        if not prepared_items:
            raise ValueError('Add at least one replacement item.')
        for rid, qty in originals.items():
            if fulfilled[rid] != qty:
                raise ValueError(f'Original line {rid}: mapped satisfaction must total Quantity to Satisfy ({qty:,}).')
            decisions.append({'request_line_id':rid,'original_qty_consumed':qty,'fulfillments':children[rid]})
        normalized_groups.append({'position':position,'order_id':next(iter(order_ids)),'originals':originals,'items':prepared_items,'remarks':remarks})
    return {**payload,'lines':decisions}, normalized_groups


def expand_group_payload(payload, request_lines):
    if payload.get('workflow') == 'STOCK_RESPONSE_V2':
        from .stock_response_rules import compile_stock_response
        return compile_stock_response(payload, request_lines)
    raw = payload.get('groups') or []
    if raw and any(isinstance(g, dict) and g.get('mapping_mode') == 'COLLECTIVE' for g in raw):
        from .group_rules import normalize_collective_groups
        decisions, plans, _owners = normalize_collective_groups(raw, request_lines)
        lines = payload.get('lines') or []
        if not isinstance(lines, list):
            raise ValueError('Response lines must be a list.')
        return {**payload, 'lines': lines + decisions}, plans
    # Preserve older already-open clients and historical explicit mappings.
    return _expand_explicit_group_payload(payload, request_lines)


def persist_groups(offer, groups, actor_id):
    """Batch-insert normalized lineage; no per-item database lookup or flush."""
    prepared=[]
    for data in groups:
        group = DeliveryReplacementGroup(offer_id=offer.id,version=offer.version,position=data['position'],
            operations_order_id=data['order_id'],confirmed_by_user_id=actor_id,equivalence_remarks=data['remarks'],
            mapping_mode=data.get('mapping_mode','EXPLICIT'),allocation_owner_request_line_id=data.get('owner_request_line_id'))
        prepared.append((group,data))
    if not prepared:return {}
    db.session.add_all([group for group,_ in prepared]);db.session.flush()
    originals_by_group, items_with_data = {}, []
    for group,data in prepared:
        originals_by_group[group.id]={rid:DeliveryReplacementOriginal(group_id=group.id,request_line_id=rid,qty_to_satisfy=qty) for rid,qty in data['originals'].items()}
        for row in data['items']:
            items_with_data.append((DeliveryReplacementItem(group_id=group.id,item_id=row['item_id'],quantity=row['quantity']),row))
    db.session.add_all([original for rows in originals_by_group.values() for original in rows.values()])
    db.session.add_all([item for item,_ in items_with_data]);db.session.flush()
    db.session.add_all([DeliveryReplacementMapping(original_id=originals_by_group[item.group_id][mapping['request_line_id']].id,
        replacement_id=item.id,physical_qty=mapping['physical_qty'],satisfied_qty=mapping['satisfied_qty'])
        for item,data in items_with_data for mapping in data['mappings']])
    return {rid:group for group,data in prepared for rid in data['originals']}
