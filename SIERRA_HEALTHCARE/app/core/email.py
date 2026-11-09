from __future__ import annotations

from dataclasses import dataclass

from flask import current_app


@dataclass(frozen=True)
class EmailSendResult:
    success: bool
    error: str | None = None


@dataclass(frozen=True)
class EmailAttachment:
    filename: str
    content: bytes
    mimetype: str = "application/octet-stream"


def _bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def send_email(*, recipient: str, subject: str, text_body: str, html_body: str | None = None,
               attachments=None, cc=None, actor_id=None, idempotency_key=None) -> EmailSendResult:
    """Legacy system entry point. Invoke only after the business commit."""
    from uuid import uuid4
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_service import enqueue_message,dispatch_message
    if db.session.new or db.session.dirty or db.session.deleted:
        return EmailSendResult(False,"Commit business changes before dispatching an optional system email.")
    try:
        row=enqueue_message(actor_id=actor_id,purpose="SYSTEM",idempotency_key=idempotency_key or "system:"+uuid4().hex,
            to=recipient,cc=cc,subject=subject,text_body=text_body,html_body=html_body,attachments=attachments or ())
        mid=int(row.id);db.session.commit()
        result=dispatch_message(mid)
        return EmailSendResult(result.success,result.error)
    except ValueError as exc:
        db.session.rollback();return EmailSendResult(False,str(exc))
    except Exception:
        db.session.rollback();return EmailSendResult(False,"ERP email could not be queued. No personal mailbox fallback was used.")
