"""Explicit supplier-document email service using the existing shared db session.

Notification/system mail bypasses this historical outbox completely.

Call enqueue_message inside a business transaction, commit it, then dispatch.
A durable SENDING claim precedes any external request. Unknown submissions are
not automatically retried. Provider acceptance and final recipient delivery are
intentionally distinguished. No function reads a personal OAuth connection.
"""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import json
import re
from flask import current_app
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload
from sqlalchemy.dialects.postgresql import insert
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.email import EmailAttachment
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from .erp_models import (ERPEmailSender, ERPEmailMessage, ERPEmailRecipient,
                         ERPEmailAttachmentRecord, ERPEmailSubmission)
from .erp_transport import normalize_address, normalize_recipients, validate_content, configuration_error, submit_message

@dataclass(frozen=True)
class DispatchResult:
    message_id: int
    status: str
    error: str | None = None
    @property
    def success(self): return self.status == 'SUBMITTED'


def current_sender():
    from SIERRA_HEALTHCARE.app.independent.database import target, new_session
    if target() == 'life':
        from SIERRA_HEALTHCARE.app.federation.transport import remote_call
        from types import SimpleNamespace
        from datetime import datetime
        value=remote_call('settings/sender',{}).get('sender')
        if value and value.get('verified_at'): value['verified_at']=datetime.fromisoformat(value['verified_at'])
        return SimpleNamespace(**value) if value else None
    return db.session.get(ERPEmailSender, 1)


def sender_status():
    sender = current_sender()
    return sender, configuration_error(sender, current_app.config)


def save_sender(*, actor, provider, sender_email, display_name, enabled):
    if not actor.is_admin: raise ValueError('Only an Admin may change the central ERP sender.')
    if provider not in {'MICROSOFT_APP','SMTP'}: raise ValueError('Choose a supported ERP transport.')
    email = normalize_address(sender_email)
    name = str(display_name or '').strip()
    if not name or len(name) > 120 or any(c in name for c in '\r\n\x00'):
        raise ValueError('Sender display name is required and must be at most 120 characters without newlines.')
    # Serialize first configuration as well as subsequent edits without a racy
    # SELECT-then-INSERT or independent engine.
    from sqlalchemy import text
    db.session.execute(text('SELECT pg_advisory_xact_lock(105, 1)'))
    sender = db.session.execute(select(ERPEmailSender).where(ERPEmailSender.id==1).with_for_update()).scalar_one_or_none()
    if sender is None:
        sender = ERPEmailSender(id=1, provider=provider, sender_email=email, display_name=name, enabled=False, updated_by_user_id=int(actor.id))
        db.session.add(sender)
    sender.provider, sender.sender_email, sender.display_name = provider, email, name
    sender.enabled = bool(enabled)
    sender.updated_by_user_id, sender.updated_at = int(actor.id), utcnow()
    sender.verified_at, sender.verification_note = None, None
    db.session.flush()
    add_audit_event(module='notifications',action='erp_email_sender_updated',summary='Central ERP sender configuration updated.',
        entity_type='erp_email_sender',entity_id=1,actor_id=int(actor.id),
        metadata={'provider':provider,'sender_email':email,'display_name':name,'enabled':bool(enabled)})
    return sender


