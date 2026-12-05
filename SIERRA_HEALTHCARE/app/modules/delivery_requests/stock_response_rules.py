"""Compile the Warehouse stock-response editor into existing canonical records.

No database/stock mutation occurs here. Exact original-stock coverage is derived
from batch quantities, never trusted from a browser Quantity-to-Satisfy input. A
collective basket retains one physical owner. Existing relational group mappings
record its exact-original contributions; the remaining coverage is explicitly a
substitution proposal, not a conversion ratio. No additional schema is needed.
"""
from collections import defaultdict
from copy import deepcopy
from .group_rules import MAX_BIGINT, normalize_collective_groups, positive_int64
from .validation_errors import line_validation_error
from .request_quantities import response_requested_quantity

WORKFLOW = "STOCK_RESPONSE_V2"
MAX_LINES = 2000


def _rows(value, label, maximum=MAX_LINES):
    if not isinstance(value, list) or len(value) > maximum or any(not isinstance(row, dict) for row in value):
        raise ValueError(f"{label} is invalid (maximum {maximum} entries).")
    return value


def clear_unable_draft_selections(payload, request_lines):
    """Give an explicit Unable decision precedence over stale unsent choices.

    Only selections owned by canonical lines in this request can be cleared.
    Browser drafts reserve no stock. A persisted revision is reconciled by the
    locked offer service; immutable snapshots and finalized movements are never
    touched here. A shared collective basket cannot safely be divided by an
    invented ratio, so changing one member invalidates that basket as a whole.
    Other independent original/item drafts are preserved unchanged.
    """
    if not isinstance(payload, dict):
        raise ValueError("The Warehouse response is invalid.")
    cleaned = deepcopy(payload)
    by_id = {int(line.id): line for line in request_lines}
    v2 = cleaned.get("workflow") == WORKFLOW
    choices = _rows(cleaned.get("unable", []), "Unable-to-Supply decisions") if v2 else [
        row for row in _rows(cleaned.get("lines", []), "Response lines")
        if str(row.get("disposition") or "").upper() == "UNABLE_TO_SUPPLY"
    ]
    unable, reasons = set(), {}
    for row in choices:
        rid = positive_int64(row.get("request_line_id"), "Unable-to-Supply line")
        if rid not in by_id or rid in unable:
            raise ValueError("Every Unable-to-Supply line must uniquely belong to this Delivery Request.")
        reason = str(row.get("unable_remark") or "").strip()
        if not reason or len(reason) > 2000:
            raise line_validation_error("Unable to Supply requires a reason of up to 2,000 characters.", [rid], kind="unable_reason")
        unable.add(rid)
        reasons[rid] = reason
    cleanup = {"request_line_ids": sorted(unable), "shared_group_line_ids": [],
               "draft_stock_committed": False}
    if not unable:
        return cleaned, cleanup
    for key in ("original_stock", "preparation", "suggestions"):
        if key in cleaned:
            cleaned[key] = [row for row in _rows(cleaned[key], key.replace("_", " "))
                            if positive_int64(row.get("request_line_id"), "Original request line") not in unable]
    if "lines" in cleaned:
        remaining = []
        emitted = set()
        for row in _rows(cleaned["lines"], "Response lines"):
            rid = positive_int64(row.get("request_line_id"), "Response line")
            if rid not in unable:
                remaining.append(row)
            elif not v2 and rid not in emitted:
                remaining.append({"request_line_id": rid, "disposition": "UNABLE_TO_SUPPLY",
                                  "unable_remark": reasons[rid]})
                emitted.add(rid)
        cleaned["lines"] = remaining
    groups = []
    shared = set()
    for group in _rows(cleaned.get("groups", []), "Replacement groups", MAX_LINES):
        members = set()
        for original in _rows(group.get("originals", []), "Replacement originals"):
            rid = positive_int64(original.get("request_line_id"), "Original request line")
            if rid not in by_id:
                raise ValueError("Replacement original does not belong to this Delivery Request.")
            members.add(rid)
        if members & unable:
            shared.update(members - unable)
            continue
        groups.append(group)
    if "groups" in cleaned:
        cleaned["groups"] = groups
    cleanup["shared_group_line_ids"] = sorted(shared)
    return cleaned, cleanup


