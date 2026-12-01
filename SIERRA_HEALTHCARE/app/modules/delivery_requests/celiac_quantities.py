"""Read-only complete Celiac planning and final all-line revalidation.

Every open source line remains in the plan, including zero remaining, zero
stock and missing denominations. Requested quantity never comes from a client.
"""
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import operations_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.celiac_denominations.rules import BOX_TYPES, CANONICAL_UOM, box_type, requested_quantity
from SIERRA_HEALTHCARE.app.modules.celiac_denominations.services import denominations_by_item, require_healthcare
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids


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
    if lock:
        stmt = stmt.order_by(None).order_by(OperationsOrderLine.id).with_for_update(of=OperationsOrderLine)
    entries = list(db.session.scalars(stmt.execution_options(populate_existing=True)).unique())
    if lock and entries:
        # Fresh statements after all source locks also protect callers against
        # a concurrent line cancellation, even when the line was already loaded.
        from SIERRA_HEALTHCARE.app.modules.operations.closure import require_open_lines
        require_open_lines(entries)
    return entries


def _header_errors(request_row):
    errors = []
    try:
        box_type(getattr(request_row, "box_size", None))
    except ValueError:
        errors.append(MISSING_BOX_ERROR)
    meals = getattr(request_row, "number_of_meals", None)
    if isinstance(meals, bool) or not str(meals or "").isdigit() or int(meals) <= 0:
        errors.append("Number of Meals must be a positive whole number. Requester correction is required.")
    return errors


def celiac_po_plan(request_row, po_id, actor_user=None, *, lock=False, include_stock=True):
    """Return all authorized open PO lines; errors are data, never hidden rows."""
    require_healthcare()
    entries = _source_lines(request_row, po_id, actor_user, lock=lock)
    entry_ids = [entry.id for entry in entries]
    quantities = tracking_quantity_snapshots_by_line_ids(entry_ids) if entry_ids else {}
    items = {entry.item_id for entry in entries if entry.item_id is not None}
    selected_box = getattr(request_row, "box_size", None)
    global_errors = _header_errors(request_row)
    meals = getattr(request_row, "number_of_meals", None)
    denominations = denominations_by_item(items, selected_box, lock=lock) if selected_box in BOX_TYPES else {}
    stock = {}
    if include_stock and items:
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
        stock = {int(row.item_id): int(row.available_qty or 0) for row in db.session.execute(available_by_item_statement(items))}
    result = []
    for entry in entries:
        errors = list(global_errors)
        item = entry.item
        denomination = denominations.get(entry.item_id)
        amount = None
        required = bool(denomination.is_required) if denomination is not None else True
        label = getattr(item, "item_name", None) or f"PO Line {entry.line_number}"
        if item is None or not item.is_active:
            errors.append(f"{label} has no eligible active Item Master link.")
        if selected_box in BOX_TYPES:
            if denomination is None or denomination.denomination is None:
                errors.append(f"{BOX_TYPES[selected_box]} denomination not configured for {label}.")
            elif not global_errors:
                try:
                    amount = requested_quantity(denomination.denomination, meals,
                        is_required=required, unit_of_measure=denomination.unit_of_measure)
                except ValueError as exc:
                    errors.append(f"{label}: {exc}")
        remaining = max(0, quantities[entry.id].bookable_qty) if entry.id in quantities else 0
        if amount is not None and amount > remaining:
            errors.append(f"Requested Quantity {amount:,} exceeds Remaining Eligible Quantity {remaining:,} by {amount-remaining:,}.")
        result.append({"id": str(entry.id), "entry": entry,
            "po_number": str(entry.order.external_po_number or ""), "line_number": str(entry.line_number or ""),
            "item_id": str(entry.item_id) if entry.item_id is not None else "", "item_code": getattr(item, "item_code", ""),
            "nupco_code": getattr(item, "nupco_code", ""), "item_name": label,
            "po_qty": str(entry.quantity or 0), "remaining_eligible_qty": str(remaining), "remaining_qty": str(remaining),
            "available_qty": str(stock.get(entry.item_id, 0)), "requested_qty": str(amount) if amount is not None else None,
            "denomination": str(denomination.denomination) if denomination and denomination.denomination is not None else None,
            "denomination_id": str(denomination.id) if denomination else None,
            "denomination_version": denomination.version if denomination else None,
            "unit_of_measure": denomination.unit_of_measure if denomination else CANONICAL_UOM,
            "is_required": required, "box_size": selected_box,
            "error": " ".join(errors) or None, "errors": errors,
            "status": "Invalid" if errors else "Required" if required else "Not Required for this box"})
    return result


