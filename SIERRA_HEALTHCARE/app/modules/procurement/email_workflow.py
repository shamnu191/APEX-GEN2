"""PO email preparation and explicit external sending in the central database.

An external draft is a historical communication snapshot on the existing PO
email attempt. It is not a second Purchase Order and is never proof of delivery.
All placement is delegated to the canonical placement service while the PO is
locked. No function in this module connects to an external mailbox.
"""
from __future__ import annotations

from email.message import EmailMessage
from email.policy import SMTP
from hashlib import sha256
import json
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User, AuditEvent
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.email_connections.erp_models import ERPEmailMessage
from SIERRA_HEALTHCARE.app.modules.email_connections.erp_transport import normalize_recipients, validate_content
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderEmailAttempt, PO_STATUS_CANCELLED
from SIERRA_HEALTHCARE.app.modules.procurement.pdf import generate_purchase_order_pdf, load_purchase_order_document
from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_supplier_order_snapshot

EMAIL_PERMISSION_KEYS = ("procurement_pending_orders", "procurement_purchase_orders")


def can_manage_po_email(actor, *, capability="edit") -> bool:
    return bool(actor and actor.is_active and actor.access_status == "ACTIVE" and
                any(getattr(module_permissions(actor, key), capability) for key in EMAIL_PERMISSION_KEYS))


def require_email_actor(actor_id: int, *, capability="edit"):
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    actor = db.session.get(User, int(actor_id))
    if not can_manage_po_email(actor, capability=capability):
        raise ProcurementValidationError("You are not authorized to manage this Purchase Order email.")
    return actor


def current_document_version(po) -> int:
    return int(getattr(po, "document_version", None) or 1)


def current_version_is_issued(po) -> bool:
    return int(getattr(po, "issued_version", None) or 0) >= current_document_version(po)


def current_version_has_sent_email(po) -> bool:
    """Placement and saving an amendment do not prove an email was sent."""
    version = current_document_version(po)
    sent = db.session.execute(select(PurchaseOrderEmailAttempt.id).where(
        PurchaseOrderEmailAttempt.purchase_order_id == int(po.id),
        PurchaseOrderEmailAttempt.status.in_(("SENT", "EXTERNAL_SENT")),
        or_(PurchaseOrderEmailAttempt.document_version == version,
            and_(PurchaseOrderEmailAttempt.document_version.is_(None), version == 1)),
    ).limit(1)).scalar_one_or_none()
    # Preserve pre-versioning sent history. New DIRECT placement never writes
    # SENT, and a later amendment must rely on its own versioned email attempt.
    return sent is not None or (version == 1 and po.email_status == "SENT")


def current_email_is_blocked(po_id: int, document_version: int, *, exclude_message_id=None):
    """A durable in-flight/uncertain message prevents any parallel send method."""
    stmt = select(ERPEmailMessage.id).outerjoin(
        PurchaseOrderEmailAttempt,
        PurchaseOrderEmailAttempt.erp_email_message_id == ERPEmailMessage.id,
    ).where(
        ERPEmailMessage.purchase_order_id == int(po_id),
        or_(ERPEmailMessage.status.in_(("PENDING", "SENDING", "UNKNOWN")),
            and_(PurchaseOrderEmailAttempt.document_version == int(document_version),
                 ERPEmailMessage.status == "SUBMITTED")),
    )
    if exclude_message_id is not None:
        stmt = stmt.where(ERPEmailMessage.id != int(exclude_message_id))
    return db.session.execute(stmt.limit(1)).scalar_one_or_none()


def _request_key(value, actor_id):
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    try:
        return f"external:{int(actor_id)}:{UUID(str(value)).hex}"
    except (TypeError, ValueError, AttributeError):
        raise ProcurementValidationError("Reload PO Email to obtain a valid request key.") from None


def _lock_po(po_id):
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == int(po_id))
                            .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if po is None:
        raise ProcurementValidationError("Purchase Order was not found.")
    return po


def _validated_copy(po, supplier_order, *, subject=None, body_text=None, cc=None,
                    loaded_state_token=None, loaded_recipient_email=None):
    from SIERRA_HEALTHCARE.app.modules.procurement.services import po_email_content, ProcurementValidationError
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_service import current_sender
    sender = current_sender()
    content = po_email_content(po, supplier_order=supplier_order,
        sender_name=sender.display_name if sender else "Procurement Department",
        sender_email=sender.sender_email if sender else None)
    if not loaded_state_token or str(loaded_state_token) != supplier_order.state_token:
        raise ProcurementValidationError("The Purchase Order changed or the preview is missing. Reopen PO Email and review the current document.")
    if loaded_recipient_email is not None and str(loaded_recipient_email).strip().lower() != str(content["to"]).strip().lower():
        raise ProcurementValidationError("Supplier email changed after the preview. Reopen PO Email to review the current recipient.")
    primary, copies = normalize_recipients(content["to"], cc)
    message_subject = str(subject if subject is not None else content["subject"]).strip()
    message_body = str(body_text if body_text is not None else content["text"]).replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(message_body) > 12000:
        raise ProcurementValidationError("Email Body must be at most 12,000 characters.")
    validate_content(message_subject, message_body, None, ())
    message_body += "\n\nItems in this Purchase Order:\n" + str(content["items_text"])
    return primary, copies, message_subject, message_body


