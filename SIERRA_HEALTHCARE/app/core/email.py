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
    """Stage system notification email; the caller must commit its business event.

    Success means prepared for after-commit execution, not SMTP acceptance or
    delivery. No queue/history row or independent transaction is created here.
    """
    from SIERRA_HEALTHCARE.app.modules.notifications.email_service import stage_system_email
    if not str(idempotency_key or '').strip():
        return EmailSendResult(False, 'A stable business-event idempotency key is required.')
    identity = stage_system_email(recipient=recipient, subject=subject, text_body=text_body,
        html_body=html_body, attachments=attachments or (), cc=cc or (), actor_id=actor_id,
        idempotency_key=idempotency_key)
    return EmailSendResult(bool(identity), None if identity else 'System email was not staged. Review the application log; no queue or retry was created.')
