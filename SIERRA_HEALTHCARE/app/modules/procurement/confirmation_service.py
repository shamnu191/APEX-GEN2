"""Explicit responses for previously unanswered supplier lines, using the ONE shared application session.

PO first, then PO lines and response rows are locked in deterministic order.
The request key and snapshot checks make retries and stale forms safe. Existing
SupplierResponseLine balances are updated in place, never replaced with a delta.
No Inventory, Shipment, Invoice, Booking or Hold entity is written here.
"""
from __future__ import annotations
from dataclasses import dataclass
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from flask import current_app
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.procurement.models import (PurchaseOrder, PurchaseOrderLine, SupplierResponse, SupplierResponseLine,
    PurchaseOrderShortfall, SHORTFALL_OPEN, SHORTFALL_CLOSED, PO_EMAIL_SENT, PO_STATUS_CANCELLED)
from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_po_line_quantities
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_models import SupplierConfirmationEvent, SupplierConfirmationEventLine
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import (ConfirmationValidationError, ConfirmationConflictError,
    normalize_responses, plan_responses, plan_corrections, confirmation_summary, response_fingerprint, idempotency_key, response_eta, exact_qty)

@dataclass(frozen=True)
class ConfirmationResult:
    event: SupplierConfirmationEvent | None
    replayed: bool = False
    warnings: tuple[str, ...] = ()
    proposal: object | None = None

def _authorize(actor, *, already_confirmed=False):
    """Remaining unanswered lines belong to Pending even after another answer."""
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != "healthcare":
        raise PermissionError("Supplier confirmation is available only in the Sierra Healthcare workspace.")
    if (not actor or not getattr(actor, "is_active", False)
            or getattr(actor, "access_status", "ACTIVE") != "ACTIVE"
            or not any(module_permissions(actor, key).edit for key in
                       ("procurement_pending_orders", "procurement_purchase_orders"))):
        raise PermissionError("You do not have permission to record supplier confirmation for this Purchase Order.")


def _queue_notifications(po, event, actor_id):
    """Business flush is outside the optional-communication savepoint."""
    from SIERRA_HEALTHCARE.app.modules.notifications import services as central
    db.session.flush()
    message = f"{po.po_ref}: {event.status.replace('_',' ').title()}. Supplier responses were recorded; review Shortfall and unanswered lines."
    from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
    event_code = "FACTORY_RESPONSE_ACCEPTED" if is_sierra_supplier(po.supplier) else "SUPPLIER_CONFIRMED"
    values=dict(event_code=event_code, message=message, source_type="PURCHASE_ORDER",
                source_id=po.id, event_key=f"supplier-confirmation:{event.id}", reference=po.po_ref, actor_user_id=actor_id)
    try:
        with db.session.begin_nested():
            central.emit_event(**values, user_ids=(po.requester_id,), permission_key="procurement_my_orders", target_action="PROCUREMENT_MY_ORDER")
            central.emit_permission_event(**values, permission_key="procurement_open_orders", capability="view",
                exclude_user_ids=(po.requester_id,), target_action="PROCUREMENT_OPEN_ORDER")
        return ()
    except Exception:
        current_app.logger.exception("Supplier confirmation notification failed event_id=%s; preserving business transaction",event.id)
    try:
        from SIERRA_HEALTHCARE.app.modules.notifications.events import event_definition
        definition=event_definition(event_code)
        fallback={key:value for key,value in values.items() if key!="event_code"}
        fallback.update(notification_type=definition.notification_type,category=definition.category,
                        presentation_type=definition.presentation_type,title=definition.title,event_code=None)
        with db.session.begin_nested():
            central.notify_user_ids(**fallback,user_ids=(po.requester_id,),permission_key="procurement_my_orders",target_action="PROCUREMENT_MY_ORDER")
            central.notify_permission_users(**fallback,permission_key="procurement_open_orders",capability="view",
                exclude_user_ids=(po.requester_id,),target_action="PROCUREMENT_OPEN_ORDER")
    except Exception:
        current_app.logger.exception("Supplier confirmation in-app retry failed event_id=%s",event.id)
    try:
        with db.session.begin_nested():
            add_audit_event(module="procurement",action="supplier_confirmation_communication_failed",
                summary="Supplier confirmation saved; communication requires follow-up.",entity_type="supplier_confirmation_event",
                entity_id=event.id,reference=po.po_ref,actor_id=actor_id,metadata={"retry_required":True})
    except Exception:
        current_app.logger.exception("Supplier confirmation communication audit failed event_id=%s",event.id)
    return ("Supplier confirmation saved. A communication could not be queued; see the application/audit logs.",)