def _stock_item(raw, label):
    iid = positive_int64(raw.get("item_id"), f"{label} item")
    allocations, seen = [], set()
    for entry in _rows(raw.get("allocations"), f"{label} batches", 1000):
        aid = positive_int64(entry.get("allocation_id"), "Stock source")
        if aid in seen:
            raise ValueError("Each Batch / Location source must occur once within an item. Edit its selected quantity instead.")
        seen.add(aid)
        allocations.append({"allocation_id": aid, "quantity": positive_int64(entry.get("quantity"), "Batch quantity")})
    amount = sum(row["quantity"] for row in allocations)
    if not 0 < amount <= MAX_BIGINT:
        raise ValueError(f"{label}: select a positive supported quantity from eligible batches.")
    # Physical quantities are derived even when a browser supplies a stale total.
    return {"item_id": iid, "quantity": amount, "allocations": allocations}


def normalize_suggestions(payload, request_lines, decisions):
    by_id = {int(line.id): line for line in request_lines}
    covered = {int(d['request_line_id']): int(d.get('original_qty_consumed',0)) for d in decisions}
    result, seen = [], set()
    for row in _rows(payload.get('suggestions', []), 'Suggested alternatives'):
        rid = positive_int64(row.get('request_line_id'),'Suggestion original line')
        iid = positive_int64(row.get('item_id'),'Suggested Item')
        qty = positive_int64(row.get('quantity'),'Suggested quantity')
        if rid not in by_id or iid == int(by_id[rid].item_id):
            raise ValueError('A suggested alternative must belong to this request and differ from its original Item.')
        if (rid,iid) in seen:
            raise ValueError('This alternative is already suggested for the original Item. Edit its quantity instead.')
        if any(row.get(k) for k in ('allocations','allocation_id','batch','location_id','physical_qty')):
            raise ValueError('Suggestion-only alternatives cannot carry a fabricated batch, location or allocation.')
        remarks = str(row.get('remarks') or '').strip()
        if len(remarks) > 2000:
            raise ValueError('Suggestion remarks must be 2,000 characters or fewer.')
        uncovered = response_requested_quantity(by_id[rid]) - covered.get(rid,0)
        if uncovered <= 0:
            raise ValueError('This original Item is already covered by selected stock; no shortage remains for a suggestion.')
        # Suggested product units are NOT an original-item conversion/coverage.
        result.append({'request_line_id':rid,'item_id':iid,'quantity':qty,'uncovered_qty':uncovered,'remarks':remarks})
        seen.add((rid,iid))
    return result


def validate_preparation(payload, request_lines, decisions, suggestions):
    """Validate optional draft planning without treating it as supplied stock.

    Old saved replies/clients do not contain planning and remain compatible.
    The service separately revalidates live PO remaining and eligible inventory.
    Planning itself is transient UI state; it creates no row, hold or movement.
    """
    if "preparation" not in payload:
        return
    by_id = {int(line.id): line for line in request_lines}
    planned = {}
    for row in _rows(payload["preparation"], "Requested-item preparation"):
        rid = positive_int64(row.get("request_line_id"), "Preparation original line")
        amount = positive_int64(row.get("quantity"), "Quantity to Prepare")
        if rid not in by_id or rid in planned:
            raise ValueError("Each preparation row must reference a unique original in this request.")
        if amount > response_requested_quantity(by_id[rid]):
            raise ValueError("Quantity to Prepare exceeds the requested quantity.")
        planned[rid] = amount
    if not planned:
        if not suggestions and all(row.get("disposition") == "UNABLE_TO_SUPPLY" for row in decisions):
            return
        raise ValueError("Select at least one requested item and Quantity to Prepare.")
    for row in decisions:
        amount = int(row.get("original_qty_consumed", 0))
        if amount > planned.get(int(row["request_line_id"]), 0):
            raise ValueError("Selected original/replacement coverage exceeds Quantity to Prepare.")
    if any(int(row["request_line_id"]) not in planned for row in suggestions):
        raise ValueError("Select the suggested original item and Quantity to Prepare first.")


