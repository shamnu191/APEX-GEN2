"""Read-only allocation presentation. Source positions always remain distinct."""
from decimal import Decimal
import re
import unicodedata
from . import rules

MULTIPLE_DATES = "Multiple Dates — See Location Allocation"
RECONCILIATION_ERROR = "Allocation totals or physical sources do not reconcile. Recalculate and review before downloading or booking."


def batch_key(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split()).casefold()


def units(value):
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value)):
        raise rules.AllocationError(RECONCILIATION_ERROR)
    result = int(value)
    if result > rules.INT64_MAX:
        raise rules.AllocationError(RECONCILIATION_ERROR)
    return result


def batch_rows(row):
    """One displayed batch per canonical PO line + Item + normalized batch text.

    Conflicting dates are explicitly represented, never chosen from one receipt.
    This function does not alter any of the source dictionaries or identities.
    """
    grouped, seen = {}, set()
    for source in row.get("batches", []):
        source_id = rules.identity(source.get("allocation_id"), "Stock source")
        rules.identity(source.get("inventory_id"), "Inventory receipt")
        rules.identity(source.get("location_id"), "Location")
        qty = units(source.get("qty"))
        owners = source.get("eligible_item_ids", (str(source.get("item_id")),))
        if source_id in seen or qty <= 0 or str(row.get("item_id")) not in owners:
            raise rules.AllocationError(RECONCILIATION_ERROR)
        seen.add(source_id)
        normalized = batch_key(source.get("batch"))
        if not normalized:
            raise rules.AllocationError("A physical source has no batch identity. Recalculate and review before downloading or booking.")
        key = (str(row["id"]), str(row["item_id"]), normalized)
        group = grouped.setdefault(key, {"batch": " ".join(str(source["batch"]).split()), "batch_key": normalized,
            "qty": 0, "mfg_dates": set(), "exp_dates": set(), "source_positions": 0})
        group["qty"] += qty; group["source_positions"] += 1
        group["mfg_dates"].add(source.get("mfg_date") or None)
        group["exp_dates"].add(source.get("exp_date") or None)
    result = []
    for group in grouped.values():
        result.append({"batch": group["batch"], "batch_key": group["batch_key"], "qty": str(group["qty"]),
            "mfg_date": next(iter(group["mfg_dates"])) if len(group["mfg_dates"]) == 1 else MULTIPLE_DATES,
            "exp_date": next(iter(group["exp_dates"])) if len(group["exp_dates"]) == 1 else MULTIPLE_DATES,
            "source_positions": group["source_positions"]})
    if sum(int(group["qty"]) for group in result) != units(row.get("qty")):
        raise rules.AllocationError(RECONCILIATION_ERROR)
    return result


def validate_sources(rows):
    """Reconcile all three projections and the shared exact-source budget."""
    seen, metadata, totals = set(), {}, {}
    for row in rows:
        lid = rules.identity(row.get("id"), "PO line")
        if lid in seen: raise rules.AllocationError(RECONCILIATION_ERROR)
        seen.add(lid)
        batch_rows(row)
        for source in row.get("batches", []):
            sid = str(source["allocation_id"])
            values = tuple(source.get(k) for k in ("inventory_id", "item_id", "location_id", "warehouse_id", "batch", "mfg_date", "exp_date", "available_qty"))
            if sid in metadata and metadata[sid] != values: raise rules.AllocationError(RECONCILIATION_ERROR)
            metadata[sid] = values; totals[sid] = totals.get(sid, 0) + units(source["qty"])
            if source.get("available_qty") is not None and totals[sid] > units(source["available_qty"]):
                raise rules.AllocationError(RECONCILIATION_ERROR)


def present(row):
    """Explain eligibility without changing requested or actually allocated units."""
    row = dict(row)
    qty, remaining = units(row.get("qty", "0")), units(row.get("remaining", "0"))
    requested = units(row["requested_qty"]) if row.get("requested_qty") is not None else remaining
    reason = row.get("invalid_reason") or ""
    if row.get("eligible"):
        status = "Fully Allocated" if qty == requested else "Partial — Ready to Book"
        note = (f"{qty:,} units can be booked. The remaining {max(0, requested - qty):,} units were not allocated."
                if qty < requested else f"{qty:,} units can be booked.")
        tone = "ready"
    elif reason or remaining <= 0:
        status, tone = "Needs Attention", "attention"
        note = reason or "PO Line Has No Remaining Quantity"
    elif row.get("below_minimum") or "below selected Minimum" in row.get("validation", ""):
        status, tone, note = "Below Minimum", "skipped", "Skipped — Below Minimum Coverage"
    elif row.get("validation", "").startswith(("Manual quantity", "Manually set")):
        status, tone, note = "Needs Attention", "attention", row["validation"]
    elif not qty:
        status, tone, note = "No Stock", "skipped", "Skipped — No Eligible Stock"
    else:
        status, tone, note = "Needs Attention", "attention", row.get("validation") or "Recalculate the allocation"
    row.update(allocation_status=status, status_tone=tone, status_note=note, display_batches=batch_rows(row))
    return row
