"""0161 completion evidence. No stock writes, reference-only guesses or commits."""
from __future__ import annotations
from copy import deepcopy
from . import rules


def saved_snapshot(draft):
    """Immutable audit copy of the previously saved proposal, including quantities."""
    return {"version": draft.version, "status": draft.status,
            "filters": deepcopy(draft.filter_context or {}),
            "lines": [{"operations_entry_id": str(line.operations_entry_id),
                       "reference": line.booking_reference,
                       "delivery_date": line.delivery_date.isoformat() if line.delivery_date else None,
                       "proposed_qty": str(line.proposed_qty),
                       "snapshot": deepcopy(line.snapshot)} for line in draft.lines]}


def _batches(rows, qty_name):
    result = {}
    for row in rows:
        source = int(getattr(row, "inventory_allocation_id"))
        receipt = int(getattr(row, "inventory_receipt_id"))
        qty = int(getattr(row, qty_name))
        if source <= 0 or receipt <= 0 or qty <= 0 or (source, receipt) in result:
            raise ValueError("Invalid canonical batch evidence")
        result[(source, receipt)] = qty
    return result


def linked_completion(draft, bookings):
    """Return proof only when every stored FK and batch matches a canonical booking.

    Typed references are checked for consistency, NEVER used to discover bookings.
    Cancelled/delivered bookings are still historical completions, not new drafts.
    Incomplete, changed or ambiguous evidence stays active for manual review.
    """
    if draft.status != "DRAFT" or not draft.lines:
        return None
    try:
        ids, rows, entries, references, timestamps = [], [], {}, set(), []
        for line in draft.lines:
            if not line.booking_id or int(line.booking_id) in ids:
                return None
            booking = bookings.get(int(line.booking_id))
            snapshot = line.snapshot
            if booking is None or not isinstance(snapshot, dict):
                return None
            header = booking.booking_header
            if (int(booking.operations_entry_id) != int(line.operations_entry_id)
                or int(booking.booked_qty) != int(line.proposed_qty)
                or int(booking.item_id) != int(snapshot["item_id"])
                or int(snapshot["id"]) != int(line.operations_entry_id)
                or int(snapshot["qty"]) != int(line.proposed_qty)
                or int(header.operations_order_id) != int(snapshot["order_id"])
                or booking.fulfillment_mode != "NORMAL"
                or booking.created_by != draft.created_by
                or header.booking_ref != line.booking_reference
                or booking.booking_ref != header.booking_ref
                or booking.created_at is None or booking.created_at < draft.created_at):
                return None
            expected = _batches(line.batches, "proposed_qty")
            snapshot_batches = {(int(b["allocation_id"]), int(b["inventory_id"])): int(b["qty"])
                                for b in snapshot["batches"]}
            if (not expected or sum(expected.values()) != int(line.proposed_qty)
                or len(snapshot_batches) != len(snapshot["batches"]) or snapshot_batches != expected):
                return None
            matched = False
            for allocation in booking.batch_allocations:
                if (int(allocation.operations_booking_id) == int(booking.id)
                    and int(allocation.operations_entry_id) == int(line.operations_entry_id)
                    and int(allocation.item_id) == int(booking.item_id)
                    and int(allocation.allocated_qty) == int(line.proposed_qty)
                    and _batches(allocation.lines, "allocated_qty") == expected):
                    matched = True
                    break
            if not matched:
                return None
            ids.append(int(booking.id)); rows.append(deepcopy(snapshot)); references.add(header.booking_ref)
            timestamps.append(booking.created_at)
            entries[str(line.operations_entry_id)] = {"reference": line.booking_reference,
                "delivery_date": line.delivery_date.isoformat() if line.delivery_date else None}
        digest = rules.digest({"review": rules.proposal_digest(rows),
            "ids": sorted(int(line.operations_entry_id) for line in draft.lines), "entries": entries})
        return {"booking_ids": ids, "references": sorted(references),
                "booked_at": max(timestamps), "submission_digest": digest}
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