def enqueue_message(*, actor_id, purpose, idempotency_key, to, cc=None, subject, text_body,
                    html_body=None, attachments=(), purchase_order_id=None,
                    notification_delivery_id=None, source_state_token=None):
    if purpose != 'PURCHASE_ORDER':
        raise ValueError('Notification/system email queues are disabled. Emit the new event in its owning transaction for immediate after-commit SMTP.')
    primary, copies = normalize_recipients(to, cc)
    subject = validate_content(subject,text_body,html_body,attachments)
    if purpose not in {'PURCHASE_ORDER','NOTIFICATION','SYSTEM'}: raise ValueError('Invalid email business purpose.')
    if not re.fullmatch(r'[A-Za-z0-9:._-]{8,180}', str(idempotency_key or '')):
        raise ValueError('The email request key is invalid. Reload the Send Email page.')
    descriptor = {'purpose':purpose,'actor':actor_id,'po':purchase_order_id,'notification':notification_delivery_id,
                  'state':source_state_token,'to':primary,'cc':copies,'subject':subject,'text':text_body,'html':html_body,
                  'attachments':[(f.filename,f.mimetype,hashlib.sha256(f.content).hexdigest()) for f in attachments]}
    fingerprint = hashlib.sha256(json.dumps(descriptor,sort_keys=True,ensure_ascii=True).encode()).hexdigest()
    values = dict(idempotency_key=idempotency_key,payload_hash=fingerprint,purpose=purpose,
                  initiated_by_user_id=actor_id,purchase_order_id=purchase_order_id,
                  notification_delivery_id=notification_delivery_id,source_state_token=source_state_token,
                  subject=subject,text_body=text_body,html_body=html_body,status='PENDING',attempt_count=0,created_at=utcnow())
    mid = db.session.execute(insert(ERPEmailMessage).values(**values).on_conflict_do_nothing(
        constraint='uq_erp_email_message_idempotency').returning(ERPEmailMessage.id)).scalar_one_or_none()
    if mid is None:
        row = db.session.execute(select(ERPEmailMessage).where(ERPEmailMessage.idempotency_key==idempotency_key).with_for_update()).scalar_one()
        if row.payload_hash != fingerprint:
            raise ValueError('This Send request was already saved with different content. Refresh the email page to prepare a new message; the earlier attempt is retained.')
        return row
    db.session.add_all([ERPEmailRecipient(message_id=int(mid),recipient_type=kind,email=email)
                        for kind,emails in (('TO',primary),('CC',copies)) for email in emails])
    db.session.add_all([ERPEmailAttachmentRecord(message_id=int(mid),filename=f.filename,mimetype=f.mimetype,
        byte_count=len(f.content),sha256=hashlib.sha256(f.content).hexdigest(),content=f.content) for f in attachments])
    db.session.flush()
    return db.session.get(ERPEmailMessage,int(mid))


def _message_query(mid, *, lock=True):
    stmt = select(ERPEmailMessage).where(ERPEmailMessage.id==int(mid)).options(
        selectinload(ERPEmailMessage.recipients),selectinload(ERPEmailMessage.attachments).undefer(ERPEmailAttachmentRecord.content))
    if lock: stmt=stmt.with_for_update(skip_locked=True)
    return stmt.execution_options(populate_existing=True)


def _po_for_dispatch(row):
    if row.purchase_order_id is None: return None
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderEmailAttempt, PO_STATUS_CANCELLED
    from SIERRA_HEALTHCARE.app.modules.procurement.email_workflow import require_email_actor, current_document_version, current_version_has_sent_email
    require_email_actor(row.initiated_by_user_id)
    po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id==row.purchase_order_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    attempt = db.session.execute(select(PurchaseOrderEmailAttempt).where(PurchaseOrderEmailAttempt.erp_email_message_id == row.id)).scalar_one_or_none()
    version = int(attempt.document_version or 1) if attempt else 1
    if po is None or po.status == PO_STATUS_CANCELLED:
        raise ValueError('Purchase Order is cancelled or unavailable. This email was not submitted.')
    if current_document_version(po) != version:
        raise ValueError('A newer PO amendment exists. Prepare its current email; this earlier version was not sent.')
    if current_version_has_sent_email(po):
        raise ValueError('A send is already recorded for this PO document version. This email was not resubmitted.')
    from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_supplier_order_snapshot
    snap = current_supplier_order_snapshot(po.id,purchase_order=po)
    if not snap.has_active_quantity or snap.state_token != row.source_state_token:
        raise ValueError('The Purchase Order changed after this email was prepared. Open Send Email again to generate current documents; no stale document was sent.')
    from SIERRA_HEALTHCARE.app.modules.procurement.services import _current_po_supplier_contact
    contact = _current_po_supplier_contact(po)
    # Canonical supplier contact is rechecked immediately before transport.
    recipient = contact[1] if isinstance(contact, tuple) else contact
    if isinstance(contact, dict): recipient = contact.get('email')
    actual_to = [r.email for r in row.recipients if r.recipient_type=='TO']
    if normalize_address(recipient) not in actual_to:
        raise ValueError('Supplier email changed after this message was prepared. Open Send Email again; the stale recipient was not used.')
    return po


