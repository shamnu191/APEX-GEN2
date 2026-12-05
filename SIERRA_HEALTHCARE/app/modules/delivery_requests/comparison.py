"""Read-only, scoped Warehouse proposal comparisons; no SQL or stock writes.

Every original requirement and physical item appears once. Collective baskets
are not zipped into invented one-to-one conversion relationships.
"""
from collections import OrderedDict, defaultdict


def proposal_comparison(visible_lines, offer_by_line, suggestions=()):
    visible_lines = tuple(visible_lines)
    visible_ids = {int(line.id) for line in visible_lines}
    request_by_id = {int(line.id): line for line in visible_lines}
    grouped, all_by_group = OrderedDict(), {}
    for proposed in offer_by_line.values():
        gid = getattr(proposed, "replacement_group_id", None)
        group = getattr(proposed, "replacement_group", None)
        if gid and group is not None and group.mapping_mode == "COLLECTIVE":
            all_by_group.setdefault(int(gid), []).append(proposed)
    for line in visible_lines:
        proposed = offer_by_line.get(int(line.id))
        gid = getattr(proposed, "replacement_group_id", None)
        collective = bool(gid and int(gid) in all_by_group)
        key = ("group", int(gid)) if collective else ("line", int(line.id))
        if key not in grouped:
            members = all_by_group.get(int(gid), []) if collective else ([proposed] if proposed else [])
            full_scope = all(int(row.delivery_request_line_id) in visible_ids for row in members)
            owner = next((row for row in members if not row.fulfillment_owner_line_id), None)
            proposed_items = [dict(item) for item in owner.fulfillment_groups] if owner and full_scope else []
            explicit_replacement = any(getattr(member, "preparation_method", None) == "REPLACEMENT" for member in members)
            exact, exact_items = defaultdict(int), defaultdict(int)
            if collective and full_scope:
                group = proposed.replacement_group
                for item in getattr(group, "items", []):
                    for mapping in getattr(item, "mappings", []):
                        rid = int(mapping.original.request_line_id)
                        original = request_by_id.get(rid)
                        if original is not None and int(item.item_id) == int(original.item_id) and int(mapping.physical_qty) == int(mapping.satisfied_qty):
                            exact[rid] += int(mapping.physical_qty)
                            exact_items[int(item.item_id)] += int(mapping.physical_qty)
                # Historical exact-original groups created by the former UI.
                if not exact and not explicit_replacement:
                    need = defaultdict(int)
                    for member in members:
                        original = request_by_id.get(int(member.delivery_request_line_id))
                        if original is not None:
                            need[int(original.item_id)] += int(member.original_qty_consumed)
                    actual = {int(item["item_id"]): int(item["quantity"]) for item in proposed_items}
                    if dict(need) == actual:
                        for member in members:
                            rid = int(member.delivery_request_line_id)
                            exact[rid] = int(member.original_qty_consumed)
                        exact_items.update(actual)
            elif owner and not collective and not explicit_replacement:
                for item in proposed_items:
                    if int(item["item_id"]) == int(line.item_id):
                        exact[int(line.id)] += int(item["quantity"])
                        exact_items[int(item["item_id"])] += int(item["quantity"])
            for item in proposed_items:
                original_qty = exact_items[int(item["item_id"])]
                item["original_stock_qty"] = original_qty
                item["kind"] = "Original Stock" if original_qty == int(item["quantity"]) else "Original + Replacement Stock" if original_qty else "Replacement Proposed"
            unable = bool(proposed and proposed.is_unable_to_supply)
            replacement = explicit_replacement or bool(collective and any(int(member.original_qty_consumed) > exact[int(member.delivery_request_line_id)] for member in members))
            from .declared_coverage import group_coverage_is_declared
            declared_coverage = bool(collective and full_scope and group_coverage_is_declared(
                proposed.replacement_group, members, request_by_id, visible_ids))
            if unable:
                status = ("Not selected" if proposed.unable_remark == "Not selected for this Warehouse response."
                          else "Unable to Supply")
            elif not proposed:
                status = "Awaiting Warehouse"
            elif replacement:
                status = "Collective Proposal" if len(members) > 1 else "Replacement Proposed"
            elif proposed_items and all(item["kind"] == "Original Stock" for item in proposed_items):
                status = "Original Stock" if all(int(member.original_qty_consumed) == int(request_by_id[int(member.delivery_request_line_id)].requested_qty) for member in members) else "Partial Original Stock"
            else:
                status = "Replacement Proposed"
            grouped[key] = {"originals": [], "items": proposed_items, "collective": collective,
                "declared_coverage": declared_coverage,
                "status": status, "status_class": "status-tone-unable" if unable and status != "Not selected" else "",
                "remarks": proposed.unable_remark if unable else "", "partial_scope": not full_scope,
                "exact_by_line": dict(exact),
                "warning": "This collective proposal includes lines outside your current scope; its stock basket is not shown." if not full_scope else
                    "Replacement coverage is proposed collectively; no item-by-item conversion ratio is implied." if replacement else ""}
        covered = int(proposed.original_qty_consumed) if proposed and proposed.is_stock_proposed else (0 if proposed and proposed.is_unable_to_supply else None)
        exact = grouped[key]["exact_by_line"].get(int(line.id), 0)
        grouped[key]["originals"].append({"line": line, "covered": covered,
            "original_stock_covered": exact, "substitution_proposed": max(0, covered - exact) if covered is not None else 0,
            "unsatisfied": max(0, int(line.requested_qty) - (covered or 0)) if proposed else None})
    for suggestion in suggestions:
        rid = int(suggestion.request_line_id)
        if rid not in visible_ids:
            continue
        target = next((g for g in grouped.values() if any(int(o['line'].id) == rid for o in g['originals'])),None)
        if target is None or target['partial_scope']:
            continue
        target['items'].append({'item':suggestion.replacement_item,'item_id':suggestion.replacement_item_id,
            'quantity':int(suggestion.suggested_qty),'kind':'Suggestion only · '+request_by_id[rid].item.item_code,
            'allocations':[],'suggestion_only':True,'remarks':suggestion.remarks or ''})
        target['status'] = 'Suggested Alternative / Stock Verification Required'
        target['warning'] = 'Suggestions have no allocated batches, no stock reservation and no confirmed coverage. Warehouse must validate stock before Booking.'
        if suggestion.remarks:
            target['remarks'] = (target['remarks']+'; ' if target['remarks'] else '') + suggestion.remarks
    from .batch_details import attach_selected_batches
    return attach_selected_batches(list(grouped.values()))


def requester_comparison(groups):
    """Project scoped, selected proposal batches for requester HTML/PDF.

    Receipt, allocation, location and procurement lineage stays internal. Use
    fresh dictionaries so the shared Warehouse comparison is never mutated.
    """
    group_fields = ('originals', 'collective', 'status', 'status_class', 'remarks',
                    'partial_scope', 'warning')
    item_fields = ('item', 'item_id', 'quantity', 'kind', 'original_stock_qty', 'suggestion_only', 'remarks')
    batch_fields = ('batch', 'mfg_date', 'exp_date', 'selected_qty')
    result = []
    for group in groups:
        public = {key: group[key] for key in group_fields if key in group}
        public['items'] = []
        if not group.get('partial_scope'):
            for item in group['items']:
                entry = {key: item[key] for key in item_fields if key in item}
                entry['batch_details'] = [
                    {key: batch.get(key) for key in batch_fields}
                    for batch in item.get('batch_details', ())
                ]
                public['items'].append(entry)
        result.append(public)
    return result
