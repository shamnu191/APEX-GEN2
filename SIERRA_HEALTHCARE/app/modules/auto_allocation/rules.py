"""Pure allocation rules. No database, reservation, clock, or browser dependency."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
import re

MAX_SELECTION = 1000
INT64_MAX = 2**63 - 1
PAGE_SIZE = 50
DEFAULT_MIN_COVERAGE = None
LEGACY_MIN_COVERAGE = "25"
REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ /-]{0,31}$")


class AllocationError(ValueError):
    """A user-correctable proposal/booking validation failure."""


def identity(value, label="Record") -> int:
    if isinstance(value, bool) or not re.fullmatch(r"[1-9][0-9]{0,18}", str(value)):
        raise AllocationError(f"{label} must have a valid canonical ID.")
    result = int(value)
    if result > INT64_MAX:
        raise AllocationError(f"{label} ID is out of range.")
    return result


def selected_ids(values) -> list[int]:
    if not isinstance(values, list) or len(values) > MAX_SELECTION:
        raise AllocationError(f"Select at most {MAX_SELECTION:,} PO lines per allocation.")
    result = [identity(value, "PO line") for value in values]
    if len(set(result)) != len(result):
        raise AllocationError("A PO line may only be selected once.")
    return result


def optional_date(value, label="Delivery Date") -> str | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except (ValueError, TypeError):
        raise AllocationError(f"{label} must be a valid date (YYYY-MM-DD).") from None


def minimum_coverage(value=DEFAULT_MIN_COVERAGE) -> Decimal | None:
    """An explicit minimum, or None. Blank never implies a hidden 25%."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    raw = str(value).strip()
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,2})?", raw):
        raise AllocationError("Minimum PO Coverage (%) must be a number greater than 0 and up to 100, with at most two decimal places.")
    number = Decimal(raw)
    if not Decimal("0") < number <= Decimal("100"):
        raise AllocationError("Minimum PO Coverage (%) must be greater than 0 and up to 100.")
    return number


def coverage_text(value=DEFAULT_MIN_COVERAGE) -> str | None:
    number = minimum_coverage(value)
    if number is None:
        return None
    raw = format(number, "f")
    return raw.rstrip("0").rstrip(".") if "." in raw else raw


def filters(values) -> dict:
    if not isinstance(values, dict):
        raise AllocationError("Invalid filter context.")
    result = {key: str(values.get(key) or "").strip()[:200]
              for key in ("q", "po_type_id", "item_type_id", "area")}
    for key in ("po_type_id", "item_type_id"):
        if result[key]:
            result[key] = str(identity(result[key], key))
    mode = str(values.get("date_mode") or "all").lower()
    if mode not in {"all", "before", "after", "between"}:
        raise AllocationError("Choose All, Before, After, or Between for Schedule Date.")
    result["minimum_coverage"] = coverage_text(values.get("minimum_coverage", DEFAULT_MIN_COVERAGE))
    # One allocation-session option, not one per selected PO line. Existing
    # draft.filter_context JSON persists it without another migration.
    result["distribution_percent"] = distribution_percent(values.get("distribution_percent"))
    validate_percentage_pair(result["minimum_coverage"], result["distribution_percent"])
    result["date_mode"] = mode
    result["date_from"] = optional_date(values.get("date_from"), "Schedule Date") if mode != "all" else None
    result["date_to"] = optional_date(values.get("date_to"), "Schedule To Date") if mode == "between" else None
    if mode != "all" and not result["date_from"]:
        raise AllocationError("Enter a Schedule Date for this filter.")
    if mode == "between" and (not result["date_to"] or result["date_to"] < result["date_from"]):
        raise AllocationError("Enter a valid Schedule Date range; To must not precede From.")
    return result


def no_filters(context: dict) -> bool:
    return not any(context.get(k) for k in ("q", "po_type_id", "item_type_id", "area")) and context.get("date_mode", "all") == "all"


def numeric_line_key(value):
    raw = str(value or "")
    clean = raw.strip()
    return (0, int(clean), raw) if clean.isascii() and clean.isdigit() else (1, 0, raw.casefold())


def due_key(line):
    return (line.get("schedule_date") or "9999-12-31", line.get("po_date") or "9999-12-31",
            line.get("po_number") or "", numeric_line_key(line.get("line_number")), int(line["id"]))


def sufficient(qty: int, remaining: int, threshold=DEFAULT_MIN_COVERAGE) -> bool:
    # Compare before display rounding; the threshold cannot bypass stock rules.
    percent = minimum_coverage(threshold)
    return remaining > 0 and qty > 0 and (percent is None or Decimal(qty) * 100 >= Decimal(remaining) * percent)