def confirm_supplier_quantities(*, po_id:int, actor_id:int, confirmations, request_key,
                                supplier_reference, etd, remarks=None, correction=False, edit_reason=None):
    from SIERRA_HEALTHCARE.app.modules.procurement.services import _parse_date, refresh_po_status, po_line_progress, ProcurementValidationError
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != "healthcare":
        raise PermissionError("Supplier confirmation is available only in the Sierra Healthcare workspace.")
    po_id = exact_qty(po_id, "Purchase Order ID", positive=True)
    proposed=normalize_responses(confirmations)
    token=idempotency_key(request_key)
    reason = None
    if correction:
        from SIERRA_HEALTHCARE.app.modules.procurement.services import _reason
        reason = _reason(edit_reason)
    reference=str(supplier_reference or "").strip()
    if not reference or len(reference)>255:
        raise ConfirmationValidationError("Supplier Reference is required and must be at most 255 characters.")
    comment=str(remarks or "").strip()
    if len(comment)>2000:
        raise ConfirmationValidationError("Remarks must be at most 2,000 characters.")
    try:
        etd_date=_parse_date(etd,"ETD") if etd not in (None, "") else None
    except ProcurementValidationError as exc:
        raise ConfirmationValidationError(str(exc)) from exc
    digest=response_fingerprint(po_id,actor_id,proposed,reference,etd_date,comment,correction=correction,edit_reason=reason)
    try:
        actor=db.session.get(User,int(actor_id))
        _authorize(actor)
        # Lock parent before resolving quantities. populate_existing prevents a
        # previously loaded stale identity-map value from overriding a new lock.
        po=db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id==int(po_id))
            .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if po is None:
            raise ConfirmationValidationError("Purchase Order was not found.")
        from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
        if is_sierra_supplier(po.supplier):
            raise PermissionError("Sierra Supplier Response is Factory-owned. Use the authorized Factory response and requester approval actions.")
        response=db.session.execute(select(SupplierResponse).where(SupplierResponse.purchase_order_id==po.id)
            .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        # Check identity/permissions before returning any replayed record.
        previous_event=db.session.execute(select(SupplierConfirmationEvent).where(
            SupplierConfirmationEvent.purchase_order_id==po.id,SupplierConfirmationEvent.request_key==token)).scalar_one_or_none()
        if previous_event is not None:
            if not actor or not getattr(actor,"is_active",False) or getattr(actor,"access_status","ACTIVE") != "ACTIVE" or not any(module_permissions(actor,k).edit for k in
                ("procurement_pending_orders","procurement_open_orders","procurement_purchase_orders")):
                raise PermissionError("Supplier confirmation access denied.")
            if previous_event.actor_id!=int(actor_id) or previous_event.payload_sha256!=digest:
                raise ConfirmationConflictError("This confirmation token was already used for a different submission. Reopen the PO.")
            db.session.commit()
            return ConfirmationResult(previous_event,True)
        if po.status==PO_STATUS_CANCELLED:
            raise ConfirmationValidationError("A cancelled Purchase Order cannot receive supplier confirmation.")
        if not int(po.issued_version or 0) and po.email_status!=PO_EMAIL_SENT:
            raise ConfirmationValidationError("Place the Purchase Order before recording supplier confirmation.")
        lines=list(db.session.execute(select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id==po.id)
            .order_by(PurchaseOrderLine.id).with_for_update().execution_options(populate_existing=True)).scalars())
        if not lines:
            raise ConfirmationValidationError("Purchase Order has no item lines.")
        selected_lines = [line for line in lines if line.id in proposed]
        from .confirmation_eligibility import ready_line_ids,record_internal_additions
        ready_ids=ready_line_ids(po)
        if any(line.id not in ready_ids for line in selected_lines):
            raise ConfirmationValidationError("Complete initial PO placement or reconcile this line's saved addition history before recording its response.")
        record_internal_additions(po,actor_id,[line.id for line in selected_lines],source='Supplier confirmation / existing addition recovery')
        if any(line.procurement_route != "LOCAL_FACTORY" for line in selected_lines) and etd_date is None:
            raise ConfirmationValidationError("ETD is required for international supplier responses.")
        response_rows=list(db.session.execute(select(SupplierResponseLine).where(
            SupplierResponseLine.supplier_response_id==response.id).order_by(SupplierResponseLine.purchase_order_line_id)
            .with_for_update().execution_options(populate_existing=True)).scalars()) if response else []
        by_line={row.purchase_order_line_id:row for row in response_rows}
        quantities=current_po_line_quantities(po.id,purchase_order_lines=lines)
        current={q.purchase_order_line_id:(int(q.remaining_qty),int(by_line[q.purchase_order_line_id].approved_qty) if q.purchase_order_line_id in by_line else 0,
                    bool(by_line[q.purchase_order_line_id].response_recorded) if q.purchase_order_line_id in by_line else False) for q in quantities}
        increments=(plan_corrections if correction else plan_responses)(current,proposed)
        commitment_rows = {row["line_id"]:row for row in po_line_progress(po.id)}
        for answer in increments:
            progress = commitment_rows[answer.line_id]
            minimum = int(progress.get("committed", max(int(progress["dispatched"]), int(progress.get("physical_received",0)))))
            if progress.get("confirmation_ambiguous") and not correction:
                raise ConfirmationConflictError("This PO line has historical stock commitments without an explicit supplier confirmation. Record a reviewed correction for this line first.")
            if answer.after < minimum:
                raise ConfirmationConflictError("Supplier Responded Quantity cannot be below already dispatched or physically received quantity.")
        line_eta = {}
        selected_by_id = {int(line.id): line for line in selected_lines}
        for answer in increments:
            previous_row = by_line.get(answer.line_id)
            eta_value = proposed[answer.line_id].get("eta", previous_row.eta if previous_row else None)
            line_eta[answer.line_id] = response_eta(eta_value,
                required=selected_by_id[answer.line_id].procurement_route == "LOCAL_FACTORY" and answer.after > 0)
        line_remarks = {answer.line_id: proposed[answer.line_id].get("remarks",
            comment or (by_line[answer.line_id].remarks if answer.line_id in by_line else None))
            for answer in increments}
        previous_details = {answer.line_id: {
            "eta": by_line[answer.line_id].eta if answer.line_id in by_line else None,
            "remarks": by_line[answer.line_id].remarks if answer.line_id in by_line else None,
        } for answer in increments}
        if correction:
            changed = any(not current[answer.line_id][2]
                or answer.after != answer.before
                or line_eta[answer.line_id] != previous_details[answer.line_id]["eta"]
                or line_remarks[answer.line_id] != previous_details[answer.line_id]["remarks"]
                for answer in increments)
            if not changed and response is not None and response.supplier_reference == reference and response.etd == etd_date:
                # A new HTTP key for an identical correction is a no-op, never a
                # second audit entry. A stable key replays the original event above.
                db.session.commit()
                return ConfirmationResult(None, True)
        added={row.line_id:row for row in increments}
        final={line_id:(ordered,added[line_id].after if line_id in added else before,
                      True if line_id in added else answered) for line_id,(ordered,before,answered) in current.items()}
        summary=confirmation_summary([{"ordered":ordered,"confirmed":confirmed,"responded":answered} for ordered,confirmed,answered in final.values()])
        now=utcnow()
        ordered_total=sum(q[0] for q in final.values());confirmed_total=sum(q[1] for q in final.values() if q[2])
        if ordered_total>9223372036854775807 or confirmed_total>9223372036854775807:
            raise ConfirmationValidationError("PO aggregate quantity exceeds the supported BIGINT range.")
        if response is None:
            response=SupplierResponse(response_ref=next_serial_reference("SPR",pad=6),purchase_order_id=po.id,
                ordered_qty=ordered_total,approved_qty=confirmed_total,supplier_reference=reference,etd=etd_date,
                status=summary["status"],remarks=comment or None,recorded_by=actor_id,recorded_at=now,updated_by=actor_id,updated_at=now)
            db.session.add(response);db.session.flush()
        else:
            response.ordered_qty=ordered_total;response.approved_qty=confirmed_total;response.supplier_reference=reference
            if etd_date is not None: response.etd=etd_date
            response.remarks=comment or None;response.status=summary["status"]
            response.updated_by=actor_id;response.updated_at=now
        for answer in increments:
            row=by_line.get(answer.line_id)
            if row is not None:
                row.ordered_qty=answer.ordered;row.approved_qty=answer.after
                row.response_recorded=True;row.updated_at=now
            else:
                row=SupplierResponseLine(supplier_response_id=response.id,purchase_order_line_id=answer.line_id,
                    ordered_qty=answer.ordered,approved_qty=answer.after,response_recorded=True,created_at=now,updated_at=now)
                db.session.add(row);by_line[answer.line_id]=row
            row.eta = line_eta[answer.line_id]
            row.remarks = line_remarks[answer.line_id]
        db.session.flush()
        # Existing shortfalls for answered lines are preserved; only the submitted
        # unanswered lines enter/update the established canonical Shortfall flow.
        shortfalls=list(db.session.execute(select(PurchaseOrderShortfall).where(
            PurchaseOrderShortfall.purchase_order_id==po.id)
            .order_by(PurchaseOrderShortfall.id).with_for_update()).scalars())
        sf_by_line={row.purchase_order_line_id:row for row in shortfalls}
        line_by_id={line.id:line for line in lines}
        for answer in increments:
            line_id=answer.line_id;sf=sf_by_line.get(line_id)
            if sf is not None and sf.status=="REORDERED":
                raise ConfirmationConflictError("This line has an existing reordered Shortfall. Use the reviewed correction workflow; no response was saved.")
            if answer.shortfall and sf is None:
                sf=PurchaseOrderShortfall(shortfall_ref=next_serial_reference("SFL",pad=6),purchase_order_id=po.id,
                    purchase_order_line_id=line_id,supplier_response_line_id=by_line[line_id].id,
                    supplier_name_snapshot=po.supplier_name_snapshot,supplier_email_snapshot=po.supplier_email_snapshot,
                    item_id=line_by_id[line_id].item_id,ordered_qty=answer.ordered,confirmed_qty=answer.after,shortfall_qty=answer.shortfall,
                    status=SHORTFALL_OPEN,created_at=now,updated_at=now)
                db.session.add(sf)
            elif sf is not None:
                sf.ordered_qty=answer.ordered;sf.confirmed_qty=answer.after;sf.shortfall_qty=answer.shortfall
                sf.supplier_response_line_id=by_line[line_id].id;sf.updated_at=now
                sf.status=SHORTFALL_OPEN if answer.shortfall else SHORTFALL_CLOSED
        event=SupplierConfirmationEvent(purchase_order_id=po.id,supplier_response_id=response.id,actor_id=actor_id,
            request_key=token,payload_sha256=digest,supplier_reference=reference,etd=etd_date,remarks=comment or None,
            status=summary["status"],response_mode="LINE_RESPONSE",created_at=now)
        event.lines=[SupplierConfirmationEventLine(purchase_order_line_id=row.line_id,ordered_qty=row.ordered,
            previous_qty=row.before,added_qty=row.added,current_qty=row.after,waiting_qty=0,shortfall_qty=row.shortfall,
            previous_eta=previous_details[row.line_id]["eta"], current_eta=line_eta[row.line_id],
            previous_remarks=previous_details[row.line_id]["remarks"], current_remarks=line_remarks[row.line_id]) for row in increments]
        db.session.add(event);db.session.flush()
        po.updated_by=actor_id
        # This existing service keeps cancellation and shipment status precedence.
        refresh_po_status(po)
        add_audit_event(module="procurement",action="supplier_response_edited" if correction else "supplier_quantities_confirmed",
            summary=f"{po.po_ref}: supplier responses recorded for {len(increments)} line(s).",
            entity_type="supplier_confirmation_event",entity_id=event.id,reference=po.po_ref,actor_id=actor_id,
            metadata={"purchase_order_id":po.id,"supplier_response_id":response.id,"confirmation_event_id":event.id,
                "status":summary["status"],"correction":bool(correction),"edit_reason":reason,"lines":[{"purchase_order_line_id":row.line_id,"previous_confirmed_qty":row.before,
                "supplier_responded_qty":row.after,"shortfall_qty":row.shortfall,"waiting_qty":0,
                "additional_confirmed_qty":max(row.after-row.ordered,0),
                "eta":line_eta[row.line_id].isoformat() if line_eta[row.line_id] else None,"remarks":line_remarks[row.line_id]} for row in increments]})
        warnings=_queue_notifications(po,event,actor_id)
        db.session.commit()
        return ConfirmationResult(event,False,warnings)
    except IntegrityError as exc:
        db.session.rollback()
        raise ConfirmationConflictError("The confirmation was not applied. Another action or a data constraint prevented it; reopen this PO and review its history before retrying.") from exc
    except Exception:
        db.session.rollback()
        raise

