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
from app.extensions import db
from app.core.audit import add_audit_event
from app.core.models import User
from app.core.security import module_permissions
from app.core.references import next_serial_reference
from app.core.timezone import utcnow
from app.modules.procurement.models import (PurchaseOrder, PurchaseOrderLine, SupplierResponse, SupplierResponseLine,
    PurchaseOrderShortfall, SHORTFALL_OPEN, SHORTFALL_CLOSED, PO_EMAIL_SENT, PO_STATUS_CANCELLED)
from app.modules.procurement.supplier_order import current_po_line_quantities
from app.modules.procurement.confirmation_models import SupplierConfirmationEvent, SupplierConfirmationEventLine
from app.modules.procurement.confirmation_rules import (ConfirmationValidationError, ConfirmationConflictError,
    normalize_responses, plan_responses, confirmation_summary, response_fingerprint, idempotency_key)

@dataclass(frozen=True)
class ConfirmationResult:
    event: SupplierConfirmationEvent
    replayed: bool = False
    warnings: tuple[str, ...] = ()

def _authorize(actor, *, already_confirmed=False):
    key = "procurement_open_orders" if already_confirmed else "procurement_pending_orders"
    if not actor or not getattr(actor,"is_active",False) or getattr(actor,"access_status","ACTIVE") != "ACTIVE" or not any(module_permissions(actor,k).edit for k in (key,"procurement_purchase_orders")):
        raise PermissionError("You do not have permission to confirm this Purchase Order in its current queue.")

def _queue_notifications(po, event, actor_id):
    """Business flush is outside the optional-communication savepoint."""
    from app.modules.notifications import services as central
    db.session.flush()
    message = f"{po.po_ref}: {event.status.replace('_',' ').title()}. Supplier responses were recorded; review Shortfall and unanswered lines."
    values=dict(event_code="SUPPLIER_CONFIRMED", message=message, source_type="PURCHASE_ORDER",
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
        from app.modules.notifications.events import event_definition
        definition=event_definition("SUPPLIER_CONFIRMED")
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
                                supplier_reference, etd, remarks=None):
    from app.modules.procurement.services import _parse_date, refresh_po_status, ProcurementValidationError
    proposed=normalize_responses(confirmations)
    token=idempotency_key(request_key)
    reference=str(supplier_reference or "").strip()
    if not reference or len(reference)>255:
        raise ConfirmationValidationError("Supplier Reference is required and must be at most 255 characters.")
    comment=str(remarks or "").strip()
    if len(comment)>2000:
        raise ConfirmationValidationError("Remarks must be at most 2,000 characters.")
    try:
        etd_date=_parse_date(etd,"ETD")
    except ProcurementValidationError as exc:
        raise ConfirmationValidationError(str(exc)) from exc
    digest=response_fingerprint(po_id,actor_id,proposed,reference,etd_date,comment)
    try:
        actor=db.session.get(User,int(actor_id))
        # Lock parent before resolving quantities. populate_existing prevents a
        # previously loaded stale identity-map value from overriding a new lock.
        po=db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id==int(po_id))
            .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if po is None:
            raise ConfirmationValidationError("Purchase Order was not found.")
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
        if po.email_status!=PO_EMAIL_SENT:
            raise ConfirmationValidationError("Send the Purchase Order before recording supplier confirmation.")
        lines=list(db.session.execute(select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id==po.id)
            .order_by(PurchaseOrderLine.id).with_for_update().execution_options(populate_existing=True)).scalars())
        if not lines:
            raise ConfirmationValidationError("Purchase Order has no item lines.")
        response_rows=list(db.session.execute(select(SupplierResponseLine).where(
            SupplierResponseLine.supplier_response_id==response.id).order_by(SupplierResponseLine.purchase_order_line_id)
            .with_for_update().execution_options(populate_existing=True)).scalars()) if response else []
        by_line={row.purchase_order_line_id:row for row in response_rows}
        _authorize(actor,already_confirmed=any(row.response_recorded for row in response_rows))
        # No synthetic confirmation for historical legacy dispatch data.
        if response is None:
            from app.modules.procurement.services import _legacy_downstream_exists
            if _legacy_downstream_exists(po.id):
                raise ConfirmationValidationError("This legacy PO has downstream history without supplier-response lines. Use the existing reviewed correction process first.")
        quantities=current_po_line_quantities(po.id,purchase_order_lines=lines)
        current={q.purchase_order_line_id:(int(q.remaining_qty),int(by_line[q.purchase_order_line_id].approved_qty) if q.purchase_order_line_id in by_line else 0,
                    bool(by_line[q.purchase_order_line_id].response_recorded) if q.purchase_order_line_id in by_line else False) for q in quantities}
        increments=plan_responses(current,proposed)
        added={row.line_id:row for row in increments}
        final={line_id:(ordered,added[line_id].after if line_id in added else before,
                      True if line_id in added else answered) for line_id,(ordered,before,answered) in current.items()}
        summary=confirmation_summary([{"ordered":ordered,"confirmed":confirmed,"responded":answered} for ordered,confirmed,answered in final.values()])
        now=utcnow()
        ordered_total=sum(q[0] for q in final.values());confirmed_total=sum(q[1] for q in final.values())
        if ordered_total>9223372036854775807 or confirmed_total>9223372036854775807:
            raise ConfirmationValidationError("PO aggregate quantity exceeds the supported BIGINT range.")
        if response is None:
            response=SupplierResponse(response_ref=next_serial_reference("SPR",pad=6),purchase_order_id=po.id,
                ordered_qty=ordered_total,approved_qty=confirmed_total,supplier_reference=reference,etd=etd_date,
                status=summary["status"],remarks=comment or None,recorded_by=actor_id,recorded_at=now,updated_by=actor_id,updated_at=now)
            db.session.add(response);db.session.flush()
        else:
            response.ordered_qty=ordered_total;response.approved_qty=confirmed_total;response.supplier_reference=reference
            response.etd=etd_date;response.remarks=comment or None;response.status=summary["status"]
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
            previous_qty=row.before,added_qty=row.added,current_qty=row.after,waiting_qty=0,shortfall_qty=row.shortfall) for row in increments]
        db.session.add(event);db.session.flush()
        po.updated_by=actor_id
        # This existing service keeps cancellation and shipment status precedence.
        refresh_po_status(po)
        add_audit_event(module="procurement",action="supplier_quantities_confirmed",
            summary=f"{po.po_ref}: supplier responses recorded for {len(increments)} line(s).",
            entity_type="supplier_confirmation_event",entity_id=event.id,reference=po.po_ref,actor_id=actor_id,
            metadata={"purchase_order_id":po.id,"supplier_response_id":response.id,"confirmation_event_id":event.id,
                "status":summary["status"],"lines":[{"purchase_order_line_id":row.line_id,"previous_confirmed_qty":row.before,
                "supplier_responded_qty":row.after,"shortfall_qty":row.shortfall,"waiting_qty":0} for row in increments]})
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
