"""0169 shared-budget, funded-only planning. Pure; never reserves inventory.

All amounts are whole units, matching the existing canonical BIGINT quantity
columns. Callers provide authorized candidates and the canonical eligible stock
picker output. This module neither invents stock nor relaxes picker restrictions.
"""
from __future__ import annotations
from collections import defaultdict
from decimal import Decimal, ROUND_CEILING
import re
from . import rules

VERSION = 177
MAX_CANDIDATES = 20000
MAX_SOURCES = 50000


def manual_quantities(value=None):
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > rules.MAX_SELECTION:
        raise rules.AllocationError(f"Manual quantities must contain at most {rules.MAX_SELECTION:,} PO lines.")
    result = {}
    for key, qty in value.items():
        key = str(rules.identity(key, "Manual PO line"))
        if isinstance(qty, bool) or not re.fullmatch(r"[0-9]{1,19}", str(qty).strip()):
            raise rules.AllocationError("Auto Allocation Quantity must be a whole number of units, zero or greater.")
        number = int(str(qty).strip())
        if number > rules.INT64_MAX:
            raise rules.AllocationError("Auto Allocation Quantity exceeds the supported quantity range.")
        result[key] = str(number)
    return dict(sorted(result.items(), key=lambda pair: int(pair[0])))


def context(values=None, overrides=None):
    values = values or {}
    # The new Excel mode is deliberately independent of Coverage/Distribution.
    # Its exact targets are still re-authorized and re-planned by the same
    # server-side FEFO and canonical Operations Booking services.
    if isinstance(values, dict) and values.get("mode") == "excel_booking":
        if values.get("minimum_coverage") not in (None, "") or values.get("distribution_percent") not in (None, ""):
            raise rules.AllocationError("Excel Booking Upload uses exact Qty to Book, not Coverage or Distribution percentages.")
        ids = rules.selected_ids(values.get("excel_line_ids") or [])
        if not ids:
            raise rules.AllocationError("Upload at least one valid Sales PO line.")
        targets = manual_quantities(values.get("manual_quantities") if overrides is None else overrides)
        if set(targets) != {str(line_id) for line_id in ids} or any(int(qty) <= 0 for qty in targets.values()):
            raise rules.AllocationError("Every uploaded Sales PO line must have one positive exact Qty to Book.")
        raw_open = values.get("excel_open_qty") or {}
        if not isinstance(raw_open, dict) or set(raw_open) - set(targets):
            raise rules.AllocationError("Invalid Excel Open Qty references.")
        open_qty = {}
        for line_id, qty in raw_open.items():
            if qty is not None:
                if isinstance(qty, bool) or not re.fullmatch(r"[0-9]{1,19}", str(qty)) or int(qty) > rules.INT64_MAX:
                    raise rules.AllocationError("Excel Open Qty must be a nonnegative whole-number reference.")
                open_qty[line_id] = str(int(qty))
        state = rules.filters({})
        state.update(mode="excel_booking", excel_line_ids=sorted(ids), excel_open_qty=open_qty,
                     manual_quantities=targets, planner_version=VERSION)
        return state
    state = rules.filters(values)
    if state["minimum_coverage"] is None and state["distribution_percent"] is None:
        raise rules.AllocationError("Enter Minimum PO Coverage (%) or Distribution (%), or both, then Auto Allocate.")
    state["manual_quantities"] = manual_quantities(values.get("manual_quantities") if overrides is None else overrides)
    state["planner_version"] = VERSION
    return state


def fefo(source):
    return (source.get("exp_date") or "9999-12-31", source.get("batch") or "",
            int(source["inventory_id"]), int(source["allocation_id"]))


