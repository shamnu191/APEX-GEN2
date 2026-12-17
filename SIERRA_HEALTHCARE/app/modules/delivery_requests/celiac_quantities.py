"""Read-only Celiac requirements and request-aware preparation limits.

Every open source line remains in the plan, including zero remaining, zero
stock and missing denominations. Requested quantity never comes from a client.
"""
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import operations_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.celiac_denominations.rules import CANONICAL_UOM, box_type
from SIERRA_HEALTHCARE.app.modules.celiac_denominations.services import require_healthcare
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from .quantity_eligibility import preparation_quantity_snapshots_by_line_ids


MISSING_BOX_ERROR = ("Please select Big Box or Small Box. The original requester must choose the correct Box Size "
    "through the existing approval correction workflow before preparation. For an already approved legacy request, "
    "cancel and create a new request with an explicit box choice.")
SOURCE_CHANGED_ERROR = ("Celiac PO line, Area, item, open status or requester scope changed. "
    "Review the authorized PO selection; the PO must be open and its requested lines active and not cancelled.")


def _source_lines(request_row, po_id, actor_user, *, lock, entry_ids=None):
    """Lock the PO before its lines, matching PO editing and closure.

    The header is read again after any lock wait, before the line statement is
    issued. A statement that only locks joined lines can otherwise retain the
    pre-wait open header snapshot after a competing closure commits.
    """
    if po_id is None:
        return []
    if lock:
        header = db.session.scalar(select(OperationsOrder).where(OperationsOrder.id == int(po_id))
            .with_for_update().execution_options(populate_existing=True))
        if header is None or header.is_closed or header.po_status != 'Active':
            return []
    from .celiac import eligible_celiac_lines_statement
    stmt = eligible_celiac_lines_statement(request_row, po_id=po_id).options(selectinload(OperationsOrderLine.po_type))
    if entry_ids is not None:
        stmt = stmt.where(OperationsOrderLine.id.in_(entry_ids))
    if actor_user is not None:
        from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
        stmt = apply_operations_scope(stmt.where(operations_cost_visibility_predicate(actor_user)), actor_user)
    ordered_stmt = stmt
    if lock:
        stmt = stmt.order_by(None).order_by(OperationsOrderLine.id).with_for_update(of=OperationsOrderLine)
    entries = list(db.session.scalars(stmt.execution_options(populate_existing=True)).unique())
    if lock and entries:
        # Fresh statements after all source locks also protect callers against
        # a concurrent line cancellation, even when the line was already loaded.
        from SIERRA_HEALTHCARE.app.modules.operations.closure import require_open_lines
        require_open_lines(entries)
        # Lock in canonical identity order, then restore the same business-line
        # ordering used by the preview before distributing duplicate Items.
        entries = list(db.session.scalars(ordered_stmt.execution_options(populate_existing=True)).unique())
    return entries


def _header_errors(request_row):
    from .celiac_snapshots import request_counts, snapshot_errors
    errors = []
    try:
        box_type(getattr(request_row, "box_size", None))
        request_counts(getattr(request_row, "number_of_breads", None),
                       getattr(request_row, "number_of_meals", None),
                       legacy=getattr(request_row, "celiac_calculation_snapshot", None) is None)
    except ValueError as exc:
        errors.append(str(exc))
    errors.extend(snapshot_errors(request_row))
    return errors