def confirmation_history(po_id, *, page=1, per_page=10):
    """Bounded, canonical-ID history; authorization is enforced by its route."""
    page=max(1,int(page));per_page=min(25,max(1,int(per_page)))
    stmt=select(SupplierConfirmationEvent).where(SupplierConfirmationEvent.purchase_order_id==int(po_id)).options(
        selectinload(SupplierConfirmationEvent.actor),selectinload(SupplierConfirmationEvent.lines).selectinload(SupplierConfirmationEventLine.purchase_order_line))
    return list(db.session.execute(stmt.order_by(SupplierConfirmationEvent.id.desc()).offset((page-1)*per_page).limit(per_page+1)).scalars())


def submit_factory_response(*, po_id: int, actor_id: int, confirmations, request_key, remarks=None,
                            workflow_token=None, revision_mode=None, permission_key=None):
    """Equal answers enter the canonical ledger; differences await requester approval.

    Validate every selected line before any accepted or proposed write. PO locks,
    current proposal uniqueness and signed form state protect retries and races.
    """
    from hashlib import sha256
    import json
    from SIERRA_HEALTHCARE.app.modules.factory.models import FactoryResponseDraftLine
    from SIERRA_HEALTHCARE.app.modules.factory.routing import CONFIRMED_PERMISSION, FACTORY_PERMISSION, authorized_factory_po, factory_lines_statement
    from SIERRA_HEALTHCARE.app.modules.factory.lifecycle import require_current_factory_review, validate_workflow_token
    from SIERRA_HEALTHCARE.app.modules.factory.services import normalize_factory_rows
    from SIERRA_HEALTHCARE.app.modules.factory.accepted_response import locked_response_state, validate_factory_candidates, persist_accepted_factory_response
    from SIERRA_HEALTHCARE.app.modules.factory.proposal_models import FactoryQuantityProposal
    from SIERRA_HEALTHCARE.app.modules.factory.proposals import ensure_selected_proposals_resolved, retire_current_proposal_lines, stage_factory_proposal

    proposed = normalize_factory_rows(confirmations)
    token = idempotency_key(request_key)
    comment = str(remarks or "").strip()
    if len(comment) > 2000:
        raise ConfirmationValidationError("Response remarks/reason must be at most 2,000 characters.")
    digest_values = {"mode": "FACTORY_RESPONSE", "po_id": str(po_id), "actor_id": str(actor_id),
                    "lines": [[str(key), {k: str(v) if v is not None else None for k, v in sorted(row.items())}]
                              for key, row in sorted(proposed.items())], "remarks": comment}
    if workflow_token is not None:
        digest_values["workflow_token"] = workflow_token
        digest_values["revision_mode"] = bool(revision_mode)
    digest = sha256(json.dumps(digest_values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    try:
        actor = db.session.get(User, int(actor_id))
        selected_permission = permission_key or FACTORY_PERMISSION
        if selected_permission not in {FACTORY_PERMISSION, CONFIRMED_PERMISSION}:
            raise PermissionError("Factory response access is not authorized.")
        po = authorized_factory_po(actor, po_id, edit=True, lock=True, permission_key=selected_permission)
        eligible = set(db.session.scalars(factory_lines_statement(actor, po_ids=(po.id,)).where(
            PurchaseOrderLine.id.in_(tuple(proposed))).with_only_columns(PurchaseOrderLine.id)))
        if eligible != set(proposed):
            raise PermissionError("A selected PO line is outside your issued Factory scope.")
        previous = db.session.scalar(select(SupplierConfirmationEvent).where(
            SupplierConfirmationEvent.purchase_order_id == po.id, SupplierConfirmationEvent.request_key == token))
        previous_proposal = db.session.scalar(select(FactoryQuantityProposal).where(
            FactoryQuantityProposal.purchase_order_id == po.id, FactoryQuantityProposal.request_key == token))
        if previous is not None or previous_proposal is not None:
            for saved in (previous, previous_proposal):
                if saved is not None and (int(saved.actor_id if isinstance(saved, SupplierConfirmationEvent) else saved.submitted_by) != int(actor_id)
                        or saved.payload_sha256 != digest):
                    raise ConfirmationConflictError("This response token was already used for a different submission. Reload the order.")
            db.session.commit()
            return ConfirmationResult(previous, True, (), previous_proposal)
        if workflow_token is not None:
            validate_workflow_token(po, actor_id, workflow_token)
        require_current_factory_review(po, actor, accepted=workflow_token is not None)
        if po.status == PO_STATUS_CANCELLED:
            raise ConfirmationValidationError("A cancelled Purchase Order cannot receive a Factory response.")
        state = locked_response_state(po)
        validate_factory_candidates(po, state, proposed)
        ensure_selected_proposals_resolved(proposed)
        revision = False
        for line_id, value in proposed.items():
            old = state["by_line"].get(line_id)
            if old and old.response_recorded:
                revision = True
                if revision_mode is False:
                    raise ConfirmationValidationError("An answered line is read-only. Use Edit Confirmation to revise it.")
            elif revision_mode is True:
                raise ConfirmationValidationError("Use the initial response form to answer an unanswered line.")
        if revision and not comment:
            raise ConfirmationValidationError("Enter a reason when revising an existing Factory response or ETA.")
        differences = {line_id: value for line_id, value in proposed.items()
            if value["quantity"] != state["quantities"][line_id]}
        equal = {line_id: value for line_id, value in proposed.items() if line_id not in differences}
        proposal = stage_factory_proposal(po=po, actor_id=actor_id, proposed=differences, request_key=token,
            payload_sha256=digest, remarks=comment, state=state) if differences else None
        event = None
        warnings = ()
        if equal:
            retire_current_proposal_lines(equal)
            event = persist_accepted_factory_response(po=po, actor_id=actor_id, proposed=equal, request_key=token,
                payload_sha256=digest, remarks=comment, state=state)
            warnings = _queue_notifications(po, event, actor_id)
        for draft in db.session.scalars(select(FactoryResponseDraftLine).where(
            FactoryResponseDraftLine.user_id == actor_id, FactoryResponseDraftLine.purchase_order_line_id.in_(tuple(proposed)))
            .with_for_update()):
            db.session.delete(draft)
        db.session.commit()
        return ConfirmationResult(event, False, warnings, proposal)
    except IntegrityError:
        current_app.logger.exception("Factory response integrity failure for PO %s; rolling back", po_id)
        db.session.rollback()
        raise ConfirmationConflictError("Factory response failed a database integrity check. Reload and review the order; nothing was saved.") from None
    except Exception:
        db.session.rollback(); raise