def _priority_proposal(lines: list[dict], sources: list[dict], threshold=DEFAULT_MIN_COVERAGE) -> list[dict]:
    """Allocate one shared provisional stock budget in earliest-due/FEFO order.

    Caller supplies canonical, already-authorized/eligible source rows. Whole-unit
    quantities match the existing BIGINT Operations/Inventory model. Inputs are
    never mutated. Invalid lines remain visible and consume no provisional stock.
    """
    threshold = minimum_coverage(threshold)
    balances = {}
    by_item = defaultdict(list)
    for source in sources:
        key = str(source["allocation_id"])
        if key in balances:
            raise AllocationError("Duplicate canonical stock source in proposal.")
        balances[key] = max(0, int(source["available_qty"]))
        for target in source.get("eligible_item_ids", [source["item_id"]]):
            by_item[str(target)].append(dict(source))
    for rows in by_item.values():
        rows.sort(key=lambda r: (r.get("exp_date") or "9999-12-31", r.get("batch") or "",
                                 int(r["inventory_id"]), int(r["allocation_id"])))
    result = []
    for source_line in sorted(lines, key=due_key):
        row = dict(source_line)
        row.update({"batches": [], "qty": "0", "coverage": "0.00", "eligible": False})
        row["minimum_coverage"] = coverage_text(threshold)
        remaining = int(row.get("remaining") or 0)
        item_sources = by_item.get(str(row.get("item_id")), [])
        available = sum(balances[str(r["allocation_id"])] for r in item_sources)
        row["available"] = str(available)
        reason = row.get("invalid_reason")
        qty = min(max(0, remaining), available)
        if reason:
            row["validation"] = reason
        elif remaining <= 0:
            row["validation"] = "Fulfilled / No Open Requirement"
        elif not sufficient(qty, remaining, threshold):
            row["validation"] = "Insufficient Stock" if not qty else "Below Selected Coverage Threshold"
            row["coverage"] = str((Decimal(qty) * 100 / Decimal(remaining)).quantize(Decimal("0.01")))
            row["potential_qty"] = str(qty)
        else:
            left = qty
            for source in item_sources:
                key = str(source["allocation_id"])
                take = min(left, balances[key])
                if take:
                    row["batches"].append({**source, "qty": str(take)})
                    balances[key] -= take
                    left -= take
                if not left:
                    break
            if left:
                raise AllocationError("Provisional stock balance did not reconcile.")
            row.update({"eligible": True, "qty": str(qty),
                        "coverage": str((Decimal(qty) * 100 / Decimal(remaining)).quantize(Decimal("0.01"))),
                        "validation": "Fully Covered" if qty == remaining else "Partially Covered"})
        result.append(row)
    return result


