"""Validate editor identities without replacing canonical stock authority.

InventoryReceiptLocation.id is the exact batch/location allocation key. Optional
receipt/location hints are checked against that key, never used as another stock
source. Old clients that supply the canonical allocation key remain supported.
"""
from __future__ import annotations

from hashlib import sha256
import json
from uuid import UUID

from .group_rules import MAX_BIGINT, positive_int64
from .validation_errors import line_validation_error


def _error(message, lines, field="stock", *, status=400):
    safe_ids = [int(value) for value in lines if str(value).isascii() and str(value).isdigit()]
    error = line_validation_error(message, safe_ids, kind=field)
    error.status_code = status
    return error


def _rows(value, label, lines=(), maximum=2000):
    if not isinstance(value, list) or len(value) > maximum or any(not isinstance(row, dict) for row in value):
        raise _error(f"{label} is invalid. Reopen the affected stock selection.", lines)
    return value


def response_version(payload):
    value = payload.get("version", 0)
    text = str(value)
    if not text.isascii() or not text.isdigit() or int(text) > MAX_BIGINT:
        raise ValueError("The response version is invalid. Reload the current Delivery Request.")
    return int(text)


def submission_identity(payload):
    """A browser retry has one stable UUID and the same complete payload."""
    raw = payload.get("submission_key")
    if raw is None:
        return None, None
    try:
        key = str(UUID(str(raw)))
    except (TypeError, ValueError, AttributeError):
        raise ValueError("The response submission identity is invalid. Reopen the saved draft.") from None
    if key != str(raw).lower():
        raise ValueError("The response submission identity is invalid.")
    content = {key: value for key, value in payload.items() if key != "submission_key"}
    try:
        fingerprint = sha256(json.dumps(content, sort_keys=True, separators=(",", ":"),
                                       ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
    except (TypeError, ValueError):
        raise ValueError("The response contains an invalid numeric or stock value.") from None
    return key, fingerprint


def stock_entries(payload):
    """Yield (canonical requested-line IDs, selected item, exact allocations)."""
    if payload.get("workflow") == "STOCK_RESPONSE_V2":
        for row in _rows(payload.get("original_stock", []), "Original stock"):
            yield [row.get("request_line_id")], row.get("item_id"), row.get("allocations")
        for group in _rows(payload.get("groups", []), "Replacement groups"):
            originals = _rows(group.get("originals"), "Replacement requested lines")
            ids = [row.get("request_line_id") for row in originals]
            for item in _rows(group.get("items"), "Replacement items", ids):
                yield ids, item.get("item_id"), item.get("allocations")
    else:
        for row in _rows(payload.get("lines", []), "Response lines"):
            ids = [row.get("request_line_id")]
            if row.get("disposition") in {"UNABLE_TO_SUPPLY", "SUGGESTED"}:
                continue
            children = row.get("fulfillments")
            if children:
                for item in _rows(children, "Selected stock items", ids):
                    yield ids, item.get("item_id", item.get("actual_item_id")), item.get("allocations")
            else:
                yield ids, row.get("actual_item_id"), row.get("allocations")


def validate_editor_input(payload, request_row):
    """Annotate missing identity/quantity errors before stock compilation."""
    if not isinstance(payload, dict):
        raise ValueError("A complete Warehouse response is required.")
    if any(field in payload for field in ('request_type', 'request_mode', 'replacement_allowed', 'allowed', 'type', 'group_allowed')):
        raise ValueError('Request type and Replacement Allowed are fixed by the original Sales request.')
    response_version(payload)
    cycle = int(getattr(request_row, 'workflow_cycle', 1) or 1)
    supplied_cycle = payload.get('workflow_cycle', 1)
    if type(supplied_cycle) is not int or supplied_cycle != cycle:
        raise _error('This request was reopened. Reload and prepare a fresh Warehouse response for its current cycle.', [], status=409)
    submission_identity(payload)
    by_id = {int(line.id): line for line in request_row.lines}
    valid = set(by_id)
    supplied_request = payload.get("request_id")
    if supplied_request is not None and str(supplied_request) != str(request_row.id):
        raise ValueError("The selected stock belongs to a different Delivery Request.")
    if payload.get("workflow") not in (None, "STOCK_RESPONSE_V2"):
        raise ValueError("This stock response format is not supported. Reopen the request.")
    if payload.get("workflow") == "STOCK_RESPONSE_V2":
        for group in _rows(payload.get("groups", []), "Replacement groups"):
            for original in _rows(group.get("originals"), "Replacement requested lines"):
                rid = positive_int64(original.get("request_line_id"), "Requested Line")
                if rid not in valid:
                    raise ValueError("A replacement requested line does not belong to this Delivery Request.")
                try:
                    amount = positive_int64(original.get("qty_to_satisfy"), "Quantity to Satisfy")
                    if amount > int(by_id[rid].requested_qty):
                        raise ValueError("Quantity to Satisfy exceeds this line's Requested Quantity.")
                except ValueError as exc:
                    raise _error(str(exc), [rid], "quantity_to_satisfy") from exc
    for raw_ids, raw_item, allocations in stock_entries(payload):
        ids = set()
        for raw_id in raw_ids:
            rid = positive_int64(raw_id, "Requested Line")
            if rid not in valid:
                raise ValueError("A selected requested line does not belong to this Delivery Request.")
            ids.add(rid)
        try:
            positive_int64(raw_item, "Selected Item")
        except ValueError as exc:
            raise _error(str(exc), ids, "item") from exc
        entries = _rows(allocations, "Batch / Location selections", ids, 1000)
        if not entries:
            raise _error("Select an eligible Batch / Location and enter Quantity to Select.", ids, "location")
        for entry in entries:
            try:
                positive_int64(entry.get("allocation_id"), "Batch / Location selection")
            except ValueError as exc:
                raise _error("Select an actual eligible Batch / Location for this item.", ids, "location") from exc
            try:
                positive_int64(entry.get("quantity"), "Quantity to Select")
            except ValueError as exc:
                raise _error(str(exc), ids, "quantity") from exc
            for key, label in (("location_id", "Location"), ("inventory_id", "Batch")):
                if key in entry:
                    try:
                        positive_int64(entry[key], label)
                    except ValueError as exc:
                        raise _error(f"Select a valid {label} for this stock row.", ids, key) from exc


def validate_source_identity_hints(payload, sources):
    """Verify optional browser hints against already-authorized local sources."""
    for raw_ids, _item_id, allocations in stock_entries(payload):
        ids = [int(value) for value in raw_ids]
        for entry in allocations:
            source = sources.get(int(entry["allocation_id"]))
            if source is None:
                continue  # The canonical source validator reports missing stock.
            for key, actual, label in (("location_id", source.location_id, "Location"),
                                       ("inventory_id", source.receipt_id, "Batch")):
                if key in entry and int(entry[key]) != int(actual):
                    raise _error(f"The selected {label} no longer matches this stock source. Reopen its available stock.",
                                 ids, key, status=409)


def review_summary(request_row, normalized, plans, sources):
    """Describe checked actual batches and separately recorded original coverage."""
    by_id = {int(line.id): line for line in request_row.lines}
    by_decision = {int(row["request_line_id"]): row for row in normalized}
    plan_by_line = {rid: plan for plan in plans for rid in plan["originals"]}
    result = []
    for rid, original in by_id.items():
        if rid not in by_decision:
            from .request_quantities import response_requested_quantity
            if response_requested_quantity(original) == 0:
                continue
        row = by_decision[rid]
        plan = plan_by_line.get(rid)
        owner = int(plan["owner_request_line_id"]) if plan and plan.get("mapping_mode") == "COLLECTIVE" else rid
        physical = by_decision[owner].get("fulfillments", [])
        exact = (sum(int(value["quantity"]) for value in plan.get("original_stock_sources", {}).get(rid, []))
                 if plan else sum(int(child["physical_qty"]) for child in row.get("fulfillments", [])
                                 if int(child["item_id"]) == int(original.item_id)))
        if row.get("preparation_method") == "REPLACEMENT":
            exact = 0
        entries = []
        for child in physical:
            for source_id, quantity in child["allocations"]:
                source = sources[int(source_id)]
                receipt = source.receipt
                entries.append({"allocation_id": str(source.id), "item_id": str(receipt.item_id),
                    "item_code": receipt.item.item_code, "item_name": receipt.item.item_name,
                    "replacement": int(child["item_id"]) != int(original.item_id),
                    "inventory_id": str(receipt.id), "location_id": str(source.location_id),
                    "warehouse": source.location.warehouse.warehouse_code if source.location.warehouse else source.location.main_location,
                    "location": source.location.display_name, "batch": receipt.batch,
                    "mfg_date": receipt.mfg_date.isoformat() if receipt.mfg_date else None,
                    "expiry": receipt.exp_date.isoformat() if receipt.exp_date else None, "quantity": str(quantity)})
        covered = int(row["original_qty_consumed"])
        result.append({"request_line_id": str(rid), "requested_qty": str(original.requested_qty),
            "original_qty": str(exact), "replacement_coverage_qty": str(max(0, covered-exact)),
            "proposed_coverage_qty": str(covered), "uncovered_qty": str(max(0, int(original.requested_qty)-covered)),
            "status": row["disposition"], "shared_group": bool(plan and len(plan["originals"]) > 1),
            "stock_owner_request_line_id": str(owner), "stock": entries,
            "remarks": row.get("unable_remark") or ""})
    return {"lines": result, "requested_lines": len(result),
        "fully_covered_lines": sum(row["uncovered_qty"] == "0" for row in result),
        "partially_covered_lines": sum(row["uncovered_qty"] != "0" and row["proposed_coverage_qty"] != "0" for row in result),
        "replacement_lines": sum(row["replacement_coverage_qty"] != "0" for row in result),
        "unable_lines": sum(row["status"] == "UNABLE_TO_SUPPLY" for row in result), "invalid_lines": 0}