def plan(lines, sources, threshold=rules.DEFAULT_MIN_COVERAGE, distribution=None,
         overrides=None, *, tolerate_invalid_manual=False):
    """Plan once across ALL competing lines, then let the caller paginate.

    Start with the global distribution/earliest-due plan. Apply all manual
    decreases first; fund increases from unused positions, then latest-due
    unprotected donors. Sub-minimum automatic quantities are released and
    consolidated by due priority. Valid manual targets are exact, never topped
    up. Infeasible protected targets fail the entire recalculation (no writes).
    Draft revalidation may retain impossible targets as explicit zero-funded
    invalid rows instead of silently altering them.
    """
    if len(lines) > MAX_CANDIDATES or len(sources) > MAX_SOURCES:
        raise rules.AllocationError("This allocation scope is too large. Narrow the applied filters and retry; no partial stock plan was used.")
    percent = rules.minimum_coverage(threshold)
    distribution = rules.distribution_percent(distribution)
    rules.validate_percentage_pair(percent, distribution)
    if percent is None and distribution is None:
        raise rules.AllocationError("Enter Minimum PO Coverage (%) or Distribution (%), or both.")
    controls = manual_quantities(overrides)
    if len({str(row["id"]) for row in lines}) != len(lines):
        raise rules.AllocationError("Duplicate PO line in the global allocation plan.")
    unknown = set(controls) - {str(row["id"]) for row in lines}
    if unknown:
        raise rules.AllocationError("A manually adjusted PO line is unavailable. Remove it or Reset to Auto and recheck.")

    by_item, positions, free = defaultdict(list), {}, {}
    for original in sources:
        row = dict(original)
        sid = str(rules.identity(row["allocation_id"], "Stock position"))
        if sid in positions:
            raise rules.AllocationError("Duplicate canonical stock position in the global plan.")
        raw = row.get("available_qty")
        if isinstance(raw, bool) or not re.fullmatch(r"[0-9]+", str(raw)):
            raise rules.AllocationError("Canonical stock availability is missing or invalid; it is not zero stock.")
        row["available_qty"] = str(int(raw))
        positions[sid] = row
        free[sid] = int(raw)
        by_item[str(row["item_id"])].append(sid)
    for pool in by_item.values():
        pool.sort(key=lambda sid: fefo(positions[sid]))

    rows, pools, quantities, assigned, errors = [], {}, {}, {}, {}
    pool_cache, total_cache, simple_item, cursors = {}, {}, {}, {}
    free_by_item = {item: sum(free[sid] for sid in pool) for item, pool in by_item.items()}
    position_index = {sid: i for pool in by_item.values() for i, sid in enumerate(pool)}
    for source in sorted(lines, key=rules.due_key):
        row = dict(source)
        lid = str(row["id"])
        allowed = row.get("eligible_allocation_ids")
        allowed = {str(value) for value in allowed} if allowed is not None else None
        scope = (str(row.get("item_id")), str(row.get("warehouse_id")) if row.get("warehouse_id") is not None else None,
                 tuple(sorted(allowed)) if allowed is not None else None)
        if scope not in pool_cache:
            pool_cache[scope] = (by_item.get(scope[0], []) if scope[1] is None and allowed is None else
                [sid for sid in by_item.get(scope[0], [])
                 if (allowed is None or sid in allowed) and
                 (scope[1] is None or str(positions[sid].get("warehouse_id")) == scope[1])])
            total_cache[scope] = sum(free[sid] for sid in pool_cache[scope])
        pool = pool_cache[scope]
        if scope[1] is None and allowed is None:
            simple_item[lid] = scope[0]
            cursors.setdefault(scope[0], 0)
        pools[lid] = pool
        assigned[lid] = {}
        quantities[lid] = 0
        row.update(id=lid, batches=[], qty="0", coverage="0.00", eligible=False,
                   available=str(total_cache[scope]),
                   minimum_coverage=rules.coverage_text(percent), distribution_percent=distribution,
                   initial_qty="0", additional_qty="0", manual_qty=controls.get(lid))
        rows.append(row)
        if row.get("invalid_reason") or int(row.get("remaining") or 0) <= 0:
            errors[lid] = row.get("invalid_reason") or "Fulfilled / No Open Requirement"
        if lid in controls:
            target, remaining = int(controls[lid]), int(row.get("remaining") or 0)
            error = errors.get(lid)
            if not error and target > remaining:
                error = "Manual quantity exceeds current Remaining Quantity"
            elif not error and target and not rules.sufficient(target, remaining, percent):
                error = "Manual quantity is below selected Minimum PO Coverage"
            if error:
                if not tolerate_invalid_manual:
                    raise rules.AllocationError(f"PO {row.get('po_number', '')} / {row.get('line_number', lid)}: {error}. Correct the quantity or Reset to Auto.")
                errors[lid] = error

    def available(lid):
        return free_by_item.get(simple_item[lid], 0) if lid in simple_item else sum(free[sid] for sid in pools[lid])

    def take(lid, amount):
        used = 0
        pool = pools[lid]
        start = cursors.get(simple_item.get(lid), 0)
        for index in range(start, len(pool)):
            sid = pool[index]
            qty = min(amount - used, free[sid])
            if qty > 0:
                assigned[lid][sid] = assigned[lid].get(sid, 0) + qty
                free[sid] -= qty
                free_by_item[str(positions[sid]["item_id"])] -= qty
                quantities[lid] += qty
                used += qty
            if lid in simple_item and free[sid] == 0:
                cursors[simple_item[lid]] = index + 1
            if used == amount:
                break
        return used

    def release(lid, amount, only=None):
        used = 0
        # Release the latest expiry first; the final full FEFO rebuild below
        # assigns real batches afresh to the resulting due-priority quantities.
        for sid in sorted(assigned[lid], key=lambda sid: fefo(positions[sid]), reverse=True):
            if only is not None and sid not in only:
                continue
            qty = min(amount - used, assigned[lid].get(sid, 0))
            if qty > 0:
                assigned[lid][sid] -= qty
                quantities[lid] -= qty
                free[sid] += qty
                item_id = str(positions[sid]["item_id"])
                free_by_item[item_id] += qty
                cursors[item_id] = min(cursors.get(item_id, 0), position_index[sid])
                used += qty
            if used == amount:
                break
        return used

    # Baseline global plan (before manual edits), not independent page budgets.
    if distribution is not None:
        for row in rows:
            lid = row["id"]
            if lid not in errors:
                target = int(Decimal(row["remaining"]) * Decimal(distribution) / 100)
                row["initial_qty"] = str(take(lid, target))
    for row in rows:
        lid, remaining = row["id"], max(0, int(row.get("remaining") or 0))
        if lid in errors:
            continue
        possible = min(remaining, quantities[lid] + available(lid))
        if distribution is None and not rules.sufficient(possible, remaining, percent):
            continue
        take(lid, remaining - quantities[lid])
    baseline = dict(quantities)

    # Release every protected decrease before funding any protected increase.
    for row in rows:
        lid = row["id"]
        if lid in controls and lid not in errors:
            release(lid, max(0, quantities[lid] - int(controls[lid])))
    for row in rows:
        lid = row["id"]
        if lid not in controls or lid in errors:
            continue
        target = int(controls[lid])
        need = target - quantities[lid]
        if need > 0:
            need -= take(lid, need)
        permitted = set(pools[lid])
        for donor in reversed(rows):
            if need <= 0:
                break
            did = donor["id"]
            if did == lid or did in controls or did in errors:
                continue
            released = release(did, need, permitted)
            need -= take(lid, released)
        if need > 0:
            if not tolerate_invalid_manual:
                raise rules.AllocationError(f"PO {row.get('po_number', '')} / {row.get('line_number', lid)}: protected manual quantities exceed the eligible stock pool. Reduce a manual target or Reset to Auto; other manual quantities were not overwritten.")
            release(lid, quantities[lid])
            errors[lid] = "Manual quantity conflicts with current stock / protected quantities"

    # Top up positive first-pass shares to the FINAL minimum, oldest due first.
    # Use free stock and then later non-protected shares, without consuming an
    # earlier qualified line or another manual target. If a line cannot qualify,
    # release its share and continue scanning (a smaller later line may qualify).
    if percent is not None:
        # Disjoint due-ordered donor stacks avoid an O(candidate_count squared)
        # scan for the ordinary all-eligible-positions-per-item case.
        donor_stacks, future_totals = defaultdict(list), defaultdict(int)
        for index, row in enumerate(rows):
            lid, item = row["id"], str(row.get("item_id"))
            if lid not in controls and lid not in errors:
                donor_stacks[item].append(index)
                future_totals[item] += quantities[lid]
        for index, row in enumerate(rows):
            lid, item, remaining = row["id"], str(row.get("item_id")), max(0, int(row.get("remaining") or 0))
            if lid not in controls and lid not in errors:
                future_totals[item] -= quantities[lid]
            if lid in errors or lid in controls or not quantities[lid] or rules.sufficient(quantities[lid], remaining, percent):
                continue
            minimum = int((Decimal(remaining) * percent / 100).to_integral_value(rounding=ROUND_CEILING))
            need = minimum - quantities[lid]
            permitted = set(pools[lid])
            if lid in simple_item:
                usable = available(lid) + future_totals[item]
            else:
                usable = available(lid)
                for donor_index in reversed(donor_stacks[item]):
                    if donor_index <= index or usable >= need:
                        break
                    did = rows[donor_index]["id"]
                    usable += sum(amount for sid, amount in assigned[did].items() if sid in permitted)
            if usable < need:
                release(lid, quantities[lid])
                continue
            need -= take(lid, need)
            stack = donor_stacks[item]
            if lid in simple_item:
                while need > 0 and stack and stack[-1] > index:
                    did = rows[stack[-1]]["id"]
                    if not quantities[did]:
                        stack.pop()
                        continue
                    freed = release(did, need, permitted)
                    future_totals[item] -= freed
                    need -= take(lid, freed)
                    if not quantities[did]:
                        stack.pop()
            else:
                for donor_index in reversed(stack):
                    if donor_index <= index or need <= 0:
                        break
                    did = rows[donor_index]["id"]
                    freed = release(did, need, permitted)
                    future_totals[item] -= freed
                    need -= take(lid, freed)

    # Sub-threshold rows never keep a provisional share of stock. Consolidate
    # only into qualifying automatic lines; do not refill an explicit manual cap.
    for row in rows:
        lid = row["id"]
        if lid in errors or not rules.sufficient(quantities[lid], int(row.get("remaining") or 0), percent):
            release(lid, quantities[lid])
    for row in rows:
        lid, remaining = row["id"], max(0, int(row.get("remaining") or 0))
        if lid in errors or lid in controls:
            continue
        possible = min(remaining, quantities[lid] + available(lid))
        # 0177: a failed candidate never terminates the scan or consumes stock.
        # Check each later due line against its own final minimum. A smaller
        # requirement may qualify with the same released balance.
        if not rules.sufficient(possible, remaining, percent):
            continue
        take(lid, remaining - quantities[lid])

    # Rebuild batches using final due-priority quantities. A receiver may use
    # only its eligible canonical positions, never another item/location pool.
    targets = dict(quantities)
    free = {sid: int(source["available_qty"]) for sid, source in positions.items()}
    free_by_item = {item: sum(free[sid] for sid in pool) for item, pool in by_item.items()}
    cursors = {item: 0 for item in by_item}
    assigned = {row["id"]: {} for row in rows}
    quantities = {row["id"]: 0 for row in rows}
    for row in rows:
        lid = row["id"]
        if take(lid, targets[lid]) != targets[lid]:
            raise rules.AllocationError("The FEFO plan cannot reconcile overlapping stock restrictions. Review the selected warehouse/location scope; no booking was made.")
        qty, remaining = quantities[lid], int(row.get("remaining") or 0)
        row["qty"] = str(qty)
        row["batches"] = [{**positions[sid], "qty": str(amount)} for sid, amount in assigned[lid].items() if amount]
        row["coverage"] = str((Decimal(qty) * 100 / Decimal(remaining)).quantize(Decimal("0.01"))) if remaining > 0 else "0.00"
        row["initial_qty"] = str(min(int(row["initial_qty"]), qty))
        row["additional_qty"] = str(qty - int(row["initial_qty"]))
        row["auto_qty_before_override"] = str(baseline[lid])
        row["manual_adjustment_qty"] = str(qty - baseline[lid])
        row["eligible"] = lid not in errors and rules.sufficient(qty, remaining, percent)
        if lid in errors:
            row["validation"] = errors[lid]
        elif lid in controls and not qty:
            row["validation"] = "Manually set to zero / Not funded"
        elif not row["eligible"]:
            row["validation"] = "No eligible stock" if not int(row["available"]) else "Unfunded / Below Minimum Coverage after shared-stock planning"
        else:
            row["validation"] = "Fully Covered" if qty == remaining else "Partially Covered"
        if sum(int(batch["qty"]) for batch in row["batches"]) != qty or (not row["eligible"] and qty):
            raise rules.AllocationError("The global stock plan did not reconcile.")

    # Disjoint physical item/warehouse counters. Never combine unrelated items
    # or locations from different warehouses into a misleading generic total.
    counter_pools = defaultdict(list)
    for sid, source in positions.items():
        counter_pools[(str(source["item_id"]), str(source.get("warehouse_id") or ""))].append(sid)
    summary = []
    for (item_id, warehouse_id), pool in counter_pools.items():
        total = sum(int(positions[sid]["available_qty"]) for sid in pool)
        left = sum(free[sid] for sid in pool)
        if not 0 <= left <= total:
            raise rules.AllocationError("The provisional stock balance is invalid.")
        summary.append({"item_id": item_id, "warehouse_id": warehouse_id or None,
                        "warehouse": positions[pool[0]].get("warehouse", ""),
                        "pool_id": item_id + ":" + warehouse_id,
                        "eligible_stock": str(total), "proposed_qty": str(total - left), "unallocated_qty": str(left)})
    return {"rows": rows, "funded": [row for row in rows if row["eligible"]],
            "pools": summary, "digest": rules.proposal_digest(rows), "planner_version": VERSION}