def compile_stock_response(payload, request_lines):
    """Return legacy-compatible decisions and normalized group plans.

    For an item supplied from both original stock and a replacement basket,
    original_qty_consumed = exact original stock + explicit substitution coverage.
    The stock basket is reserved once; exact-original mappings retain each
    request-line relationship. The group contains no assumed unit conversion.
    """
    payload, _cleanup = clear_unable_draft_selections(payload, request_lines)
    by_id = {int(line.id): line for line in request_lines}
    if not by_id:
        raise ValueError("The Delivery Request has no original items.")
    direct = {}
    for row in _rows(payload.get("original_stock", []), "Original stock"):
        rid = positive_int64(row.get("request_line_id"), "Original request line")
        if rid not in by_id or rid in direct:
            raise ValueError("Each original-stock entry must reference one unique line in this Delivery Request.")
        item = _stock_item(row, "Original stock")
        if item["item_id"] != int(by_id[rid].item_id):
            raise ValueError("Supply Original Item must use the exact requested item. Use the replacement workflow for a substitute.")
        if item["quantity"] > response_requested_quantity(by_id[rid]):
            raise line_validation_error("Original stock exceeds the requested quantity.", [rid], kind="quantity")
        item["preparation_method"] = "ORIGINAL" if row.get("preparation_method") == "ORIGINAL" else None
        direct[rid] = item

    raw_groups = deepcopy(_rows(payload.get("groups", []), "Replacement groups", MAX_LINES))
    for group in raw_groups:
        group["mapping_mode"] = "COLLECTIVE"
        group["items"] = [_stock_item(row, "Replacement stock") for row in _rows(group.get("items"), "Replacement items")]
        for original in _rows(group.get("originals"), "Replacement originals"):
            rid = positive_int64(original.get("request_line_id"), "Original request line")
            if rid not in by_id:
                raise ValueError("Replacement original does not belong to this Delivery Request.")
            substitute = positive_int64(original.get("qty_to_satisfy"), "Quantity to Satisfy")
            covered = direct.get(rid, {}).get("quantity", 0)
            full_coverage = group.get("coverage_includes_original") is True
            if full_coverage and covered > substitute:
                raise line_validation_error("Covered Quantity cannot be less than selected original stock.", [rid], kind="quantity_to_satisfy")
            total = substitute if full_coverage else covered + substitute
            if total > response_requested_quantity(by_id[rid]):
                raise line_validation_error("Replacement Quantity to Satisfy exceeds the uncovered requirement after selected original stock.", [rid], kind="quantity_to_satisfy")
        if group.get("preparation_method") != "REPLACEMENT" and len(group.get("originals", [])) == 1:
            rid = int(group["originals"][0]["request_line_id"])
            if any(item["item_id"] == int(by_id[rid].item_id) for item in group["items"]):
                raise ValueError("Add the exact requested item through Supply Original Item; replacement coverage is only for substitutes.")

    _unused, plans, owners = normalize_collective_groups(raw_groups, request_lines) if raw_groups else ([], [], {})
    decisions = []
    for plan, raw in zip(plans, raw_groups, strict=True):
        plan['original_only_stock_proposal'] = raw.get('original_only_stock_proposal') is True
        merged = {}
        def add_item(item, original_id=None):
            iid = int(item["item_id"])
            target = merged.setdefault(iid, {"item_id": iid, "quantity": 0, "allocations": {}, "mappings": []})
            target["quantity"] += int(item["quantity"])
            for allocation in item["allocations"]:
                aid, qty = int(allocation["allocation_id"]), int(allocation["quantity"])
                target["allocations"][aid] = target["allocations"].get(aid, 0) + qty
            if original_id is not None:
                target["mappings"].append({"request_line_id": original_id, "physical_qty": int(item["quantity"]), "satisfied_qty": int(item["quantity"])})
        for rid in plan["originals"]:
            if rid in direct:
                add_item(direct[rid], rid)
                if raw.get("coverage_includes_original") is not True:
                    plan["originals"][rid] += direct[rid]["quantity"]
        for item in raw["items"]:
            add_item(item)
        if sum(item["quantity"] for item in merged.values()) > MAX_BIGINT:
            raise ValueError("The physical group quantity exceeds the supported range.")
        owner = plan["owner_request_line_id"]
        children = [{"item_id": iid, "physical_qty": item["quantity"], "allocations": [{"allocation_id": aid, "quantity": qty} for aid, qty in sorted(item["allocations"].items())]} for iid, item in merged.items()]
        plan["items"] = [{"item_id": iid, "quantity": item["quantity"], "mappings": item["mappings"]} for iid, item in merged.items()]
        plan["original_stock_sources"] = {rid: deepcopy(direct[rid]["allocations"]) for rid in plan["originals"] if rid in direct}
        plan["remarks"] = "Original-stock contributions are mapped at identical item quantities. Remaining original coverage is a collective substitution proposal; no conversion ratio is assumed."
        if raw.get("coverage_includes_original") is True:
            from .declared_coverage import DECLARED_GROUP_REMARKS
            plan["remarks"] = DECLARED_GROUP_REMARKS
        for rid, covered in sorted(plan["originals"].items()):
            decisions.append({"request_line_id": rid, "original_qty_consumed": covered,
                "preparation_method": "REPLACEMENT" if raw.get("preparation_method") == "REPLACEMENT" else None,
                "fulfillments": children if rid == owner else []})

    for rid, item in direct.items():
        if rid not in owners:
            decisions.append({"request_line_id": rid, "original_qty_consumed": item["quantity"], "preparation_method": item.get("preparation_method"), "fulfillments": [{"item_id": item["item_id"], "physical_qty": item["quantity"], "allocations": item["allocations"]}]})
    answered = {row["request_line_id"] for row in decisions}
    for row in _rows(payload.get("unable", []), "Unable-to-Supply decisions"):
        rid = positive_int64(row.get("request_line_id"), "Unable-to-Supply line")
        reason = str(row.get("unable_remark") or "").strip()
        if rid not in by_id or rid in answered:
            raise ValueError("An Unable-to-Supply line is duplicated, already supplied, or not part of this request.")
        if not reason or len(reason) > 2000:
            raise ValueError("Unable to Supply requires a reason of up to 2,000 characters.")
        decisions.append({"request_line_id": rid, "disposition": "UNABLE_TO_SUPPLY", "unable_remark": reason})
        answered.add(rid)
    suggestions = normalize_suggestions(payload, request_lines, decisions)
    for row in suggestions:
        rid = row['request_line_id']
        if rid not in answered:
            decisions.append({'request_line_id':rid,'disposition':'SUGGESTED'})
            answered.add(rid)
    if answered != set(by_id):
        raise line_validation_error("Add original/replacement stock or an Unable-to-Supply reason for every requested item.", set(by_id) - answered, kind="decision")
    validate_preparation(payload, request_lines, decisions, suggestions)
    return {**payload, "lines": decisions, "suggestions": suggestions}, plans