def distribution_percent(value=None) -> str | None:
    """Optional percent; blank is NOT zero. Preserve exact whole-unit arithmetic."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        return coverage_text(value)
    except AllocationError:
        raise AllocationError("Distribution % must be blank or greater than 0 and up to 100, with at most two decimal places.") from None


PERCENTAGE_ORDER_WARNING = "Distribution (%) must be equal to or greater than Minimum PO Coverage (%)."


def validate_percentage_pair(minimum=None, distribution=None):
    """Central Healthcare-only rule for all plan, draft and booking paths.

    Both values are optional independently. Decimal comparison avoids floating
    point rounding and equality is permitted. No hidden default is introduced.
    """
    minimum_value = minimum_coverage(minimum)
    distribution_value = distribution_percent(distribution)
    if (minimum_value is not None and distribution_value is not None
            and Decimal(distribution_value) < minimum_value):
        raise AllocationError(PERCENTAGE_ORDER_WARNING)
    return minimum_value, distribution_value


def distribution_values(entries, ids) -> dict:
    """Only selected canonical line IDs participate; bind normalized inputs to review."""
    allowed = {str(value) for value in ids}
    if not isinstance(entries, dict) or set(entries) - allowed:
        raise AllocationError("Distribution fields contain an unselected PO line.")
    result = {}
    for key in sorted(allowed, key=int):
        entry = entries.get(key, {})
        if not isinstance(entry, dict):
            raise AllocationError("Invalid Distribution % row.")
        result[key] = distribution_percent(entry.get("distribution_percent"))
    return result


def distribution_digest(entries, ids) -> str:
    return digest(distribution_values(entries, ids))


def proposal(lines: list[dict], sources: list[dict], threshold=DEFAULT_MIN_COVERAGE,
             distributions=None, *, global_distribution=None) -> list[dict]:
    """Read-only two-pass planning over canonical eligible source positions.

    All blank: delegate unchanged to the established priority planner.
    Mixed: explicit first-pass targets first, in due order; blank lines wait for
    the normal earliest-due pass. Scarce first-pass stock also follows due order.
    Each take uses FEFO and a shared per-position budget. No reservations/writes.
    Percent quantities are rounded DOWN to the model's existing whole units.
    Below-minimum percentage proposals stay visible but are never bookable.
    """
    percent = minimum_coverage(threshold)
    allowed = {str(line["id"]) for line in lines}
    if len(allowed) != len(lines):
        raise AllocationError("A PO line may only be selected once.")
    if distributions is not None and (not isinstance(distributions, dict) or set(distributions) - allowed):
        raise AllocationError("Distribution fields contain an unselected PO line.")
    # Runtime requests supply only global_distribution. The distributions map
    # remains a pure-function compatibility path for historical snapshots/tests,
    # never for user-editable per-line inputs in the current API.
    if global_distribution is not None and distributions is not None:
        raise AllocationError("One global Distribution % must be used for the selection.")
    global_value = distribution_percent(global_distribution)
    if global_value is not None:
        validate_percentage_pair(percent, global_value)
    controls = ({key: global_value for key in allowed} if global_value is not None
                else {key: distribution_percent((distributions or {}).get(key)) for key in allowed})
    if not any(value is not None for value in controls.values()):
        rows = _priority_proposal(lines, sources, percent)
        for row in rows:
            row.update(distribution_percent=None, initial_qty="0", additional_qty=row["qty"])
        return rows

    balances, by_item = {}, defaultdict(list)
    for original in sources:
        source = dict(original)
        key = str(source["allocation_id"])
        if key in balances:
            raise AllocationError("Duplicate canonical stock source in proposal.")
        balances[key] = max(0, int(source["available_qty"]))
        for target in source.get("eligible_item_ids", [source["item_id"]]):
            by_item[str(target)].append(source)
    def fefo(row):
        return (row.get("exp_date") or "9999-12-31", row.get("batch") or "",
                int(row["inventory_id"]), int(row["allocation_id"]))
    for pool in by_item.values():
        pool.sort(key=fefo)
    rows, pools, assigned = [], {}, {}
    for line in sorted(lines, key=due_key):
        row = dict(line)
        key = str(row["id"])
        # Optional explicit eligible-position scope is restrictive only; never
        # grants access. Normal callers supply the authoritative picker rows.
        permitted = row.get("eligible_allocation_ids")
        permitted = {str(value) for value in permitted} if permitted is not None else None
        pool = [source for source in by_item.get(str(row.get("item_id")), [])
                if (permitted is None or str(source["allocation_id"]) in permitted)
                and (row.get("warehouse_id") is None or str(source.get("warehouse_id")) == str(row["warehouse_id"]))]
        pools[key] = pool
        assigned[key] = {}
        row.update(batches=[], qty="0", coverage="0.00", eligible=False,
                   available=str(sum(balances[str(source["allocation_id"])] for source in pool)),
                   minimum_coverage=coverage_text(percent), distribution_percent=controls[key],
                   initial_qty="0", additional_qty="0")
        rows.append(row)

    def available(row):
        return sum(balances[str(source["allocation_id"])] for source in pools[str(row["id"])])

    def take(row, requested):
        key = str(row["id"])
        left = min(max(0, requested), max(0, int(row.get("remaining") or 0) - int(row["qty"])))
        used = 0
        for source in pools[key]:
            position = str(source["allocation_id"])
            amount = min(left, balances[position])
            if amount:
                saved = assigned[key].setdefault(position, {**source, "qty": "0"})
                saved["qty"] = str(int(saved["qty"]) + amount)
                balances[position] -= amount
                used += amount
                left -= amount
            if not left:
                break
        row["qty"] = str(int(row["qty"]) + used)
        return used

    # Explicit first-pass targets must precede blank/default rows.
    for row in rows:
        if row.get("invalid_reason") or int(row.get("remaining") or 0) <= 0 or row["distribution_percent"] is None:
            continue
        target = int(Decimal(row["remaining"]) * Decimal(row["distribution_percent"]) / 100)
        row["initial_qty"] = str(take(row, target))
    # All compatible selected lines compete for leftover stock by actual due date.
    for row in rows:
        remaining = max(0, int(row.get("remaining") or 0))
        if row.get("invalid_reason") or not remaining:
            continue
        possible = min(remaining, int(row["qty"]) + available(row))
        if row["distribution_percent"] is None and not sufficient(possible, remaining, percent):
            row["potential_qty"] = str(possible)
            continue
        row["additional_qty"] = str(take(row, remaining - int(row["qty"])))
    for row in rows:
        remaining, quantity = int(row.get("remaining") or 0), int(row["qty"])
        row["batches"] = sorted(assigned[str(row["id"])].values(), key=fefo)
        if sum(int(batch["qty"]) for batch in row["batches"]) != quantity:
            raise AllocationError("Provisional stock balance did not reconcile.")
        row["coverage"] = str((Decimal(quantity) * 100 / Decimal(remaining)).quantize(Decimal("0.01"))) if remaining > 0 else "0.00"
        if row.get("invalid_reason"):
            row["validation"] = row["invalid_reason"]
        elif remaining <= 0:
            row["validation"] = "Fulfilled / No Open Requirement"
        elif not quantity:
            row["validation"] = "Insufficient Stock" if not int(row.get("potential_qty", 0)) else "Below Minimum Coverage"
        elif not sufficient(quantity, remaining, percent):
            row["validation"] = "Below Minimum Coverage"
        else:
            row["eligible"] = True
            row["validation"] = "Fully Covered" if quantity == remaining else "Partially Covered"
    return rows


def digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def proposal_digest(rows) -> str:
    return digest([{key: row.get(key) for key in ("id", "item_id", "remaining", "qty", "eligible", "schedule_date", "minimum_coverage", "distribution_percent", "initial_qty", "additional_qty", "manual_qty")}
                   | {"batches": [{key: b.get(key) for key in ("allocation_id", "inventory_id", "item_id", "location_id", "warehouse_id", "warehouse", "location", "inventory_reference", "qty", "batch", "mfg_date", "exp_date")} for b in row.get("batches", [])]}
                   for row in rows])


def references(entries, ids, *, required=False) -> dict:
    if not isinstance(entries, dict):
        raise AllocationError("Invalid Booking Reference data.")
    allowed = {str(v) for v in ids}
    if set(entries) - allowed:
        raise AllocationError("Reference fields contain an unselected PO line.")
    result = {}
    for key in sorted(allowed, key=int):
        item = entries.get(key) or {}
        if not isinstance(item, dict):
            raise AllocationError("Invalid Booking Reference row.")
        ref = " ".join(str(item.get("reference") or "").split())
        if required and not ref:
            raise AllocationError("Booking Reference is mandatory for every selected line.")
        if ref and not REFERENCE.fullmatch(ref):
            raise AllocationError("Booking Reference must be 1–32 characters: letters, digits, spaces, . _ / or -.")
        result[key] = {"reference": ref, "delivery_date": optional_date(item.get("delivery_date"))}
        distribution = distribution_percent(item.get("distribution_percent"))
        if distribution is not None:
            result[key]["distribution_percent"] = distribution
    return result


def booking_groups(rows, entries):
    groups = defaultdict(list)
    for row in rows:
        if not row.get("eligible"):
            raise AllocationError("Remove or correct every invalid line before Confirm & Book.")
        entry = entries[str(row["id"])]
        if not entry["reference"]:
            raise AllocationError("Booking Reference is mandatory for every selected line.")
        groups[entry["reference"]].append(row)
    normalized = {}
    for ref in groups:
        if ref.casefold() in normalized and normalized[ref.casefold()] != ref:
            raise AllocationError("Use identical capitalization for a shared Booking Reference.")
        normalized[ref.casefold()] = ref
    for ref, group in groups.items():
        # Current canonical header has a mandatory single operations_order_id.
        # Do not lie about its PO or quietly create two headers for one reference.
        if len({str(r["order_id"]) for r in group}) != 1:
            raise AllocationError(f"Reference {ref}: existing Booking headers belong to one PO. Use a different reference for each PO.")
        # Delivery Date is a canonical line field, not a header field in this
        # application. Preserve different optional dates on lines of one PO.
    return dict(groups)


def changed_labels(previous, current):
    if not current.get("eligible"):
        return [current["validation"]]
    if not previous:
        return ["Available"]
    changes = []
    if int(current["qty"]) < int(previous.get("qty") or 0):
        changes.append("Quantity Reduced")
    before = [(b["allocation_id"], b["qty"]) for b in previous.get("batches", [])]
    after = [(b["allocation_id"], b["qty"]) for b in current.get("batches", [])]
    if before != after:
        changes.append("Batch Changed")
    if current.get("remaining") != previous.get("remaining"):
        changes.append("Remaining Changed")
    if distribution_percent(current.get("distribution_percent")) != distribution_percent(previous.get("distribution_percent")):
        changes.append("Distribution Changed")
    return changes or ["Available"]
