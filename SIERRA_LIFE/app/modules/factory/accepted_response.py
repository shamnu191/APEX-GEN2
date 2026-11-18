"""The existing canonical supplier ledger write, shared by equal responses and approvals.

Callers authorize and lock the PO before entering here. This module never commits;
the Factory submission or requester decision owns the whole transaction.
"""
from __future__ import annotations

from sqlalchemy import select

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.references import next_serial_reference
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.procurement.confirmation_models import SupplierConfirmationEvent, SupplierConfirmationEventLine
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import ConfirmationConflictError, ConfirmationValidationError, confirmation_summary
from SIERRA_LIFE.app.modules.procurement.models import (PurchaseOrderLine, PurchaseOrderShortfall,
    SHORTFALL_CLOSED, SHORTFALL_OPEN, SupplierResponse, SupplierResponseLine)
from SIERRA_LIFE.app.modules.procurement.supplier_order import current_po_line_quantities


def locked_response_state(po):
    lines = list(db.session.scalars(select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po.id)
        .order_by(PurchaseOrderLine.id).with_for_update().execution_options(populate_existing=True)))
    response = db.session.scalar(select(SupplierResponse).where(SupplierResponse.purchase_order_id == po.id)
        .with_for_update().execution_options(populate_existing=True))
    rows = list(db.session.scalars(select(SupplierResponseLine).where(SupplierResponseLine.supplier_response_id == response.id)
        .order_by(SupplierResponseLine.purchase_order_line_id).with_for_update()
        .execution_options(populate_existing=True))) if response else []
    quantities = {int(row.purchase_order_line_id): int(row.remaining_qty)
        for row in current_po_line_quantities(po.id, purchase_order_lines=lines)}
    shortfalls = list(db.session.scalars(select(PurchaseOrderShortfall).where(PurchaseOrderShortfall.purchase_order_id == po.id)
        .order_by(PurchaseOrderShortfall.id).with_for_update().execution_options(populate_existing=True)))
    return {"lines": lines, "by_id": {int(line.id): line for line in lines}, "response": response,
        "by_line": {int(row.purchase_order_line_id): row for row in rows}, "quantities": quantities,
        "shortfalls": {int(row.purchase_order_line_id): row for row in shortfalls}}


def validate_factory_candidates(po, state, proposed):
    """Validate every selected line before either staging or applying any answer."""
    from .services import validate_expected_response
    from SIERRA_LIFE.app.modules.procurement.services import po_line_progress
    if set(proposed) - set(state["by_id"]):
        raise ConfirmationValidationError("A selected line does not belong to this Purchase Order.")
    progress = {int(row["line_id"]): row for row in po_line_progress(po.id)}
    for line_id, value in proposed.items():
        old = state["by_line"].get(line_id)
        validate_expected_response(value, ordered=state["quantities"][line_id], response=old)
        current_progress = progress[line_id]
        minimum = int(current_progress.get("committed", max(int(current_progress["dispatched"]), int(current_progress.get("physical_received", 0)))))
        if value["quantity"] < minimum:
            raise ConfirmationConflictError("Confirmed Quantity cannot be reduced below already dispatched or physically received quantity.")
        sf = state["shortfalls"].get(line_id)
        if sf and sf.status == "REORDERED" and (not old or value["quantity"] != int(old.approved_qty)):
            raise ConfirmationConflictError("This Shortfall was already reordered. Use the reviewed Procurement correction process.")
    # Guard the eventual accepted total, including proposals that have not yet
    # changed any accepted balance. PostgreSQL BIGINT overflow must not be late.
    total = sum(proposed[int(line.id)]["quantity"] if int(line.id) in proposed else
                int(state["by_line"][int(line.id)].approved_qty) if int(line.id) in state["by_line"] else 0
                for line in state["lines"])
    if max(total, sum(state["quantities"].values())) > 9223372036854775807:
        raise ConfirmationValidationError("PO aggregate quantity exceeds the supported BIGINT range.")