def _sent_request_validation(request_row, selected, actor_user, *, lock):
    """Validate sent request snapshots without applying later master edits.

    Sent requests retain their original required item population and applied
    denominations. Their immutable denomination identity proves the selected
    box/item, and snapshot × meals must still equal the saved requested quantity.
    Current PO eligibility remains authoritative for each revision.
    """
    from SIERRA_HEALTHCARE.app.modules.celiac_denominations.models import CeliacItemDenomination
    from .models import retained_offer_edit_id
    source_ids = {line.operations_entry_id for line in selected if line.operations_entry_id}
    entries = _source_lines(request_row, request_row.operations_order_id, actor_user,
                            lock=lock, entry_ids=source_ids)
    by_entry = {entry.id: entry for entry in entries}
    quantities = tracking_quantity_snapshots_by_line_ids(source_ids, exclude_offer_id=retained_offer_edit_id(request_row)) if source_ids else {}
    denomination_ids = {line.celiac_denomination_id for line in selected if line.celiac_denomination_id}
    # Values and versions can change in Master Data; identity/box/item cannot.
    identities = {row.id: row for row in db.session.scalars(select(CeliacItemDenomination).where(
        CeliacItemDenomination.id.in_(denomination_ids)).execution_options(populate_existing=True))} if denomination_ids else {}
    global_errors = _header_errors(request_row)
    result = {}
    for line in selected:
        errors = list(global_errors)
        source = by_entry.get(line.operations_entry_id)
        if source is None:
            errors.append(SOURCE_CHANGED_ERROR)
        elif (source.item_id != line.item_id or source.item is None or not source.item.is_active):
            errors.append("The canonical requested Item no longer matches an active Item on its PO Line.")
        snapshot = line.celiac_denomination
        version = line.celiac_denomination_version
        identity = identities.get(line.celiac_denomination_id)
        if snapshot is None or version is None or version < 1 or identity is None:
            errors.append("The sent request is missing its applied denomination snapshot. Cancel and create a new request with the correct box choice.")
        else:
            if identity.box_type != request_row.box_size or identity.item_id != line.item_id:
                errors.append("The saved Box Size or requested Item does not match the sent denomination snapshot. Restore the sent request values or cancel and create a new request.")
            try:
                calculated = requested_quantity(snapshot, request_row.number_of_meals,
                                                unit_of_measure=line.celiac_uom)
                if calculated != line.requested_qty:
                    errors.append("The saved Number of Meals or Requested Quantity does not match the sent denomination snapshot. Restore the sent request values or cancel and create a new request.")
            except ValueError as exc:
                errors.append(f"The sent denomination snapshot is invalid: {exc}")
        remaining = max(0, quantities[line.operations_entry_id].bookable_qty) if line.operations_entry_id in quantities else 0
        if line.requested_qty > remaining:
            errors.append(f"Requested Quantity {line.requested_qty:,} exceeds Remaining Eligible Quantity {remaining:,} by {line.requested_qty-remaining:,}.")
        errors = list(dict.fromkeys(errors))
        result[str(line.id)] = {"request_line_id": str(line.id), "requested_qty": str(line.requested_qty),
            "remaining_eligible_qty": str(remaining), "denomination": str(snapshot) if snapshot is not None else None,
            "denomination_version": version, "unit_of_measure": line.celiac_uom,
            "box_size": getattr(request_row, "box_size", None), "error": " ".join(errors) or None, "errors": errors}
    return result


def celiac_request_validation(request_row, actor_user=None, *, lock=False, lines=None):
    """Non-throwing per-request-line errors for rendering all current lines.

    Canonical identity/permissions are enforced by the caller. This helper never
    writes revised values into the request or silently substitutes a newer box.
    """
    if not request_row.is_celiac:
        return {}
    require_healthcare()
    selected = list(lines if lines is not None else request_row.lines)
    from .models import DeliveryRequestOffer
    sent = getattr(request_row, "id", None) is not None and db.session.scalar(select(DeliveryRequestOffer.id).where(
        DeliveryRequestOffer.delivery_request_id == request_row.id, DeliveryRequestOffer.workflow_cycle == request_row.workflow_cycle)) is not None
    if sent:
        return _sent_request_validation(request_row, selected, actor_user, lock=lock)
    plan = celiac_po_plan(request_row, request_row.operations_order_id, actor_user,
                         lock=lock, include_stock=False) if request_row.operations_order_id else []
    by_entry = {int(row["id"]): row for row in plan}
    required_ids = {int(row["id"]) for row in plan if row["is_required"]}
    selected_ids = {int(line.operations_entry_id) for line in selected if line.operations_entry_id}
    missing = required_ids - selected_ids
    result = {}
    for line in selected:
        source = by_entry.get(int(line.operations_entry_id or 0))
        if source is None:
            errors = [*_header_errors(request_row), SOURCE_CHANGED_ERROR]
            data = {"requested_qty": str(line.requested_qty), "remaining_eligible_qty": "0", "denomination": None,
                    "denomination_version": None, "unit_of_measure": CANONICAL_UOM, "box_size": getattr(request_row, "box_size", None)}
        else:
            data = {key: source[key] for key in ("requested_qty", "remaining_eligible_qty", "denomination", "denomination_version", "unit_of_measure", "box_size")}
            errors = list(source["errors"])
            if str(source["item_id"]) != str(line.item_id):
                errors.append("The canonical requested Item no longer matches its PO Line.")
            if not source["is_required"]:
                errors.append("This item is now explicitly Not Required. Review the PO selection before sending.")
            if source["requested_qty"] is not None and source["requested_qty"] != str(line.requested_qty):
                errors.append("The calculated Requested Quantity changed. Review the PO selection; the saved requested quantity has not been overwritten.")
            snapshot = getattr(line, "celiac_denomination", None)
            snapshot_version = getattr(line, "celiac_denomination_version", None)
            snapshot_id = getattr(line, "celiac_denomination_id", None)
            if (source["denomination_id"] != str(snapshot_id) or snapshot is None
                    or source["denomination_version"] != snapshot_version
                    or source["unit_of_measure"] != getattr(line, "celiac_uom", None)):
                errors.append("The applied denomination is missing or changed since PO selection. Refresh and review the PO selection before sending.")
            if snapshot is not None and source["denomination"] is not None:
                from decimal import Decimal
                if snapshot != Decimal(source["denomination"]):
                    errors.append("The saved denomination does not match the selected box master.")
        if missing:
            errors.append(f"{len(missing)} required PO item line(s) are missing from this request. Review the complete PO selection.")
        data.update(error=" ".join(dict.fromkeys(errors)) or None, errors=list(dict.fromkeys(errors)), request_line_id=str(line.id))
        result[str(line.id)] = data
    return result


celiac_response_validation = celiac_request_validation