def _finish_po(row, po):
    if row.purchase_order_id is None: return
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderEmailAttempt, PO_EMAIL_SENT, PO_EMAIL_FAILED
    from SIERRA_HEALTHCARE.app.modules.procurement.services import refresh_po_status
    po = po or db.session.get(PurchaseOrder,row.purchase_order_id)
    attempt = db.session.execute(select(PurchaseOrderEmailAttempt).where(PurchaseOrderEmailAttempt.erp_email_message_id==row.id)).scalar_one_or_none()
    if attempt:
        attempt.status = 'SENT' if row.status=='SUBMITTED' else 'FAILED' if row.status=='FAILED' else 'PENDING'
        attempt.error_summary = row.last_error
        if row.status == 'SUBMITTED':
            attempt.confirmed_at, attempt.confirmed_by = utcnow(), row.initiated_by_user_id
    if row.status == 'SUBMITTED' and po is not None:
        from SIERRA_HEALTHCARE.app.modules.procurement.placement import issue_purchase_order
        issue_purchase_order(po, actor_id=row.initiated_by_user_id, method='ERP',
            expected_version=int(attempt.document_version or 1) if attempt else 1,
            source_ref=attempt.email_ref if attempt else str(row.id))
    if po is not None and row.status in {'SUBMITTED','FAILED'} and (row.status == 'SUBMITTED' or (po.email_status != 'SENT' and po.status != 'CANCELLED')):
        # An email failure never cancels the PO or rolls back the original order.
        po.email_status = PO_EMAIL_SENT if row.status=='SUBMITTED' else PO_EMAIL_FAILED
        po.updated_at = utcnow()
        refresh_po_status(po)
    add_audit_event(module='procurement',action='purchase_order_email_'+row.status.lower(),
        summary=f'Purchase Order email {row.id}: {row.status.lower()}; recipient delivery is not independently verified.',
        entity_type='erp_email_message',entity_id=int(row.id),actor_id=row.initiated_by_user_id,
        metadata={'purchase_order_id':row.purchase_order_id,'sender':row.sender_email,'status':row.status})


def _po_sent_notifications(row, po):
    if row.status != 'SUBMITTED' or po is None: return
    # A notification/outbox problem must not undo provider acceptance or PO state.
    try:
        with db.session.begin_nested():
            from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_event,emit_permission_event
            from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderEmailAttempt
            attempt = db.session.execute(select(PurchaseOrderEmailAttempt).where(PurchaseOrderEmailAttempt.erp_email_message_id == row.id)).scalar_one_or_none()
            version = int(attempt.document_version or 1) if attempt else 1
            description = f'{po.po_ref} amendment version {version}' if version > 1 else po.po_ref
            emit_event(event_code='PO_SENT',user_ids=(po.requester_id,),permission_key='procurement_my_orders',
                message=f'{description} was submitted to the ERP email provider.',source_type='PURCHASE_ORDER',source_id=po.id,
                target_action='PROCUREMENT_MY_ORDER',event_key=f'po-central-email:{row.id}:v{version}',reference=po.po_ref)
            emit_permission_event(event_code='PO_SENT',permission_key='procurement_purchase_orders',capability='view',
                exclude_user_ids=(po.requester_id,),message=f'{description} was submitted to the ERP email provider.',source_type='PURCHASE_ORDER',
                source_id=po.id,target_action='PROCUREMENT_ORDER',event_key=f'po-central-email:{row.id}:v{version}',reference=po.po_ref)
    except Exception:
        current_app.logger.warning('PO email submitted; optional notification could not be queued message_id=%s', row.id)