def exact_excel_plan(lines, sources, targets, open_snapshots=None):
    """Read-only, shared-budget exact-quantity FEFO plan for Excel uploads.

    The canonical stock picker provides eligible *physical source positions*.
    Every source is consumed at most once across all uploaded lines. Different
    Inventory receipts are never merged, even if batch-number text is equal.
    An underfunded row remains a visible, unbookable *provisional* proposal.
    """
    targets = manual_quantities(targets)
    open_snapshots = open_snapshots or {}
    if len(lines) > rules.MAX_SELECTION or len(sources) > MAX_SOURCES:
        raise rules.AllocationError("Excel selection exceeds the supported Auto Allocation planning limit.")
    identities = [str(row["id"]) for row in lines]
    if len(set(identities)) != len(identities) or set(identities) != set(targets):
        raise rules.AllocationError("The uploaded Sales PO line selection changed. Upload or recalculate the Excel requirements.")
    positions, remaining_sources, by_item = {}, {}, defaultdict(list)
    for original in sources:
        source = dict(original)
        sid = str(rules.identity(source["allocation_id"], "Stock position"))
        if sid in positions:
            raise rules.AllocationError("Duplicate canonical Inventory position in FEFO proposal.")
        raw = str(source.get("available_qty", ""))
        if not re.fullmatch(r"[0-9]+", raw):
            raise rules.AllocationError("Canonical stock availability is invalid.")
        source["available_qty"] = str(int(raw))
        positions[sid], remaining_sources[sid] = source, int(raw)
        by_item[str(source["item_id"])].append(sid)
    for item_positions in by_item.values():
        item_positions.sort(key=lambda sid: fefo(positions[sid]))

    output = []
    for original in sorted(lines, key=rules.due_key):
        row = dict(original)
        line_id = str(row["id"])
        wanted = int(targets[line_id])
        current_open = max(0, int(row.get("remaining") or 0))
        allowed = row.get("eligible_allocation_ids")
        allowed_ids = {str(i) for i in allowed} if allowed is not None else None
        warehouse_id = row.get("warehouse_id")
        pool = [sid for sid in by_item.get(str(row.get("item_id")), [])
                if (allowed_ids is None or sid in allowed_ids)
                and (warehouse_id is None or str(positions[sid].get("warehouse_id")) == str(warehouse_id))]
        available = sum(remaining_sources[sid] for sid in pool)
        failure = str(row.get("invalid_reason") or "")
        if not failure and current_open <= 0:
            failure = "No current Open / Bookable Quantity"
        if not failure and wanted > current_open:
            failure = f"Qty to Book {wanted:,} exceeds current Open Qty {current_open:,}"
        allocated, batches = 0, []
        if not failure:
            for sid in pool:
                take = min(wanted - allocated, remaining_sources[sid])
                if take > 0:
                    remaining_sources[sid] -= take
                    batches.append({**positions[sid], "qty": str(take)})
                    allocated += take
                if allocated == wanted:
                    break
        shortfall = wanted - allocated
        valid = not failure and shortfall == 0
        if failure:
            validation = failure
        elif shortfall:
            validation = "Insufficient Stock"
        else:
            validation = "Fully Covered" if wanted == current_open else "Partially Covered"
        # Physical allocation rows remain distinct in row['batches']. The UI
        # groups only positions of the very SAME canonical Inventory receipt.
        grouped = {}
        for batch in batches:
            identity = str(batch["inventory_id"])
            if identity not in grouped:
                grouped[identity] = {key: batch.get(key) for key in
                    ("inventory_id", "batch", "mfg_date", "exp_date", "item_id")}
                grouped[identity].update(qty="0", source_positions=0)
            grouped[identity]["qty"] = str(int(grouped[identity]["qty"]) + int(batch["qty"]))
            grouped[identity]["source_positions"] += 1
        if sum(int(batch["qty"]) for batch in batches) != allocated or sum(
            int(batch["qty"]) for batch in grouped.values()) != allocated:
            raise rules.AllocationError("FEFO stock sources cannot be reconciled; nothing was reserved.")
        snapshot = open_snapshots.get(line_id)
        row.update(id=line_id, mode="excel_booking", source="Excel Booking Upload",
                   requested_qty=str(wanted), excel_open_qty=snapshot,
                   open_qty_changed=snapshot is not None and int(snapshot) != current_open,
                   batches=batches, batch_rows=list(grouped.values()),
                   qty=str(allocated), shortfall=str(shortfall), available=str(available),
                   initial_qty="0", additional_qty=str(allocated),
                   auto_qty_before_override=str(allocated), manual_adjustment_qty="0",
                   manual_qty=str(wanted), minimum_coverage=None, distribution_percent=None,
                   coverage=str((Decimal(allocated) * 100 / Decimal(current_open)).quantize(Decimal("0.01")))
                   if current_open else "0.00", eligible=valid, validation=validation)
        output.append(row)
    return {"rows": output, "funded": [row for row in output if row["eligible"]],
            "pools": [], "digest": rules.proposal_digest(output), "planner_version": VERSION}


def page(result, number=1):
    """Only the final funded set is paginated; never recalculate a page budget."""
    total = len(result["funded"])
    pages = max(1, (total + rules.PAGE_SIZE - 1) // rules.PAGE_SIZE)
    number = min(max(1, int(number)), pages)
    start = (number - 1) * rules.PAGE_SIZE
    return result["funded"][start:start + rules.PAGE_SIZE], {
        "page": number, "pages": pages, "total": total, "per_page": rules.PAGE_SIZE}
