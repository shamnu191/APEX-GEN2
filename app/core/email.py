from __future__ import annotations

from dataclasses import dataclass
from email.message import EmailMessage
import smtplib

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


def send_email(
    *,
    recipient: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    attachments: list[EmailAttachment] | tuple[EmailAttachment, ...] | None = None,
) -> EmailSendResult:
    """Send a system/legacy email using environment-backed SMTP configuration.

    User-originated supplier PO email does not use this function; it uses the authenticated User OAuth mailbox. Attachments are added by the server before SMTP delivery. SMTP failures are
    returned to the caller so business services can avoid marking work as sent.
    """
    server = current_app.config.get("MAIL_SERVER")
    sender = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
    if not server or not sender:
        return EmailSendResult(False, "Email transport is not configured. Set MAIL_SERVER and MAIL_DEFAULT_SENDER/MAIL_USERNAME.")

    port = int(current_app.config.get("MAIL_PORT") or 587)
    username = current_app.config.get("MAIL_USERNAME") or ""
    password = current_app.config.get("MAIL_PASSWORD") or ""
    use_tls = _bool(current_app.config.get("MAIL_USE_TLS", True))
    timeout = int(current_app.config.get("MAIL_TIMEOUT") or 20)

    try:
        message = EmailMessage()
        message["From"] = sender
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(text_body)
        if html_body:
            message.add_alternative(html_body, subtype="html")

        for attachment in attachments or ():
            mimetype = str(attachment.mimetype or "application/octet-stream").strip().lower()
            if "/" in mimetype:
                maintype, subtype = mimetype.split("/", 1)
            else:
                maintype, subtype = "application", "octet-stream"
            message.add_attachment(
                bytes(attachment.content),
                maintype=maintype or "application",
                subtype=subtype or "octet-stream",
                filename=str(attachment.filename or "attachment"),
            )

        with smtplib.SMTP(server, port, timeout=timeout) as smtp:
            smtp.ehlo()
            if use_tls:
                smtp.starttls()
                smtp.ehlo()
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
        return EmailSendResult(True)
    except Exception as exc:  # transport errors are deliberately converted to a safe status
        return EmailSendResult(False, str(exc)[:500])