def dispatch_message(message_id, *, retry_failed=False):
    """Send a committed outbox row at most once without an explicit safe retry.

    Caller must commit before entering this boundary. No business session is
    silently rolled back to make room for a provider call.
    """
    row = db.session.execute(_message_query(message_id)).scalar_one_or_none()
    if row is None:
        db.session.rollback(); return DispatchResult(int(message_id),'SENDING','Message is unavailable or another sender is processing it.')
    if row.purpose != 'PURCHASE_ORDER' or row.notification_delivery_id is not None:
        db.session.rollback()
        return DispatchResult(int(message_id), 'DISABLED',
            'Historical notification/system email delivery is disabled. No replay or retry was performed.')
    if row.status == 'SUBMITTED':
        db.session.rollback(); return DispatchResult(int(message_id),'SUBMITTED')
    if row.status in {'SENDING','UNKNOWN'}:
        status=row.status; db.session.rollback()
        return DispatchResult(int(message_id),status,'Submission may already have reached the provider. Automatic resend is blocked; reconcile the ERP mailbox.')
    if row.status == 'FAILED' and not retry_failed:
        error=row.last_error; db.session.rollback(); return DispatchResult(int(message_id),'FAILED',error)
    sender = current_sender()
    sender_enabled = bool(sender and sender.enabled)
    row.status, row.last_error = 'SENDING', None
    row.attempt_count = int(row.attempt_count or 0)+1
    row.last_attempt_at=utcnow()
    from SIERRA_HEALTHCARE.app.independent.database import target
    row.sender_config_id = sender.id if sender and target() != 'life' else None
    row.sender_email = sender.sender_email if sender else None
    row.sender_name = sender.display_name if sender else None
    attempt = ERPEmailSubmission(message_id=row.id,attempt_number=row.attempt_count,status='SENDING',
        sender_config_id=row.sender_config_id,sender_email=row.sender_email,sender_name=row.sender_name,
        provider=sender.provider if sender else None)
    db.session.add(attempt); db.session.flush()
    aid, po_id = int(attempt.id), row.purchase_order_id
    # Persist the claim BEFORE the HTTP/SMTP call, even if the process later dies.
    db.session.commit()
    transport_started, po = False, None
    try:
        row=db.session.execute(_message_query(message_id,lock=False)).scalar_one()
        if po_id is not None:
            po=_po_for_dispatch(row)  # PO lock then outbox lock, matching enqueue order.
        row=db.session.execute(_message_query(message_id)).scalar_one()
        attempt=db.session.get(ERPEmailSubmission,aid)
        if row.status!='SENDING': raise ValueError('The email send state changed; the message was not submitted.')
        # Freeze the exact configured identity used for this durable attempt.
        from types import SimpleNamespace
        sender_snapshot = SimpleNamespace(enabled=sender_enabled,provider=attempt.provider,
            sender_email=attempt.sender_email,display_name=attempt.sender_name) if sender else None
        files = [EmailAttachment(filename=f.filename,content=bytes(f.content),mimetype=f.mimetype) for f in row.attachments]
        transport_started=True
        result=submit_message(sender=sender_snapshot,settings=current_app.config,
            to=[r.email for r in row.recipients if r.recipient_type=='TO'],cc=[r.email for r in row.recipients if r.recipient_type=='CC'],
            subject=row.subject,text_body=row.text_body,html_body=row.html_body,attachments=files,message_id=row.id)
        row.status='SUBMITTED' if result.success else 'UNKNOWN' if result.ambiguous else 'FAILED'
        row.last_error=result.error
        row.submitted_at=utcnow() if result.success else None
        attempt.status,attempt.error_summary,attempt.completed_at=row.status,row.last_error,utcnow()
        _finish_po(row,po)
        _po_sent_notifications(row,po)
        status,error=row.status,row.last_error
        db.session.commit()
        return DispatchResult(int(message_id),status,error)
    except Exception as exc:
        db.session.rollback()
        status='UNKNOWN' if transport_started else 'FAILED'
        error=('Provider submission could not be confirmed. Check the ERP mailbox; no automatic resend will occur.' if transport_started
               else str(exc) if isinstance(exc,ValueError) else 'Email validation failed before provider submission. Review the saved email and configuration.')
        try:
            error_po=None
            if po_id is not None:
                from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
                error_po=db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id==po_id).with_for_update()).scalar_one_or_none()
            row=db.session.execute(_message_query(message_id)).scalar_one_or_none()
            if row and row.status=='SENDING':
                row.status,row.last_error=status,error
                attempt=db.session.get(ERPEmailSubmission,aid)
                if attempt: attempt.status,attempt.error_summary,attempt.completed_at=status,error,utcnow()
                _finish_po(row,error_po)
                db.session.commit()
            elif row and row.status=='SUBMITTED':
                db.session.rollback(); return DispatchResult(int(message_id),'SUBMITTED')
            else: db.session.rollback()
        except Exception: db.session.rollback()
        return DispatchResult(int(message_id),status,error)
