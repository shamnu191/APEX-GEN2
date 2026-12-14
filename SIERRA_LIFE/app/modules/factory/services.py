"""Factory draft persistence and scoped centralized notifications."""
from __future__ import annotations
from datetime import date, datetime
from sqlalchemy import select
from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.models import User
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import ConfirmationConflictError, ConfirmationValidationError, exact_qty
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrderLine, SupplierResponse, SupplierResponseLine
from SIERRA_LIFE.app.modules.procurement.supplier_order import current_po_line_quantities
from .models import FactoryResponseDraftLine
from .routing import FACTORY_PERMISSION, authorized_factory_po, factory_lines_statement, factory_recipient_ids


def parse_eta(value, *, required=False):
    if value is None or str(value).strip() == "":
        if required:
            raise ConfirmationValidationError("Enter an ETA for each positive Factory confirmation.")
        return None
    if isinstance(value, datetime): value = value.date()
    if isinstance(value, date): return value
    try: return date.fromisoformat(str(value).strip())
    except ValueError:
        raise ConfirmationValidationError("ETA must be a valid date.") from None


def parse_response_stamp(value):
    if value in (None, ""): return None
    try: stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ConfirmationValidationError("Reload the order to obtain its current response version.") from None
    if stamp.tzinfo is None:
        raise ConfirmationValidationError("Reload the order to obtain its current response version.")
    return stamp


def normalize_factory_rows(rows, *, draft=False):
    if not isinstance(rows, list) or not rows or len(rows) > 200:
        raise ConfirmationValidationError("Select between 1 and 200 PO lines.")
    result = {}; seen = set()
    for row in rows:
        if not isinstance(row, dict): raise ConfirmationValidationError("Invalid Factory response line.")
        line_id = exact_qty(row.get("purchase_order_line_id"), "PO Line ID", positive=True)
        if line_id in seen: raise ConfirmationValidationError("A PO line may be submitted only once.")
        seen.add(line_id)
        raw = row.get("responded_qty")
        blank = raw is None or isinstance(raw, str) and not raw.strip()
        if blank and not draft: continue
        qty = None if blank else exact_qty(raw, "Confirmed Quantity")
        responded = row.get("expected_response_recorded")
        if not isinstance(responded, bool):
            raise ConfirmationValidationError("Reload the order to obtain its current response state.")
        remarks = str(row.get("remarks") or "")
        if len(remarks) > 2000: raise ConfirmationValidationError("Line Remarks must be at most 2,000 characters.")
        result[line_id] = {"quantity": qty,
            "eta": parse_eta(row.get("eta"), required=not draft and qty is not None and qty > 0),
            "remarks": remarks or None,
            "expected_ordered": exact_qty(row.get("expected_ordered_qty"), "Previously Ordered Quantity"),
            "expected_confirmed": exact_qty(row.get("expected_confirmed_qty"), "Previously Confirmed Quantity"),
            "expected_responded": responded,
            "expected_stamp": parse_response_stamp(row.get("expected_response_updated_at"))}
    if not result:
        raise ConfirmationValidationError("Enter at least one Confirmed Quantity. Blank leaves a line unanswered; zero records unable to supply.")
    return result


def validate_expected_response(proposed, *, ordered, response):
    confirmed = int(response.approved_qty) if response else 0
    responded = bool(response.response_recorded) if response else False
    stamp = response.updated_at if response else None
    if (int(proposed["expected_ordered"]) != int(ordered)
            or int(proposed["expected_confirmed"]) != confirmed
            or proposed["expected_responded"] != responded
            or proposed["expected_stamp"] != stamp):
        raise ConfirmationConflictError("This PO line changed after the form opened. Reload and review the current response; nothing was saved.")
    if ordered <= 0:
        raise ConfirmationValidationError("An inactive or cancelled PO line cannot receive a Factory response.")


