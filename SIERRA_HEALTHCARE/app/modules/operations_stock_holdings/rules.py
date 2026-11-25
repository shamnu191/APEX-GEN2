"""Exact target and source-identity validation; drafts never reserve stock."""
from collections import defaultdict
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.accounting import HoldingError, whole

MAX_ITEMS = 100
MAX_SOURCES = 500


def normalize_draft(items, lines):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise HoldingError("Prepare between 1 and 100 Items.")
    targets = {}
    for entry in items:
        if not isinstance(entry, dict):
            raise HoldingError("Invalid Item target.")
        iid = whole(entry.get("item_id"), "Item")
        if iid in targets:
            raise HoldingError("An Item can appear only once. Edit its existing required quantity.")
        targets[iid] = whole(entry.get("required_qty"), "Required Holding Quantity")
    if not isinstance(lines, list) or len(lines) > MAX_SOURCES:
        raise HoldingError("Select at most 500 stock sources in one Holding.")
    entries = {}
    totals = defaultdict(int)
    for row in lines:
        if not isinstance(row, dict):
            raise HoldingError("Invalid stock source.")
        entry = {key: whole(row.get(key), label) for key, label in (
            ("allocation_id", "Inventory allocation"), ("inventory_id", "Inventory receipt"),
            ("location_id", "Source location"), ("item_id", "Item"), ("quantity", "Quantity to Hold"))}
        aid, iid = entry["allocation_id"], entry["item_id"]
        if aid in entries:
            raise HoldingError("This stock source is already selected. Edit its existing quantity.")
        if iid not in targets:
            raise HoldingError("Every stock source needs its own Item target.")
        totals[iid] += entry["quantity"]
        if totals[iid] > targets[iid]:
            raise HoldingError("Selected Quantity exceeds Required Holding Quantity. Reduce the selected stock.")
        entries[aid] = entry
    return targets, entries


def fefo_proposal(sources, required):
    remaining = whole(required, "Required Holding Quantity")
    result = []
    for row in sources:
        take = min(remaining, int(row["available_qty"]))
        if take:
            result.append({**dict(row), "quantity": take})
            remaining -= take
        if not remaining:
            break
        if len(result) >= MAX_SOURCES:
            break
    return result, remaining


def validate_fefo(sources, targets, entries, *, complete):
    """A manual draft may stop early, but may never bypass an earlier source."""
    known = set()
    selected = defaultdict(int)
    for iid, required in targets.items():
        earlier_unfilled = False
        for row in sources.get(iid, []):
            aid = int(row["allocation_id"])
            entry = entries.get(aid)
            available = int(row["available_qty"])
            amount = entry["quantity"] if entry else 0
            if entry:
                known.add(aid)
                if any(entry[key] != int(row[key]) for key in ("item_id", "inventory_id", "location_id")):
                    raise HoldingError("The selected Item, batch or location no longer matches this Inventory source.")
                if amount > available:
                    raise HoldingError(f"Maximum eligible quantity from this location/batch is {available:,} units. Available stock changed. Review the selected batch quantities and try again.")
                if earlier_unfilled:
                    raise HoldingError("FEFO: use the earlier eligible stock first. Review the selected batch quantities or use Auto Select FEFO.")
                selected[iid] += amount
            if amount < available:
                earlier_unfilled = True
        if complete and selected[iid] != required:
            raise HoldingError("Every Item must be fully selected before confirmation. Review Remaining to Fulfill.")
    if known != set(entries):
        raise HoldingError("Available stock changed. Review the selected batch quantities and try again.")
    return selected