def persist_accepted_factory_response(*, po, actor_id, proposed, request_key, payload_sha256,
                                     remarks, state, proposal_id=None):
    """Write accepted quantities only; no PO Quantity, Inventory or Shipment mutation."""
    from SIERRA_LIFE.app.modules.procurement.services import refresh_po_status
    lines = state["lines"]; by_id = state["by_id"]; by_line = state["by_line"]
    quantities = state["quantities"]; sf_map = state["shortfalls"]; response = state["response"]
    revision = any(by_line.get(line_id) and by_line[line_id].response_recorded for line_id in proposed)
    final = []
    for line in lines:
        old = by_line.get(int(line.id)); value = proposed.get(int(line.id))
        final.append({"ordered": quantities[int(line.id)],
            "confirmed": value["quantity"] if value else int(old.approved_qty) if old else 0,
            "responded": True if value else bool(old.response_recorded) if old else False})
    summary = confirmation_summary(final)
    ordered_total = sum(row["ordered"] for row in final); approved_total = sum(row["confirmed"] for row in final)
    if max(ordered_total, approved_total) > 9223372036854775807:
        raise ConfirmationValidationError("PO aggregate quantity exceeds the supported BIGINT range.")
    now = utcnow()
    if response is None:
        response = SupplierResponse(response_ref=next_serial_reference("SPR", pad=6), purchase_order_id=po.id,
            ordered_qty=ordered_total, approved_qty=approved_total, supplier_reference=f"Factory {po.po_ref}",
            etd=None, remarks=remarks or None, status=summary["status"], recorded_by=actor_id,
            recorded_at=now, updated_by=actor_id, updated_at=now)
        db.session.add(response); db.session.flush(); state["response"] = response
    else:
        response.ordered_qty = ordered_total; response.approved_qty = approved_total; response.status = summary["status"]
        response.updated_by = actor_id; response.updated_at = now
    event = SupplierConfirmationEvent(purchase_order_id=po.id, supplier_response_id=response.id, actor_id=actor_id,
        request_key=request_key, payload_sha256=payload_sha256, supplier_reference=response.supplier_reference,
        etd=None, remarks=remarks or None, status=summary["status"],
        response_mode="FACTORY_REVISION" if revision else "FACTORY_RESPONSE", created_at=now)
    from .department_models import FactoryLineDepartment
    assignments = {row.purchase_order_line_id: row.department_code for row in db.session.scalars(
        select(FactoryLineDepartment).where(FactoryLineDepartment.purchase_order_line_id.in_(tuple(proposed))))}
    changes = []
    for line_id, value in proposed.items():
        old = by_line.get(line_id); before = int(old.approved_qty) if old else 0
        old_eta = old.eta if old else None; old_remarks = old.remarks if old else None
        current = value["quantity"]; ordered = quantities[line_id]; shortfall = max(ordered - current, 0)
        event.lines.append(SupplierConfirmationEventLine(purchase_order_line_id=line_id, ordered_qty=ordered,
            previous_qty=before, added_qty=current-before, current_qty=current, waiting_qty=0, shortfall_qty=shortfall,
            previous_eta=old_eta, current_eta=value["eta"], previous_remarks=old_remarks, current_remarks=value["remarks"]))
        if old is None:
            old = SupplierResponseLine(supplier_response_id=response.id, purchase_order_line_id=line_id,
                ordered_qty=ordered, approved_qty=current, response_recorded=True, created_at=now, updated_at=now)
            db.session.add(old); by_line[line_id] = old
        else:
            # A normal ETA/remarks-only change preserves the old authorization
            # basis. An explicit requester approval authorizes the displayed
            # proposal against today's active order, including its shown excess.
            if proposal_id is not None or int(old.approved_qty) != current:
                old.ordered_qty = ordered
            old.approved_qty = current; old.response_recorded = True; old.updated_at = now
        old.eta = value["eta"]; old.remarks = value["remarks"]
        changes.append({"purchase_order_line_id": line_id, "department_code": assignments.get(line_id),
            "old_confirmed_qty": before,
            "new_confirmed_qty": current, "old_eta": str(old_eta) if old_eta else None,
            "new_eta": str(value["eta"]) if value["eta"] else None, "old_remarks": old_remarks,
            "new_remarks": value["remarks"], "shortfall_qty": shortfall, "waiting_qty": 0,
            "additional_confirmed_qty": max(current-ordered, 0)})
    db.session.flush()
    sync_factory_shortfalls(po=po, state=state, proposed=proposed, now=now)
    db.session.add(event); db.session.flush()
    po.updated_by = actor_id
    refresh_po_status(po)
    from .references import factory_order_references
    add_audit_event(module="procurement", action="factory_quantity_proposal_accepted" if proposal_id else
        "factory_response_revised" if revision else "factory_response_submitted",
        summary=f"{po.po_ref}: accepted Factory response recorded for {len(proposed)} line(s).",
        entity_type="supplier_confirmation_event", entity_id=event.id, reference=po.po_ref, actor_id=actor_id,
        metadata={**factory_order_references(po), "purchase_order_id": po.id, "supplier_response_id": response.id, "event_id": event.id,
            "proposal_id": proposal_id, "status": summary["status"], "reason": remarks or None, "lines": changes})
    return event


def sync_factory_shortfalls(*, po, state, proposed, now):
    """Shared canonical shortfall projection, including intercompany confirmations."""
    by_line = state['by_line']; sf_map = state['shortfalls']
    quantities = state['quantities']; by_id = state['by_id']
    for line_id, value in proposed.items():
        row = by_line[line_id]; sf = sf_map.get(line_id); shortfall = max(quantities[line_id]-value["quantity"], 0)
        if sf and sf.status == "REORDERED": continue
        if shortfall and sf is None:
            sf = PurchaseOrderShortfall(shortfall_ref=next_serial_reference("SFL", pad=6), purchase_order_id=po.id,
                purchase_order_line_id=line_id, supplier_response_line_id=row.id,
                supplier_name_snapshot=po.supplier_name_snapshot, supplier_email_snapshot=po.supplier_email_snapshot,
                item_id=by_id[line_id].item_id, ordered_qty=quantities[line_id], confirmed_qty=value["quantity"],
                shortfall_qty=shortfall, status=SHORTFALL_OPEN, created_at=now, updated_at=now)
            db.session.add(sf)
        elif sf is not None:
            sf.ordered_qty = quantities[line_id]; sf.confirmed_qty = value["quantity"]; sf.shortfall_qty = shortfall
            sf.supplier_response_line_id = row.id; sf.status = SHORTFALL_OPEN if shortfall else SHORTFALL_CLOSED; sf.updated_at = now