def save_factory_draft(*, po_id, actor_id, lines, workflow_token=None, revision_mode=None, permission_key=FACTORY_PERMISSION):
    proposed = normalize_factory_rows(lines, draft=True)
    try:
        actor = db.session.get(User, int(actor_id))
        from .routing import CONFIRMED_PERMISSION
        from .lifecycle import require_current_factory_review, validate_workflow_token
        if permission_key not in {FACTORY_PERMISSION, CONFIRMED_PERMISSION}:
            raise PermissionError("Factory draft access is not authorized.")
        po = authorized_factory_po(actor, po_id, edit=True, lock=True, permission_key=permission_key)
        if workflow_token is not None:
            validate_workflow_token(po, actor_id, workflow_token)
        require_current_factory_review(po, actor, accepted=workflow_token is not None)
        if po.status == "CANCELLED": raise ConfirmationValidationError("A cancelled Purchase Order cannot receive a Factory draft.")
        eligible = list(db.session.execute(factory_lines_statement(actor, po_ids=(po.id,)).where(
            PurchaseOrderLine.id.in_(tuple(proposed))).order_by(PurchaseOrderLine.id)
            .with_for_update(of=PurchaseOrderLine).execution_options(populate_existing=True)).scalars())
        if {int(line.id) for line in eligible} != set(proposed):
            raise PermissionError("A selected line is outside your issued Factory order scope.")
        from .departments import require_department_lines
        from .synchronization import require_customer_identity
        require_department_lines(actor, po.id, proposed)
        require_customer_identity(po, proposed)
        quantities = {int(row.purchase_order_line_id): int(row.remaining_qty)
                      for row in current_po_line_quantities(po.id, purchase_order_lines=eligible)}
        responses = {int(row.purchase_order_line_id): row for row in db.session.execute(
            select(SupplierResponseLine).join(SupplierResponse).where(
                SupplierResponse.purchase_order_id == po.id, SupplierResponseLine.purchase_order_line_id.in_(tuple(proposed)))
            .with_for_update(of=SupplierResponseLine).execution_options(populate_existing=True)).scalars()}
        drafts = {int(row.purchase_order_line_id): row for row in db.session.execute(select(FactoryResponseDraftLine).where(
            FactoryResponseDraftLine.user_id == actor.id, FactoryResponseDraftLine.purchase_order_line_id.in_(tuple(proposed)))
            .with_for_update().execution_options(populate_existing=True)).scalars()}
        from .proposals import ensure_selected_proposals_resolved
        ensure_selected_proposals_resolved(proposed)
        for line_id, value in proposed.items():
            validate_expected_response(value, ordered=quantities[line_id], response=responses.get(line_id))
            responded = bool(responses.get(line_id) and responses[line_id].response_recorded)
            if revision_mode is False and responded:
                raise ConfirmationValidationError("An answered line is read-only. Use Edit Confirmation to revise it.")
            if revision_mode is True and not responded:
                raise ConfirmationValidationError("Use the initial response form for unanswered lines.")
        for line_id, value in proposed.items():
            draft = drafts.get(line_id)
            if value["quantity"] is None and value["eta"] is None and not value["remarks"]:
                if draft is not None: db.session.delete(draft)
                continue
            if draft is None:
                draft = FactoryResponseDraftLine(user_id=actor.id, purchase_order_line_id=line_id); db.session.add(draft)
            draft.draft_qty = value["quantity"]; draft.eta = value["eta"]; draft.remarks = value["remarks"]
            draft.expected_ordered_qty = value["expected_ordered"]; draft.expected_confirmed_qty = value["expected_confirmed"]
            draft.expected_response_recorded = value["expected_responded"]
            draft.expected_response_updated_at = value["expected_stamp"]; draft.updated_at = utcnow()
        add_audit_event(module="factory", action="factory_response_draft_saved",
            summary=f"Factory response draft saved for {po.po_ref}; no supplier confirmation was submitted.",
            entity_type="purchase_order", entity_id=po.id, reference=po.po_ref, actor_id=actor.id,
            metadata={"purchase_order_id": po.id, "purchase_order_line_ids": sorted(proposed), "submitted": False})
        db.session.commit(); return len(proposed)
    except Exception:
        db.session.rollback(); raise


def notify_factory_issue(po, actor_id, document_version, added_line_ids):
    from SIERRA_LIFE.app.independent.database import target
    if target() == 'healthcare':
        # The transactional outbox delivers the request. Life owns Factory alerts.
        return

    """Called inside authorized PO placement; central event keys deduplicate retries."""
    from SIERRA_LIFE.app.modules.notifications.services import emit_event
    eligible = list(db.session.execute(factory_lines_statement(po_ids=(po.id,)).where(
        PurchaseOrderLine.id.in_(tuple(added_line_ids or ())))).scalars())
    if not eligible: return 0
    recipients = factory_recipient_ids(po.supplier_id, po_id=po.id)
    amended = int(document_version) > 1
    message = (f"{po.po_ref} Amended — {len(eligible)} New Item{'s' if len(eligible) != 1 else ''} Added"
               if amended else f"{po.po_ref}: {len(eligible)} Factory order item{'s' if len(eligible) != 1 else ''} awaiting response.")
    emit_event(event_code="FACTORY_ORDER_AMENDED" if amended else "FACTORY_ORDER_PLACED",
        user_ids=recipients, permission_key=FACTORY_PERMISSION, message=message,
        source_type="PURCHASE_ORDER", source_id=po.id, target_action="FACTORY_ORDER",
        event_key=f"factory-order-issued:{po.id}:{int(document_version)}", reference=po.po_ref, actor_user_id=actor_id)
    add_audit_event(module="factory", action="factory_order_amended" if amended else "factory_order_placed",
        summary=message, entity_type="purchase_order", entity_id=po.id, reference=po.po_ref, actor_id=actor_id,
        metadata={"purchase_order_id": po.id, "document_version": int(document_version),
                  "purchase_order_line_ids": [int(line.id) for line in eligible]})
    return len(eligible)
