"""Read-only coverage of canonical Delivery Request requirements.

Stock availability is an estimate, never a Warehouse response or a reservation.
Saved response coverage uses original requested units, not the sum of unrelated
replacement units. Historical substitutions without an explicit mapping retain
their original non-percentage state. New validated declarations use separately
recorded original coverage, without inferring any physical conversion ratio.
The pure arithmetic contract is mirrored and parity-tested in delivery_coverage.js.
"""
from __future__ import annotations

from collections import defaultdict


def _quantity(value):
    raw = str(value if value is not None else "").strip()
    return int(raw) if raw.isascii() and raw.isdigit() else None


def _percent(covered, requested):
    # Integer arithmetic preserves BIGINT quantities and rounds half up at 0.1%.
    return ((covered * 1000 + requested // 2) // requested) / 10


def coverage_line(row):
    requested, covered = _quantity(row.get("requested")), _quantity(row.get("covered"))
    percent, uncovered = None, None
    if row.get("valid") is False or requested is None or (row.get("covered") is not None and covered is None):
        state = "invalid"
    elif requested == 0:
        state = "empty"
    elif row.get("comparable") is False or covered is None:
        state = "indeterminate"
    elif covered > requested:
        state = "invalid"
    else:
        percent, uncovered = _percent(covered, requested), str(requested - covered)
        state = "full" if covered == requested else "zero" if covered == 0 else "partial"
    return {"request_line_id": str(row.get("request_line_id", row.get("id", ""))),
        "item_id": str(row.get("item_id", "")), "item_name": row.get("item_name") or "",
        "item_code": row.get("item_code") or "", "requested": str(requested) if requested is not None else str(row.get("requested") or ""),
        "covered": str(covered) if covered is not None else None, "uncovered": uncovered,
        "percent": percent, "state": state, "note": row.get("note") or ""}


def coverage_summary(rows, *, kind="response", awaiting=False, collective=False,
                     proposed_item_count=0, has_replacement=False, label=None):
    lines = [coverage_line(row) for row in rows]
    result = {"kind": kind, "label": label or ("Available Stock Coverage" if kind == "available" else "Warehouse Response Coverage"),
        "state": "empty", "percent": None, "text": "Enter requested quantities", "message": "", "lines": lines,
        "requested_item_count": len(lines), "proposed_item_count": proposed_item_count,
        "partial_item_count": sum(row["state"] == "partial" for row in lines), "has_replacement": bool(has_replacement)}
    if awaiting:
        return {**result, "state": "awaiting", "text": "Awaiting Warehouse Response",
                "message": "Available stock is not a prepared Warehouse response."}
    if not lines:
        return result
    if any(row["state"] == "invalid" for row in lines):
        return {**result, "state": "invalid", "text": "Invalid coverage",
            "message": "Correct the highlighted quantities or stock selections. An overproposal is not full coverage."}
    if any(row["state"] == "indeterminate" for row in lines):
        return {**result, "state": "indeterminate",
            "text": "Collective proposal — equivalence not defined" if collective else "Coverage not comparable",
            "message": "Requested coverage and replacement stock are separate proposal quantities. No conversion ratio is configured; requester review is required."
                if collective else "Eligible stock or a valid item-equivalence mapping is unavailable."}
    if any(row["state"] == "empty" for row in lines):
        return {**result, "message": "A positive requested quantity is required before coverage can be calculated."}
    first = lines[0]
    same_item = bool(first["item_id"]) and all(row["item_id"] == first["item_id"] for row in lines)
    same_ratio = all(int(row["covered"]) * int(first["requested"]) == int(first["covered"]) * int(row["requested"]) for row in lines)
    if not same_item and not same_ratio:
        return {**result, "state": "indeterminate", "text": "Per-item coverage",
            "message": "Different items have no configured unit equivalence; coverage is shown per requested item."}
    requested = sum(int(row["requested"]) for row in lines)
    covered = sum(int(row["covered"]) for row in lines)
    percent = _percent(covered, requested)
    state = "full" if covered == requested else "zero" if covered == 0 else "partial"
    return {**result, "state": state, "percent": percent,
        "text": "100% Covered" if state == "full" else f"{percent:g}% {'Not Covered' if state == 'zero' else 'Partially Covered'}"}


def available_stock_coverage(rows):
    """Consume each item's read-only display pool once across repeated PO lines."""
    rows, pool = list(rows), {}
    for row in rows:
        item_id, amount = str(row.get("item_id", "")), _quantity(row.get("available"))
        if amount is not None:
            pool[item_id] = min(amount, pool.get(item_id, amount))
    normalized = []
    for row in rows:
        item_id, requested = str(row.get("item_id", "")), _quantity(row.get("requested"))
        amount = pool.get(item_id)
        if amount is None or requested is None:
            normalized.append({**row, "covered": None, "comparable": False})
        else:
            covered = min(amount, requested)
            pool[item_id] -= covered
            normalized.append({**row, "covered": str(covered)})
    return coverage_summary(normalized, kind="available")


def _identity(line):
    item = getattr(line, "item", None)
    return {"request_line_id": str(line.id), "item_id": str(line.item_id),
        "item_name": str(getattr(item, "item_name", "") or ""),
        "item_code": str(getattr(item, "item_code", "") or ""), "requested": str(line.requested_qty)}


def delivery_response_coverage(delivery_request, comparison_groups=None, *, warehouse=False):
    """One scoped presenter for requester, Warehouse, schedule and HTTP responses.

    No browser draft is read here. The offer is an already saved canonical
    response. ``comparison_groups`` narrows the scope for a schedule/requester
    projection; it never grants access to hidden group members or their stock.
    """
    visible_lines = list(delivery_request.lines)
    if comparison_groups is not None:
        visible = {int(original["line"].id) for group in comparison_groups for original in group.get("originals", ())}
        visible_lines = [line for line in visible_lines if int(line.id) in visible]
    offer = getattr(delivery_request, "offer", None)
    public_statuses = {"AWAITING_RESPONSE", "ACCEPTED", "CONVERTED_TO_BOOKING", "UNABLE_TO_SUPPLY",
                       "REJECTED", "EXPIRED", "CANCELLED", "CHANGES_REQUESTED"}
    if offer is None or str(getattr(offer, "status", "")) not in public_statuses:
        return coverage_summary([dict(_identity(line), covered=None) for line in visible_lines], awaiting=True)
    visible_ids = {int(line.id) for line in visible_lines}
    offers = {int(line.delivery_request_line_id): line for line in offer.lines}
    proposed_items, collective_undefined, has_replacement, rows = set(), False, False, []
    requested_by_id = {int(line.id): line for line in visible_lines}
    from .declared_coverage import group_coverage_is_declared, private_coverage_is_declared
    private_declared = private_coverage_is_declared(offer)
    groups_cache = {}
    asn_coverage = None
    for original in visible_lines:
        row = dict(_identity(original), covered="0")
        proposed = offers.get(int(original.id))
        if proposed is None or not proposed.is_stock_proposed:
            rows.append(row)
            continue
        declared = int(proposed.original_qty_consumed or 0)
        row["covered"] = str(declared)
        group = getattr(proposed, "replacement_group", None)
        owner = getattr(proposed, "fulfillment_owner_line", None) or proposed
        physical = list(owner.fulfillment_groups)
        if not physical and offer.status == "ACCEPTED" and getattr(delivery_request, "is_po_delivery", False):
            # A submitted ASN commits original PO units. Its physical stock may
            # be chosen later and is recorded only on the canonical booking.
            if getattr(offer, 'shared_asn', None):
                proposed_items.add(int(original.item_id))
                row['note'] = 'Existing ASN shared. No additional quantity was booked.'
                rows.append(row)
                continue
            if asn_coverage is None:
                from sqlalchemy import select
                from SIERRA_HEALTHCARE.app.extensions import db
                from ..asn_booking.models import ASNBooking
                from ..operations.models import OperationsBooking as B
                asn_coverage = {rid: (item, qty) for rid, item, qty in db.session.execute(
                    select(B.source_delivery_request_line_id, B.item_id, B.booked_qty)
                    .join(ASNBooking, ASNBooking.id == B.booking_header_id)
                    .where(B.source_workflow_cycle == offer.workflow_cycle,
                           B.source_delivery_request_line_id.in_(visible_ids)))}
            if declared > 0 and asn_coverage.get(original.id) == (original.item_id, declared):
                proposed_items.add(int(original.item_id))
                row["note"] = "PO quantity booked on ASN. Batch allocation is tracked separately."
                rows.append(row)
                continue
        if declared <= 0 or not physical:
            row["valid"] = False
        if group is not None and getattr(group, "mapping_mode", "EXPLICIT") == "COLLECTIVE":
            gid = int(group.id)
            if gid not in groups_cache:
                group_ids = {int(member.request_line_id) for member in group.originals}
                exact = defaultdict(int)
                for item in group.items:
                    for mapping in item.mappings:
                        mapped = mapping.original
                        request_line = mapped.request_line
                        if int(item.item_id) == int(request_line.item_id) and int(mapping.physical_qty) == int(mapping.satisfied_qty):
                            exact[int(mapped.request_line_id)] += int(mapping.satisfied_qty)
                # Legacy original-only baskets have equal canonical products,
                # so identical quantities can be verified without a conversion.
                if not exact and getattr(proposed, "preparation_method", None) != "REPLACEMENT":
                    needed = defaultdict(int)
                    for member in group.originals:
                        needed[int(member.request_line.item_id)] += int(member.qty_to_satisfy)
                    actual = defaultdict(int)
                    for item in physical:
                        actual[int(item["item_id"])] += int(item["quantity"])
                    if dict(needed) == dict(actual):
                        exact.update({int(member.request_line_id): int(member.qty_to_satisfy) for member in group.originals})
                declared_group = group_coverage_is_declared(group,
                    [value for value in offer.lines if value.replacement_group_id == group.id], requested_by_id, visible_ids)
                groups_cache[gid] = (group_ids <= visible_ids, exact, declared_group)
            full_scope, exact, declared_group = groups_cache[gid]
            substituted = exact.get(int(original.id), 0) != declared
            has_replacement |= substituted
            if not full_scope or (substituted and not declared_group):
                row.update(comparable=False, note="Collective replacement equivalence is not defined." if full_scope else "Group details are outside your authorized scope.")
                collective_undefined = True
                has_replacement = True
            if full_scope:
                proposed_items.update(int(item["item_id"]) for item in physical)
        else:
            proposed_items.update(int(item["item_id"]) for item in physical)
            explicit_replacement = getattr(proposed, "preparation_method", None) == "REPLACEMENT"
            replacements = explicit_replacement or any(int(item["item_id"]) != int(original.item_id) for item in physical)
            has_replacement |= replacements
            if group is not None:
                # Explicit mappings record original satisfied units separately
                # from physical substitution quantities.
                mapped = sum(int(mapping.satisfied_qty) for item in group.items for mapping in item.mappings
                             if int(mapping.original.request_line_id) == int(original.id))
                if mapped != declared:
                    row["valid"] = False
            elif explicit_replacement:
                # New declared coverage is independent of all physical products,
                # including original-only replacement. Legacy NULL retains its rules.
                if declared > int(original.requested_qty):
                    row["valid"] = False
            elif not replacements:
                if sum(int(item["quantity"]) for item in physical) != declared:
                    row["valid"] = False
            elif replacements and private_declared:
                # Private/Cash has a mandatory existing physical/fulfilled
                # equality, checked at submission. Check its persisted values
                # without changing any historical pre-V3 equivalence decision.
                if (sum(int(item["quantity"]) for item in physical) != declared
                        or declared > int(original.requested_qty)):
                    row["valid"] = False
            elif replacements:
                # A legacy/plain-line proposal may record an intended original
                # quantity but no verified physical-to-original equivalence.
                # Its declared commitment remains visible in the comparison;
                # it must not become a fabricated coverage percentage.
                row.update(comparable=False, note="Replacement equivalence is not defined.")
        rows.append(row)
    result = coverage_summary(rows, collective=collective_undefined,
        proposed_item_count=len(proposed_items), has_replacement=has_replacement)
    if str(offer.status) in {"REJECTED", "EXPIRED", "CANCELLED", "CHANGES_REQUESTED"}:
        result["label"] = "Previous Warehouse Response Coverage"
        result["message"] = "This saved proposal is not a current approved stock commitment. " + result["message"]
    return result


def reviewed_response_coverage(request_row, normalized, plans):
    """Coverage after the existing canonical stock/approval preflight validates."""
    by_id = {int(line.id): line for line in request_row.lines}
    by_decision = {int(row["request_line_id"]): row for row in normalized}
    plan_by_line = {int(rid): plan for plan in plans for rid in plan["originals"]}
    items, rows, collective, replacement = set(), [], False, False
    for rid, original in by_id.items():
        decision = by_decision[rid]
        covered = int(decision["original_qty_consumed"])
        row = dict(_identity(original), covered=str(covered))
        plan = plan_by_line.get(rid)
        owner = int(plan["owner_request_line_id"]) if plan and plan.get("mapping_mode") == "COLLECTIVE" else rid
        physical = by_decision[owner].get("fulfillments", ())
        items.update(int(child["item_id"]) for child in physical)
        if covered and plan and plan.get("mapping_mode") == "COLLECTIVE":
            exact = sum(int(source["quantity"]) for source in plan.get("original_stock_sources", {}).get(rid, ()))
            has_exact_mapping = any(int(source["quantity"]) > 0
                for entries in plan.get("original_stock_sources", {}).values() for source in entries)
            if not exact and not has_exact_mapping and decision.get("preparation_method") != "REPLACEMENT":
                needed, actual = defaultdict(int), defaultdict(int)
                for member_id, amount in plan['originals'].items():
                    needed[int(by_id[int(member_id)].item_id)] += int(amount)
                for child in physical:
                    actual[int(child['item_id'])] += int(child['physical_qty'])
                if dict(needed) == dict(actual):
                    exact = covered
            from .declared_coverage import DECLARED_GROUP_REMARKS
            if exact != covered:
                replacement = True
                if plan.get("remarks") != DECLARED_GROUP_REMARKS:
                    row.update(comparable=False, note="Collective replacement equivalence is not defined.")
                    collective = True
        elif covered:
            explicit_replacement = decision.get("preparation_method") == "REPLACEMENT"
            replaced = explicit_replacement or any(int(child["item_id"]) != int(original.item_id) for child in physical)
            replacement |= replaced
            if replaced and plan is None and not explicit_replacement:
                row.update(comparable=False, note="Replacement equivalence is not defined.")
        rows.append(row)
    return coverage_summary(rows, collective=collective, proposed_item_count=len(items), has_replacement=replacement)
