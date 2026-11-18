"""Validate an unsent Warehouse draft for a read-only batch-summary PDF.

Source identities, Item IDs, quantities and selected Batch/Location rows are
checked against canonical PostgreSQL relationships. Never writes or commits.
"""
from __future__ import annotations
from collections import defaultdict
from types import SimpleNamespace

from .group_rules import positive_int64
from .stock_response_rules import compile_stock_response
from .batch_details import selected_batch_details


def draft_pdf_comparisons(request_lines, payload, allocations_by_id, items_by_id, *, is_private=False):
    if not isinstance(payload, dict):
        raise ValueError('The Warehouse draft format is invalid.')
    by_id = {int(line.id): line for line in request_lines}
    from .stock_response_rules import clear_unable_draft_selections
    payload, _cleanup = clear_unable_draft_selections(payload, request_lines)
    # PRIVATE has no Sales PO relationship and cannot manufacture a collective
    # PO group. Its existing line/physical-quantity contract is validated first.
    if is_private:
        from .offer_services import _normalize_offer_payload
        if payload.get('groups') or payload.get('suggestions'):
            raise ValueError('Private drafts require independent item responses with selected stock.')
        normalized = _normalize_offer_payload(payload, set(by_id), is_private=True)
        for decision in normalized:
            rid = int(decision['request_line_id'])
            if int(decision.get('original_qty_consumed') or 0) > int(by_id[rid].requested_qty):
                raise ValueError('Selected Private stock exceeds the requested quantity.')
            for child in decision['fulfillments']:
                child['allocations'] = [{'allocation_id': aid, 'quantity': qty}
                                        for aid, qty in child['allocations']]
        compiled, plans = {**payload, 'lines': normalized, 'suggestions': []}, []
        exact_by_line = {int(decision['request_line_id']): sum(
            int(child['physical_qty']) for child in decision['fulfillments']
            if int(child['item_id']) == int(by_id[int(decision['request_line_id'])].item_id))
            for decision in normalized}
    else:
        if payload.get('workflow') != 'STOCK_RESPONSE_V2':
            raise ValueError('The Warehouse draft format is invalid.')
        # Validate original quantities, group ownership, every requested line
        # and exact batch selected totals before rendering.
        compiled, plans = compile_stock_response(payload, request_lines)
        exact_by_line = {int(row['request_line_id']): sum(int(a['quantity']) for a in row['allocations'])
                         for row in payload.get('original_stock', [])}
    by_group = {}
    ordered = {}
    for plan in plans:
        originals = {int(rid) for rid in plan['originals']}
        key = ('group',int(plan['owner_request_line_id']))
        ordered[key] = {'originals': [], 'items': [], 'collective': len(originals)>1,
                        'partial_scope':False, 'status':'DRAFT · Replacement Proposed',
                        'warning': 'Substitute stock requires requester authorization; different products are not automatically equivalent.',
                        'remarks':'', 'status_class':''}
        by_group.update({rid:key for rid in originals})
    for rid in by_id:
        if rid not in by_group:
            ordered[('line',rid)]={'originals': [], 'items': [], 'collective':False,
                'partial_scope':False,'status':'DRAFT','warning':'','remarks':'','status_class':''}

    selected_qty = defaultdict(int)

    def physical_group(raw,kind):
        iid = positive_int64(raw.get('item_id'), 'Stock Item')
        if iid not in items_by_id:
            raise ValueError('One selected Item is missing from Item Master.')
        records = []
        allocated = 0
        # One real batch may supply several independent request lines. Reject
        # duplicates inside this item only; aggregate all line usage below and
        # let the route check that total against live eligible availability.
        shown = set()
        for row in raw['allocations']:
            source_id = positive_int64(row.get('allocation_id'), 'Stock source')
            amount = positive_int64(row.get('quantity'), 'Selected Batch Quantity')
            source = allocations_by_id.get(source_id)
            if source is None or int(source.receipt.item_id) != iid:
                raise ValueError('A stock source does not belong to its proposed Item.')
            if source_id in shown:
                raise ValueError('A stock source must occur only once within each proposed item.')
            shown.add(source_id)
            selected_qty[source_id] += amount
            allocation = SimpleNamespace(inventory_receipt=source.receipt,
                inventory_allocation_id=source_id,location=source.location,
                location_id=source.location_id,allocated_qty=amount)
            records.extend(selected_batch_details([allocation]))
            allocated += amount
        if allocated != int(raw['physical_qty']):
            raise ValueError('Selected draft Batch Quantity does not match the proposed Item total.')
        return {'item':items_by_id[iid],'item_id':iid,'quantity':allocated,'kind':kind,
                'batch_details':records,'allocations':[], 'suggestion_only':False}

    for decision in compiled['lines']:
        rid = int(decision['request_line_id'])
        line = by_id[rid]
        group = ordered[by_group.get(rid,('line',rid))]
        proposed = int(decision.get('original_qty_consumed',0) or 0)
        kind = decision.get('disposition')
        original_exact = exact_by_line.get(rid,0)
        for child in decision.get('fulfillments',[]):
            group['items'].append(physical_group(child,'Original Stock' if int(child['item_id'])==int(line.item_id) else 'Replacement Stock Proposed'))
        group['originals'].append({'line':line,'covered':proposed if proposed else None,
            'original_stock_covered':original_exact,
            'substitution_proposed':max(0,proposed-original_exact),
            'unsatisfied':max(0,int(line.requested_qty)-proposed)})
        if kind == 'UNABLE_TO_SUPPLY':
            group['status']='DRAFT · Unable to Supply'
            group['remarks']=str(decision.get('unable_remark') or '')
    # In a group, only the physical owner contains fulfillment children, so
    # each actual Batch/Location source is emitted exactly once.
    for suggestion in compiled.get('suggestions',[]):
        rid=int(suggestion['request_line_id'])
        group=ordered[by_group.get(rid,('line',rid))]
        iid=int(suggestion['item_id'])
        if iid not in items_by_id:
            raise ValueError('A suggested Item no longer exists.')
        group['items'].append({'item':items_by_id[iid],'item_id':iid,'quantity':int(suggestion['quantity']),
            'kind':'Suggestion Only · Not Allocated','batch_details':[], 'suggestion_only':True})
        group['warning']='Suggestion-only quantities are not selected stock, holds, or fulfillment.'
    return list(ordered.values()),dict(selected_qty)