def editor_stock_response(editor, request_lines):
    """Decode canonical saved proposals into independent per-line editor state.

    Identical product stock held by a collective owner is pooled for that
    group's canonical source allocations. Exact per-original quantities are
    retained through relational mappings; no substitution ratio is generated.
    """
    by_id = {str(line.id): line for line in request_lines}
    result = {"original_stock": [], "groups": [], "unable": [], "warnings": [], "suggestions": deepcopy(editor.get("suggestions",[]))}
    saved = {str(row["request_line_id"]): row for row in editor.get("lines", [])}
    used = set()

    def identity(item):
        return {"item_id": str(item["item_id"]), "item": deepcopy(item.get("item") or {})}

    def pools_for(lines):
        pools = {}
        for line in lines:
            for child in line.get("fulfillments", []):
                iid = str(child["item_id"])
                pool = pools.setdefault(iid, {**identity(child), "allocations": {}})
                for source in child.get("allocations", []):
                    aid = str(source["allocation_id"])
                    previous = pool["allocations"].get(aid, {})
                    pool["allocations"][aid] = {**deepcopy(source), "allocation_id": aid, "quantity": str(int(source["quantity"]) + int(previous.get("quantity", 0)))}
        return pools

    def take(pool, amount, preferred=None):
        selected, remaining = [], amount
        # Exact original source attribution is retained in normalized immutable
        # revision allocation rows, including identical items on multiple PO lines.
        if preferred is not None:
            for choice in preferred:
                aid = str(choice["allocation_id"])
                quantity = int(choice["quantity"])
                source = pool["allocations"].get(aid)
                if source is None or not 0 < quantity <= min(remaining, int(source["quantity"])):
                    raise ValueError("Saved original Batch / Location attribution is inconsistent; no selection was discarded.")
                selected.append({**source, "quantity": str(quantity)})
                source["quantity"] = str(int(source["quantity"]) - quantity)
                remaining -= quantity
            if remaining:
                raise ValueError("Saved original batch selections do not total their recorded coverage.")
            return selected
        for aid in sorted(pool["allocations"], key=int):
            source = pool["allocations"][aid]
            qty = min(remaining, int(source["quantity"]))
            if qty:
                selected.append({**source, "quantity": str(qty)})
                source["quantity"] = str(int(source["quantity"]) - qty)
                remaining -= qty
        if remaining:
            raise ValueError("Saved original-stock lineage is inconsistent. No draft selections were discarded.")
        return selected

    for group in editor.get("groups", []):
        rids = [str(row["request_line_id"]) for row in group["originals"]]
        members = [saved[rid] for rid in rids if rid in saved]
        if len(members) != len(rids):
            raise ValueError("Saved replacement group contains a missing request line.")
        used.update(rids)
        pools = pools_for(members)
        explicit_replacement = all(member.get('preparation_method') == 'REPLACEMENT' for member in members)
        if explicit_replacement:
            result['groups'].append({'mapping_mode': 'COLLECTIVE', 'preparation_method': 'REPLACEMENT',
                'coverage_includes_original': True, 'originals': deepcopy(group['originals']),
                'items': [{**identity(pool), 'quantity': str(sum(int(a['quantity']) for a in pool['allocations'].values())),
                    'allocations': list(pool['allocations'].values())} for pool in pools.values()]})
            continue
        exact = defaultdict(int)
        if group.get("mapping_mode") == "COLLECTIVE":
            for item in group["items"]:
                for mapping in item.get("mappings", []):
                    rid = str(mapping["request_line_id"])
                    if rid in by_id and str(item["item_id"]) == str(by_id[rid].item_id) and int(mapping["physical_qty"]) == int(mapping["satisfied_qty"]):
                        exact[rid] += int(mapping["physical_qty"])
        # Earlier UI classified even identical original-only selections as a
        # collective replacement. Recognize exact identity, never a raw-unit ratio.
        if not exact:
            needed = defaultdict(int)
            for original in group["originals"]:
                needed[str(by_id[str(original["request_line_id"])].item_id)] += int(original["qty_to_satisfy"])
            totals = {iid: sum(int(a["quantity"]) for a in pool["allocations"].values()) for iid, pool in pools.items()}
            if dict(needed) == totals:
                exact.update({str(o["request_line_id"]): int(o["qty_to_satisfy"]) for o in group["originals"]})
        replacements = []
        for original in group["originals"]:
            rid, covered = str(original["request_line_id"]), int(original["qty_to_satisfy"])
            amount = exact[rid]
            if amount > covered:
                raise ValueError("Saved original-stock coverage exceeds the recorded group requirement.")
            if amount:
                pool = pools[str(by_id[rid].item_id)]
                result["original_stock"].append({"request_line_id": rid, **identity(pool), "quantity": str(amount), "allocations": take(pool, amount, editor.get("original_stock_sources", {}).get(rid))})
            if covered > amount:
                replacements.append({"request_line_id": rid, "qty_to_satisfy": str(covered - amount)})
        items = []
        for pool in pools.values():
            allocations = [row for row in pool["allocations"].values() if int(row["quantity"]) > 0]
            if allocations:
                items.append({**identity(pool), "quantity": str(sum(int(a["quantity"]) for a in allocations)), "allocations": allocations})
        if replacements or items:
            if not replacements or not items:
                raise ValueError("Saved replacement coverage and stock do not agree; the existing response was not changed.")
            result["groups"].append({"mapping_mode": "COLLECTIVE", "originals": replacements, "items": items,
                "original_only_stock_proposal": bool(group.get('original_only_stock_proposal'))})

    for rid, line in saved.items():
        if rid in used:
            continue
        if line.get("disposition") == "UNABLE_TO_SUPPLY":
            result["unable"].append({"request_line_id": rid, "unable_remark": line.get("unable_remark") or ""})
            continue
        pools = pools_for([line])
        if line.get('preparation_method') == 'REPLACEMENT':
            result['groups'].append({'mapping_mode': 'COLLECTIVE', 'preparation_method': 'REPLACEMENT',
                'coverage_includes_original': True,
                'originals': [{'request_line_id': rid, 'qty_to_satisfy': str(line['original_qty_consumed'])}],
                'items': [{**identity(pool), 'quantity': str(sum(int(a['quantity']) for a in pool['allocations'].values())),
                    'allocations': list(pool['allocations'].values())} for pool in pools.values()]})
            continue
        original_pool = pools.pop(str(by_id[rid].item_id), None)
        exact = 0
        if original_pool:
            allocations = list(original_pool["allocations"].values())
            exact = sum(int(a["quantity"]) for a in allocations)
            result["original_stock"].append({"request_line_id": rid, **identity(original_pool), "quantity": str(exact), "allocations": allocations})
        if pools:
            covered = int(line["original_qty_consumed"]) - exact
            if covered <= 0:
                raise ValueError("Saved replacement coverage is invalid; the previous response remains intact.")
            result["groups"].append({"mapping_mode": "COLLECTIVE", "originals": [{"request_line_id": rid, "qty_to_satisfy": str(covered)}], "items": [{**identity(pool), "quantity": str(sum(int(a["quantity"]) for a in pool["allocations"].values())), "allocations": list(pool["allocations"].values())} for pool in pools.values()]})
    return result