def celiac_po_plan(request_row, po_id, actor_user=None, *, lock=False, include_stock=True, _locked_members=None):
    """Calculate matching selected-PO Items from the saved denomination reference.

    All source lines remain visible. Duplicate Item identities share one saved
    requirement in stable PO-line order, using PO Remaining only. Physical stock
    never changes requested quantities. PO shortages limit proposed coverage,
    while the complete saved requirement remains visible and unchanged.
    """
    from .celiac_snapshots import snapshot_items
    from .services import DeliveryRequestValidationError
    require_healthcare()
    entries = (_locked_members if _locked_members is not None
               else _source_lines(request_row, po_id, actor_user, lock=lock))
    if not entries:
        raise DeliveryRequestValidationError(
            "The selected Sales PO has no eligible Celiac Tender lines in the authorized Area and requester/Warehouse scope. "
            "Choose an eligible active PO; the saved denomination configuration has not changed.")
    from .models import retained_offer_edit_id
    own_offer = retained_offer_edit_id(request_row) if getattr(request_row, "offer", None) is not None else None
    quantities = preparation_quantity_snapshots_by_line_ids([entry.id for entry in entries],
        exclude_offer_id=own_offer, celiac_request_id=getattr(request_row, 'id', None) or 0) if entries else {}
    item_ids = {entry.item_id for entry in entries if entry.item_id is not None}
    selected_box = getattr(request_row, "box_size", None)
    global_errors = _header_errors(request_row)
    applied = snapshot_items(request_row)
    has_snapshot = getattr(request_row, "celiac_calculation_snapshot", None) is not None
    legacy = {line.operations_entry_id: line for line in getattr(request_row, "lines", [])}
    if has_snapshot and not item_ids.intersection(applied):
        raise DeliveryRequestValidationError(
            "The selected Sales PO has no Items matching this request's saved denomination configuration. "
            "Select a PO with applicable configured Items; the original saved configuration is retained.")
    # A snapshot is a frozen calculation reference, including older 0257
    # master-scope snapshots. Items or categories absent from this eligible PO
    # are not requested. No snapshot rewrite or request recreation is needed.
    if not has_snapshot and not legacy:
        global_errors.append("This legacy request has no recorded item calculation. Its historical quantities cannot be reconstructed from today's denomination master. The original requester must review a new request with an explicit Bread and Meals choice.")
    stock = {}
    if include_stock and item_ids:
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
        stock = {int(row.item_id): int(row.available_qty or 0) for row in db.session.execute(available_by_item_statement(item_ids))}
    remaining_by_id = {entry.id: max(0, quantities[entry.id].bookable_qty) if entry.id in quantities else 0 for entry in entries}
    distributed = {}
    if has_snapshot:
        groups = {}
        for entry in entries:
            groups.setdefault(entry.item_id, []).append(entry)
        for item_id, group in groups.items():
            outstanding = int(applied.get(item_id, {}).get("requested_qty") or 0)
            for entry in group:
                amount = min(outstanding, remaining_by_id[entry.id])
                distributed[entry.id] = amount
                outstanding -= amount
            if outstanding:
                # The canonical requirement is never reduced to fit Remaining.
                distributed[group[-1].id] += outstanding
    result = []
    for entry in entries:
        errors = list(global_errors)
        item = entry.item
        label = getattr(item, "item_name", None) or f"PO Line {entry.line_number}"
        saved = applied.get(entry.item_id)
        existing = legacy.get(entry.id)
        if item is None or not item.is_active:
            errors.append(f"{label} has no eligible active Item Master link.")
        if has_snapshot:
            denomination = saved.get("boxes", {}).get(selected_box) if saved else None
            amount = distributed.get(entry.id, 0)
            category = saved.get("item_category") if saved else None
            breads = getattr(request_row, "number_of_breads", None)
            meals = getattr(request_row, "number_of_meals", None)
            if saved is None:
                errors.append(f"{label}: no denomination configuration was recorded for this Item in the submitted request.")
            elif amount > 0 and (
                    category not in {"BREAD", "MEALS"} or not denomination
                    or denomination.get("denomination") is None):
                errors.append(f"{label}: the applied box denomination/category is missing from this request's saved configuration.")
            if denomination is None:
                denomination = {}
            denomination_id = denomination.get("id")
            value = denomination.get("denomination")
            version = denomination.get("version")
            unit = denomination.get("unit_of_measure", CANONICAL_UOM)
        else:
            amount = int(existing.requested_qty) if existing is not None else 0
            category = getattr(existing, "celiac_item_category", None)
            breads = getattr(existing, "celiac_number_of_breads", None)
            meals = getattr(existing, "celiac_number_of_meals", None)
            denomination_id = str(existing.celiac_denomination_id) if existing and existing.celiac_denomination_id else None
            value = str(existing.celiac_denomination) if existing and existing.celiac_denomination is not None else None
            version = existing.celiac_denomination_version if existing else None
            unit = (existing.celiac_uom or CANONICAL_UOM) if existing else CANONICAL_UOM
        remaining = remaining_by_id[entry.id]
        # Unoffered demand narrows capacity for other requests without
        # posting a financial adjustment or physically reserving stock.
        # Keep the Sales PO formula distinct from its existing physical-delivery
        # guard: the former is displayed, the latter caps preparation.
        po_remaining = quantities[entry.id].remaining_qty if entry.id in quantities else 0
        required = amount > 0
        result.append({"id": str(entry.id), "entry": entry,
            "po_number": str(entry.order.external_po_number or ""), "line_number": str(entry.line_number or ""),
            "item_id": str(entry.item_id) if entry.item_id is not None else "", "item_code": getattr(item, "item_code", ""),
            "nupco_code": getattr(item, "nupco_code", ""), "item_name": label,
            "po_qty": str(entry.quantity or 0), "remaining_eligible_qty": str(remaining), "remaining_qty": str(po_remaining),
            "available_qty": str(stock.get(entry.item_id, 0)), "requested_qty": str(amount),
            "denomination": value, "denomination_id": denomination_id, "denomination_version": version,
            "unit_of_measure": unit, "item_category": category,
            "number_of_breads": breads, "number_of_meals": meals,
            "is_required": required, "box_size": selected_box,
            "error": " ".join(errors) or None, "errors": errors,
            "status": ("Invalid" if errors else "Not Required for this box" if not required else
                       "No eligible PO quantity" if remaining == 0 else "Partial preparation" if amount > remaining else "Required")})
    if not any(value["is_required"] for value in result) and not any(value["error"] for value in result):
        raise DeliveryRequestValidationError(
            "The selected Sales PO has no applicable positive quantities in this request's saved denomination configuration. "
            "Check the selected PO Items, Bread/Meals counts and box choice.")
    return result