def prepare_external_email(*, po_id: int, actor_id: int, request_key,
                           subject=None, body_text=None, cc=None,
                           loaded_state_token=None, loaded_recipient_email=None,
                           loaded_document_version=None):
    """Persist the reviewed external draft and exact PDF; leave PO state alone."""
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    try:
        require_email_actor(actor_id)
        key = _request_key(request_key, actor_id)
        po = _lock_po(po_id)
        po = load_purchase_order_document(po.id)
        version = current_document_version(po)
        if current_version_is_issued(po):
            raise ProcurementValidationError('This PO version is already placed. Create authorized amendments from Purchase Orders.')
        if loaded_document_version is not None and str(loaded_document_version) != str(version):
            raise ProcurementValidationError("The PO document version changed. Reopen PO Email before preparing this draft.")
        supplier_order = current_supplier_order_snapshot(po.id, purchase_order=po)
        if po.status == PO_STATUS_CANCELLED or not supplier_order.has_active_quantity:
            raise ProcurementValidationError("This Purchase Order has no active quantity to prepare.")
        primary, copies, subject, body = _validated_copy(po, supplier_order,
            subject=subject, body_text=body_text, cc=cc, loaded_state_token=loaded_state_token,
            loaded_recipient_email=loaded_recipient_email)
        fingerprint = sha256(json.dumps({"po": po.id, "version": version,
            "state": supplier_order.state_token, "to": primary, "cc": copies,
            "subject": subject, "body": body}, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
        previous = db.session.execute(select(PurchaseOrderEmailAttempt).where(
            PurchaseOrderEmailAttempt.purchase_order_id == po.id,
            PurchaseOrderEmailAttempt.request_key == key)).scalar_one_or_none()
        if previous is not None:
            if previous.payload_sha256 != fingerprint:
                raise ProcurementValidationError("This email draft request was already saved with different content. Reopen PO Email to prepare another draft.")
            db.session.commit()
            return po, previous
        pdf = generate_purchase_order_pdf(po.id, purchase_order=po, supplier_order=supplier_order)
        attempt = PurchaseOrderEmailAttempt(
            email_ref=next_serial_reference("EML", pad=6), purchase_order_id=po.id,
            recipient_email=primary[0], subject=subject, body_text=body,
            cc_text=", ".join(copies), status="PREPARED", delivery_mode="EXTERNAL",
            attempted_by=int(actor_id), request_key=key, source_state_token=supplier_order.state_token,
            document_version=version, payload_sha256=fingerprint, prepared_at=utcnow(),
            pdf_filename=pdf.filename, pdf_content=pdf.content, pdf_sha256=sha256(pdf.content).hexdigest(),
        )
        db.session.add(attempt)
        db.session.flush()
        add_audit_event(module="procurement", action="purchase_order_external_email_prepared",
            summary=f"External email draft prepared for {po.po_ref}, document version {version}; no sending or placement was recorded.",
            entity_type="purchase_order_email_attempt", entity_id=attempt.id, reference=po.po_ref,
            actor_id=actor_id, metadata={"purchase_order_id": po.id, "document_version": version,
                "to": primary, "cc": copies, "pdf_sha256": attempt.pdf_sha256, "delivery_verified": False})
        db.session.commit()
        return po, attempt
    except (ValueError, ProcurementValidationError) as exc:
        db.session.rollback()
        raise ProcurementValidationError(str(exc)) from exc
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("This email draft was not duplicated. Reload PO Email to review the saved draft.") from None
    except Exception:
        db.session.rollback()
        raise


def external_draft(*, po_id: int, attempt_id: int, actor_id: int, edit=False):
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    require_email_actor(actor_id, capability="edit" if edit else "view")
    row = db.session.execute(select(PurchaseOrderEmailAttempt).where(
        PurchaseOrderEmailAttempt.id == int(attempt_id),
        PurchaseOrderEmailAttempt.purchase_order_id == int(po_id),
        PurchaseOrderEmailAttempt.delivery_mode == "EXTERNAL",
        PurchaseOrderEmailAttempt.status.in_(("PREPARED", "EXTERNAL_SENT")),
    )).scalar_one_or_none()
    if row is None:
        raise ProcurementValidationError("The external PO email draft was not found.")
    return row


def confirm_external_sent(*, po_id: int, attempt_id: int, actor_id: int, confirmed_sent=False):
    """Record the user's explicit external send and atomically issue that version."""
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    from SIERRA_HEALTHCARE.app.modules.procurement.placement import issue_purchase_order
    try:
        require_email_actor(actor_id)
        if confirmed_sent is not True:
            raise ProcurementValidationError("Confirm that you actually sent this PO email externally before marking it sent.")
        po = _lock_po(po_id)
        attempt = external_draft(po_id=po.id, attempt_id=attempt_id, actor_id=actor_id, edit=True)
        if attempt.status == "EXTERNAL_SENT":
            db.session.commit()
            return po, attempt
        if po.status == PO_STATUS_CANCELLED:
            raise ProcurementValidationError("Cancelled Purchase Orders cannot be placed.")
        if int(attempt.document_version) != current_document_version(po):
            raise ProcurementValidationError("This draft belongs to an older PO version. Review and send the current amended PO.")
        if current_version_has_sent_email(po):
            raise ProcurementValidationError("A send is already recorded for this PO version. No duplicate external send was recorded.")
        po = load_purchase_order_document(po.id)
        snapshot = current_supplier_order_snapshot(po.id, purchase_order=po)
        from SIERRA_HEALTHCARE.app.modules.procurement.services import _current_po_supplier_contact
        contact = _current_po_supplier_contact(po)
        if not snapshot.has_active_quantity or snapshot.state_token != attempt.source_state_token:
            raise ProcurementValidationError("The PO changed after this draft was prepared. Reopen PO Email and review the current document.")
        if str(contact[1]).lower() != str(attempt.recipient_email).lower():
            raise ProcurementValidationError("Supplier email changed after this draft was prepared. Reopen PO Email to review the current recipient.")
        active_message = current_email_is_blocked(po.id, current_document_version(po))
        if active_message is not None:
            raise ProcurementValidationError("An ERP email for this PO version is already queued, submitted, or awaiting reconciliation. Resolve it before recording an external send.")
        issue_purchase_order(po, actor_id=actor_id, method="EXTERNAL", expected_version=int(attempt.document_version), source_ref=attempt.email_ref)
        attempt.status, attempt.confirmed_at, attempt.confirmed_by = "EXTERNAL_SENT", utcnow(), int(actor_id)
        add_audit_event(module="procurement", action="purchase_order_external_send_confirmed",
            summary=f"User confirmed external sending of {po.po_ref}, document version {attempt.document_version}; recipient delivery was not independently verified.",
            entity_type="purchase_order_email_attempt", entity_id=attempt.id, reference=po.po_ref,
            actor_id=actor_id, metadata={"purchase_order_id": po.id, "document_version": int(attempt.document_version),
                "email_ref": attempt.email_ref, "to": attempt.recipient_email, "cc": attempt.cc_text,
                "before": "PREPARED", "after": "EXTERNAL_SENT", "delivery_verified": False})
        db.session.commit()
        return po, attempt
    except (ValueError, ProcurementValidationError) as exc:
        db.session.rollback()
        raise ProcurementValidationError(str(exc)) from exc
    except Exception:
        db.session.rollback()
        raise


def draft_email_bytes(attempt):
    """An Outlook-compatible unsent message with the exact saved PO PDF."""
    message = EmailMessage(policy=SMTP)
    message["To"] = attempt.recipient_email
    if attempt.cc_text:
        message["Cc"] = attempt.cc_text
    message["Subject"] = attempt.subject
    message["X-Unsent"] = "1"
    message["X-APEX-PO-Email-Reference"] = attempt.email_ref
    message.set_content(attempt.body_text or "")
    if attempt.pdf_content:
        message.add_attachment(bytes(attempt.pdf_content), maintype="application", subtype="pdf",
                               filename=attempt.pdf_filename)
    return message.as_bytes()


def record_external_handoff(*, po_id, attempt_id, actor_id, method):
    """Audit the first requested handoff without claiming external sending."""
    from SIERRA_HEALTHCARE.app.modules.procurement.services import ProcurementValidationError
    if method not in {"COPY", "MAILTO", "EML"}:
        raise ProcurementValidationError("Choose a supported external email handoff method.")
    try:
        require_email_actor(actor_id)
        po = _lock_po(po_id)
        draft = external_draft(po_id=po_id, attempt_id=attempt_id, actor_id=actor_id, edit=True)
        exists = db.session.execute(select(AuditEvent.id).where(
            AuditEvent.entity_type == "purchase_order_email_attempt", AuditEvent.entity_id == draft.id,
            AuditEvent.action == "purchase_order_external_email_handoff").limit(1)).scalar_one_or_none()
        if exists is None:
            add_audit_event(module="procurement", action="purchase_order_external_email_handoff",
                summary=f"External email handoff requested for {po.po_ref} via {method}; sending was not verified.",
                entity_type="purchase_order_email_attempt", entity_id=draft.id, reference=po.po_ref, actor_id=actor_id,
                metadata={"purchase_order_id": po.id, "email_ref": draft.email_ref, "method": method,
                          "document_version": draft.document_version, "delivery_verified": False})
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


def external_draft_payload(attempt):
    return {"id": str(attempt.id), "email_ref": attempt.email_ref,
        "status": attempt.status, "document_version": str(attempt.document_version),
        "to": attempt.recipient_email, "cc": attempt.cc_text or "", "subject": attempt.subject,
        "body": attempt.body_text or "", "pdf_filename": attempt.pdf_filename,
        "mailto": "mailto:" + attempt.recipient_email + "?" + urlencode({
            "cc": attempt.cc_text or "", "subject": attempt.subject, "body": attempt.body_text or ""}),
        "delivery_verified": False}
