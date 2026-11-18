"""Pure, integer-only Warehouse Holding validation and reservation arithmetic."""
from collections import defaultdict
from dataclasses import dataclass
from uuid import UUID

MAX_BIGINT = 9223372036854775807
STATUSES = ("ACTIVE", "PARTIALLY RELEASED", "PARTIALLY TRANSFERRED", "PARTIALLY COMPLETED",
            "RELEASED", "TRANSFERRED OUT", "COMPLETED", "CANCELLED")


class HoldingError(ValueError):
    pass


def whole(value, label="Quantity", *, allow_zero=False):
    if isinstance(value, bool):
        raise HoldingError(f"{label} must be a whole number.")
    raw = str(value if value is not None else "").strip()
    if allow_zero and not raw:
        return 0
    if not raw.isascii() or not raw.isdigit() or len(raw) > 19:
        raise HoldingError(f"{label} must be a {'non-negative' if allow_zero else 'positive'} whole number.")
    number = int(raw)
    if not (0 if allow_zero else 1) <= number <= MAX_BIGINT:
        raise HoldingError(f"{label} is outside the permitted quantity range.")
    return number


def required_text(value, label, maximum=2000):
    value = str(value or "").strip()
    if not value or len(value) > maximum:
        raise HoldingError(f"{label} is required and must be at most {maximum} characters.")
    return value


def request_token(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise HoldingError("A valid request identity is required. Refresh the action and try again.") from None


def holding_status(*, original, released, transferred, cancelled, remaining):
    values = (original, released, transferred, cancelled, remaining)
    if any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in values):
        raise HoldingError("Holding balance contains invalid quantities.")
    if original != released + transferred + cancelled + remaining:
        raise HoldingError("Holding quantities do not reconcile. No changes were saved.")
    if remaining:
        if released and transferred:
            return "PARTIALLY COMPLETED"
        return "PARTIALLY RELEASED" if released else "PARTIALLY TRANSFERRED" if transferred else "ACTIVE"
    if cancelled:
        return "CANCELLED"
    if original and transferred == original:
        return "TRANSFERRED OUT"
    if original and released == original:
        return "RELEASED"
    return "COMPLETED"


@dataclass(frozen=True)
class Consumption:
    position_id: int
    line_id: int
    quantity: int
    before_line_qty: int
    after_line_qty: int


def plan_consumption(raw_lines, positions, *, cancel_all=False):
    """Validate ALL rows before changing anything. Positions are plain records.

    A line-only request consumes its current positions in stable ID order.
    The UI uses position_id for exact Location selection after a relocation split.
    Blank/zero quantities skip a row, never silently truncate decimal values.
    """
    if not isinstance(raw_lines, list) or len(raw_lines) > 1000:
        raise HoldingError("Provide at most 1,000 Holding position quantities.")
    available = {int(p.id): int(p.allocated_qty) for p in positions}
    by_id = {int(p.id): p for p in positions}
    line_totals = defaultdict(int)
    for p in positions:
        if p.allocated_qty < 0:
            raise HoldingError("A Holding position has a negative balance.")
        line_totals[int(p.holding_line_id)] += int(p.allocated_qty)
    requested = defaultdict(int)
    line_mode = {}
    if cancel_all:
        raw_lines = [{"holding_line_id": lid, "quantity": qty} for lid, qty in line_totals.items() if qty]
    for row in raw_lines:
        if not isinstance(row, dict):
            raise HoldingError("Invalid Holding quantity row.")
        qty = whole(row.get("quantity"), allow_zero=True)
        if not qty:
            continue
        lid = whole(row.get("holding_line_id"), "Holding line")
        pid = whole(row["position_id"], "Holding position") if row.get("position_id") not in (None, "") else None
        if lid not in line_totals or (pid is not None and (pid not in by_id or int(by_id[pid].holding_line_id) != lid)):
            raise HoldingError("The selected stock position does not belong to this Holding.")
        mode = "position" if pid is not None else "line"
        if lid in line_mode and line_mode[lid] != mode:
            raise HoldingError("Do not mix whole-line and specific-Location quantities for the same Holding line.")
        line_mode[lid] = mode
        requested[(lid, pid)] += qty
        whole(requested[(lid, pid)])
    if not requested:
        raise HoldingError("Enter at least one positive quantity.")
    plan = []
    for (lid, pid), qty in sorted(requested.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0)):
        selected = [pid] if pid is not None else sorted(k for k, p in by_id.items() if int(p.holding_line_id) == lid)
        if qty > sum(available[k] for k in selected):
            raise HoldingError("Requested Quantity exceeds the current remaining Held Quantity. Refresh and try again.")
        left = qty
        for key in selected:
            take = min(left, available[key])
            if not take:
                continue
            before = line_totals[lid]
            plan.append(Consumption(key, lid, take, before, before - take))
            available[key] -= take
            line_totals[lid] -= take
            left -= take
            if not left:
                break
    return plan