def _sent_request_validation(request_row, selected, actor_user, *, lock):
    """Validate immutable requirements and expose current PO limits, never masters."""
    from decimal import Decimal
    from .celiac_snapshots import snapshot_items
    from .models import retained_offer_edit_id
    source_ids = {line.operations_entry_id for line in selected if line.operations_entry_id}
    entries = _source_lines(request_row, request_row.operations_order_id, actor_user,
                            lock=lock, entry_ids=source_ids)
    by_entry = {entry.id: entry for entry in entries}
    quantities = preparation_quantity_snapshots_by_line_ids(source_ids, exclude_offer_id=retained_offer_edit_id(request_row),
        celiac_request_id=request_row.id) if source_ids else {}
    global_errors = _header_errors(request_row)
    applied = snapshot_items(request_row)
    has_snapshot = getattr(request_row, "celiac_calculation_snapshot", None) is not None
    canonical = list(request_row.lines)
    if ({line.id for line in selected} != {line.id for line in canonical}
            or len(selected) != len(canonical)):
        global_errors.append("All saved Celiac request lines must remain in the response. Previously selected Items and quantities cannot be omitted.")
    totals = {}
    for line in selected:
        totals[line.item_id] = totals.get(line.item_id, 0) + int(line.requested_qty)
    if has_snapshot:
        # Warehouse selection creates the authoritative requested Item/line set.
        # Later PO/master additions must not expand already selected or finalized
        # requirements, while missing source lines remain an explicit error below.
        requested_item_ids = {line.item_id for line in canonical}
        expected = {item_id: int(item.get("requested_qty") or 0) for item_id, item in applied.items()
                    if item_id in requested_item_ids and int(item.get("requested_qty") or 0) > 0}
        if totals != expected:
            global_errors.append(
                "The requested lines do not match the saved Celiac quantities for the selected PO Items. "
                "Previously selected quantities cannot be omitted, duplicated or reduced; the saved quantities have not been overwritten.")
    result = {}
    for line in selected:
        errors = list(global_errors)
        source = by_entry.get(line.operations_entry_id)
        if source is None:
            errors.append(SOURCE_CHANGED_ERROR)
        elif (source.item_id != line.item_id or source.item is None or not source.item.is_active):
            errors.append("The canonical requested Item no longer matches an active Item on its PO Line.")
        if has_snapshot:
            item = applied.get(line.item_id)
            denomination = item.get("boxes", {}).get(request_row.box_size) if item else None
            if not denomination or denomination.get("denomination") is None:
                errors.append("The applied Celiac denomination snapshot is unavailable for this Item.")
            elif (str(line.celiac_denomination_id) != str(denomination.get("id"))
                    or line.celiac_denomination_version != denomination.get("version")
                    or line.celiac_denomination != Decimal(denomination["denomination"])
                    or line.celiac_uom != denomination.get("unit_of_measure")
                    or line.celiac_item_category != item.get("item_category")
                    or line.celiac_number_of_breads != request_row.number_of_breads
                    or line.celiac_number_of_meals != request_row.number_of_meals):
                errors.append("The requested line does not match its reviewed denomination/category/count snapshot.")
        # Legacy quantities and denomination values are retained as originally
        # submitted. Never infer historical categories or bread counts and never
        # replace their source with today's master configuration.
        remaining = max(0, quantities[line.operations_entry_id].bookable_qty) if line.operations_entry_id in quantities else 0
        # A reduced PO balance must not invalidate the historical requirement.
        # The response compiler and final locked offer services validate actual
        # prepared coverage; unselected lines remain visible with zero coverage.
        po_remaining = quantities[line.operations_entry_id].remaining_qty if line.operations_entry_id in quantities else 0
        errors = list(dict.fromkeys(errors))
        result[str(line.id)] = {"request_line_id": str(line.id), "requested_qty": str(line.requested_qty),
            "remaining_eligible_qty": str(remaining), "remaining_qty": str(po_remaining),
            "denomination": str(line.celiac_denomination) if line.celiac_denomination is not None else None,
            "denomination_version": line.celiac_denomination_version, "unit_of_measure": line.celiac_uom,
            "item_category": line.celiac_item_category,
            "box_size": getattr(request_row, "box_size", None), "error": " ".join(errors) or None, "errors": errors}
    return result


def celiac_request_validation(request_row, actor_user=None, *, lock=False, lines=None):
    """Keep applied requested quantities stable before and after every response."""
    if not request_row.is_celiac:
        return {}
    require_healthcare()
    selected = list(lines if lines is not None else request_row.lines)
    if request_row.celiac_note_id:
        from ..celiac_notes.intake import validate
        return validate(request_row, lock=lock)
    return _sent_request_validation(request_row, selected, actor_user, lock=lock)


celiac_response_validation = celiac_request_validation
