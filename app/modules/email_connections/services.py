from __future__ import annotations

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from email.message import EmailMessage
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.audit import add_audit_event
from app.core.email import EmailAttachment, EmailSendResult
from app.core.models import User
from app.core.security import generate_temporary_password
from app.core.timezone import utcnow
from app.extensions import db
from app.modules.email_connections.models import (
    EMAIL_CONNECTION_CONNECTED,
    EMAIL_CONNECTION_NEEDS_RECONNECT,
    EMAIL_PROVIDER_GOOGLE,
    EMAIL_PROVIDER_MICROSOFT,
    PasswordResetRequest,
    UserEmailConnection,
)


class EmailConnectionError(ValueError):
    pass


class EmailNotConnectedError(EmailConnectionError):
    pass


class EmailProviderAuthorizationError(EmailConnectionError):
    pass


class PasswordResetError(ValueError):
    pass


@dataclass(frozen=True)
class OAuthProviderConfig:
    provider: str
    label: str
    client_id: str
    client_secret: str
    authorize_url: str
    token_url: str
    scopes: tuple[str, ...]
    redirect_uri: str


@dataclass(frozen=True)
class OAuthIdentity:
    account_id: str
    email: str


def normalize_user_email(value) -> str:
    return str(value or "").strip().casefold()


def validate_user_email(value) -> str:
    email = normalize_user_email(value)
    if not email or len(email) > 255 or "@" not in email or email.startswith("@") or email.endswith("@"):
        raise ValueError("A valid Email is required.")
    return email


def ensure_user_email_unique(email: str, *, exclude_user_id: int | None = None) -> None:
    normalized = validate_user_email(email)
    # PostgreSQL transaction-scoped advisory lock closes the case-insensitive
    # create/update race without rewriting legacy User rows or adding a duplicate
    # identity column. The existing users.email UNIQUE constraint remains intact.
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtext(normalized))))
    stmt = select(User.id).where(func.lower(func.btrim(User.email)) == normalized)
    if exclude_user_id is not None:
        stmt = stmt.where(User.id != exclude_user_id)
    if db.session.execute(stmt.limit(1)).scalar_one_or_none() is not None:
        raise ValueError("That email already exists.")


def _fernet() -> Fernet:
    raw = str(current_app.config.get("EMAIL_TOKEN_ENCRYPTION_KEY") or "").strip()
    if not raw:
        raise EmailConnectionError("Email token encryption is not configured. Ask the administrator to configure EMAIL_TOKEN_ENCRYPTION_KEY.")
    try:
        return Fernet(raw.encode("ascii"))
    except (ValueError, TypeError) as exc:
        raise EmailConnectionError("Email token encryption configuration is invalid.") from exc


def encrypt_secret(value: str) -> str:
    secret = str(value or "")
    if not secret:
        raise EmailConnectionError("The provider did not return a reusable authorization token. Reconnect and grant offline access.")
    return _fernet().encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_secret(value: str | None) -> str:
    if not value:
        raise EmailConnectionError("Email connection must be reconnected.")
    try:
        return _fernet().decrypt(str(value).encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError) as exc:
        raise EmailConnectionError("Email connection credentials could not be decrypted. Please reconnect your mailbox.") from exc


def _provider_redirect(provider: str, callback_uri: str) -> str:
    key = "GOOGLE_OAUTH_REDIRECT_URI" if provider == EMAIL_PROVIDER_GOOGLE else "MICROSOFT_OAUTH_REDIRECT_URI"
    configured = str(current_app.config.get(key) or "").strip()
    return configured or callback_uri


def provider_config(provider: str, *, callback_uri: str) -> OAuthProviderConfig:
    code = str(provider or "").strip().upper()
    if code == EMAIL_PROVIDER_GOOGLE:
        client_id = str(current_app.config.get("GOOGLE_OAUTH_CLIENT_ID") or "").strip()
        client_secret = str(current_app.config.get("GOOGLE_OAUTH_CLIENT_SECRET") or "").strip()
        if not client_id or not client_secret:
            raise EmailConnectionError("Google email connection is not configured for this ERP deployment.")
        return OAuthProviderConfig(
            provider=code,
            label="Google / Gmail",
            client_id=client_id,
            client_secret=client_secret,
            authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
            token_url="https://oauth2.googleapis.com/token",
            scopes=("openid", "email", "profile", "https://www.googleapis.com/auth/gmail.send"),
            redirect_uri=_provider_redirect(code, callback_uri),
        )
    if code == EMAIL_PROVIDER_MICROSOFT:
        client_id = str(current_app.config.get("MICROSOFT_OAUTH_CLIENT_ID") or "").strip()
        client_secret = str(current_app.config.get("MICROSOFT_OAUTH_CLIENT_SECRET") or "").strip()
        tenant = str(current_app.config.get("MICROSOFT_OAUTH_TENANT") or "organizations").strip() or "organizations"
        if not client_id or not client_secret:
            raise EmailConnectionError("Microsoft 365 email connection is not configured for this ERP deployment.")
        base = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0"
        return OAuthProviderConfig(
            provider=code,
            label="Microsoft 365 / Outlook",
            client_id=client_id,
            client_secret=client_secret,
            authorize_url=f"{base}/authorize",
            token_url=f"{base}/token",
            scopes=("openid", "profile", "email", "offline_access", "https://graph.microsoft.com/User.Read", "https://graph.microsoft.com/Mail.Send"),
            redirect_uri=_provider_redirect(code, callback_uri),
        )
    raise EmailConnectionError("Unsupported email provider.")


def configured_providers(*, callback_uri_by_provider: dict[str, str]) -> list[dict]:
    rows = []
    for provider in (EMAIL_PROVIDER_MICROSOFT, EMAIL_PROVIDER_GOOGLE):
        try:
            cfg = provider_config(provider, callback_uri=callback_uri_by_provider[provider])
            _fernet()
        except EmailConnectionError:
            continue
        rows.append({"provider": provider, "label": cfg.label})
    return rows


def new_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def authorization_url(cfg: OAuthProviderConfig, *, state: str, code_challenge: str) -> str:
    params = {
        "client_id": cfg.client_id,
        "redirect_uri": cfg.redirect_uri,
        "response_type": "code",
        "scope": " ".join(cfg.scopes),
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if cfg.provider == EMAIL_PROVIDER_GOOGLE:
        params.update({"access_type": "offline", "include_granted_scopes": "true", "prompt": "consent"})
    else:
        params["response_mode"] = "query"
        params["prompt"] = "select_account"
    return cfg.authorize_url + "?" + urlencode(params)


def _safe_json_response(response) -> dict:
    raw = response.read()
    if not raw:
        return {}
    try:
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise EmailConnectionError("Email provider returned an invalid response.") from exc
    if not isinstance(value, dict):
        raise EmailConnectionError("Email provider returned an invalid response.")
    return value


def _http_json(url: str, *, method: str = "GET", headers: dict[str, str] | None = None, payload: dict | None = None, timeout: int = 20) -> tuple[int, dict]:
    data = None
    request_headers = {"Accept": "application/json", **(headers or {})}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=request_headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as response:
            return int(response.status), _safe_json_response(response)
    except HTTPError as exc:
        try:
            detail = _safe_json_response(exc)
        except Exception:
            detail = {}
        error_code = str(detail.get("error") or detail.get("error_description") or "").strip()
        exc_type = EmailProviderAuthorizationError if exc.code in {401, 403} else EmailConnectionError
        raise exc_type(f"Email provider request failed ({exc.code})" + (f": {error_code[:120]}" if error_code else ".")) from None
    except URLError as exc:
        raise EmailConnectionError("Unable to reach the email provider. Try again later.") from exc


def _http_empty(url: str, *, headers: dict[str, str], payload: dict, timeout: int = 20) -> int:
    req = Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Accept": "application/json", "Content-Type": "application/json", **headers}, method="POST")
    try:
        with urlopen(req, timeout=timeout) as response:
            response.read()
            return int(response.status)
    except HTTPError as exc:
        exc_type = EmailProviderAuthorizationError if exc.code in {401, 403} else EmailConnectionError
        raise exc_type(f"Email provider rejected the send request ({exc.code}).") from None
    except URLError as exc:
        raise EmailConnectionError("Unable to reach the email provider. Email was not sent.") from exc


def _http_form(url: str, payload: dict[str, str], *, timeout: int = 20) -> dict:
    req = Request(url, data=urlencode(payload).encode("utf-8"), headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    try:
        with urlopen(req, timeout=timeout) as response:
            return _safe_json_response(response)
    except HTTPError as exc:
        try:
            detail = _safe_json_response(exc)
        except Exception:
            detail = {}
        error_code = str(detail.get("error") or "").strip().lower()
        # invalid_grant and HTTP 401/403 indicate revoked/expired User
        # authorization. Other failures (for example provider 5xx/network) must
        # not purge an otherwise valid connection.
        if exc.code in {401, 403} or error_code in {"invalid_grant", "interaction_required", "consent_required"}:
            raise EmailProviderAuthorizationError("Email provider authorization is no longer valid.") from None
        raise EmailConnectionError(f"Email authorization service failed ({exc.code}).") from None
    except URLError as exc:
        raise EmailConnectionError("Unable to reach the email provider. Try again later.") from exc


def exchange_authorization_code(cfg: OAuthProviderConfig, *, code: str, code_verifier: str) -> dict:
    token = _http_form(cfg.token_url, {
        "client_id": cfg.client_id,
        "client_secret": cfg.client_secret,
        "code": str(code),
        "code_verifier": str(code_verifier),
        "redirect_uri": cfg.redirect_uri,
        "grant_type": "authorization_code",
    })
    if not token.get("access_token"):
        raise EmailConnectionError("Email provider did not return an access token.")
    return token


def provider_identity(provider: str, access_token: str) -> OAuthIdentity:
    headers = {"Authorization": f"Bearer {access_token}"}
    if provider == EMAIL_PROVIDER_GOOGLE:
        _, payload = _http_json("https://openidconnect.googleapis.com/v1/userinfo", headers=headers)
        if payload.get("email_verified") is False:
            raise EmailConnectionError("Google did not verify the connected mailbox email.")
        account_id = str(payload.get("sub") or "").strip()
        email = normalize_user_email(payload.get("email"))
    elif provider == EMAIL_PROVIDER_MICROSOFT:
        _, payload = _http_json("https://graph.microsoft.com/v1.0/me?$select=id,mail,userPrincipalName", headers=headers)
        account_id = str(payload.get("id") or "").strip()
        email = normalize_user_email(payload.get("mail") or payload.get("userPrincipalName"))
    else:
        raise EmailConnectionError("Unsupported email provider.")
    if not account_id or not email:
        raise EmailConnectionError("Email provider did not return a usable mailbox identity.")
    return OAuthIdentity(account_id=account_id, email=email)


def save_connection(*, user: User, cfg: OAuthProviderConfig, identity: OAuthIdentity, token: dict) -> UserEmailConnection:
    expected = normalize_user_email(user.email)
    if not expected:
        raise EmailConnectionError("Your ERP User does not have an Email configured. Ask the administrator to update it first.")
    if identity.email.casefold() != expected.casefold():
        raise EmailConnectionError("The connected mailbox does not match your ERP email account.")

    existing = db.session.execute(
        select(UserEmailConnection).where(UserEmailConnection.user_id == user.id).with_for_update()
    ).scalar_one_or_none()
    refresh_token = str(token.get("refresh_token") or "").strip()
    if not refresh_token and existing is not None and existing.provider == cfg.provider:
        try:
            refresh_token = decrypt_secret(existing.encrypted_refresh_token)
        except EmailConnectionError:
            refresh_token = ""
    if not refresh_token:
        raise EmailConnectionError("The provider did not return offline authorization. Reconnect and grant mailbox access.")

    encrypted = encrypt_secret(refresh_token)
    try:
        if existing is None:
            existing = UserEmailConnection(user_id=user.id)
            db.session.add(existing)
        existing.provider = cfg.provider
        existing.provider_account_id = identity.account_id
        existing.connected_email = identity.email
        existing.encrypted_refresh_token = encrypted
        existing.connection_status = EMAIL_CONNECTION_CONNECTED
        existing.connected_at = utcnow()
        existing.updated_at = utcnow()
        existing.revoked_at = None
        db.session.flush()
        add_audit_event(
            module="email_connections",
            action="email_connected",
            summary=f"Email connection established for user {user.username}.",
            entity_type="user_email_connection",
            entity_id=existing.id,
            reference=user.username,
            metadata={"provider": cfg.provider, "connected_email": identity.email},
            actor_id=user.id,
        )
        db.session.commit()
        return existing
    except IntegrityError:
        db.session.rollback()
        raise EmailConnectionError("This mailbox is already connected to another ERP User.") from None


def disconnect_connection(*, user: User) -> bool:
    row = db.session.execute(select(UserEmailConnection).where(UserEmailConnection.user_id == user.id).with_for_update()).scalar_one_or_none()
    if row is None:
        return False
    provider = row.provider
    connection_id = row.id
    db.session.delete(row)
    add_audit_event(
        module="email_connections",
        action="email_disconnected",
        summary=f"Email connection removed for user {user.username}.",
        entity_type="user_email_connection",
        entity_id=connection_id,
        reference=user.username,
        metadata={"provider": provider},
        actor_id=user.id,
    )
    db.session.commit()
    return True


def mark_connection_needs_reconnect(*, user_id: int, reason: str = "authorization_failed") -> None:
    """Persist only a reconnect-required status after the caller rolled back its business transaction."""
    row = db.session.execute(
        select(UserEmailConnection).where(UserEmailConnection.user_id == int(user_id)).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        return
    row.connection_status = EMAIL_CONNECTION_NEEDS_RECONNECT
    row.encrypted_refresh_token = None
    row.revoked_at = utcnow()
    row.updated_at = utcnow()
    add_audit_event(
        module="email_connections",
        action="email_reconnect_required",
        summary=f"Email connection for user ID {row.user_id} requires reconnection.",
        entity_type="user_email_connection",
        entity_id=row.id,
        metadata={"provider": row.provider, "reason": str(reason)[:120]},
        actor_id=row.user_id,
    )
    db.session.commit()


def _refresh_access_token(row: UserEmailConnection, cfg: OAuthProviderConfig) -> str:
    try:
        refresh_token = decrypt_secret(row.encrypted_refresh_token)
    except EmailConnectionError as exc:
        raise EmailNotConnectedError("Email connection expired or was revoked. Please reconnect your mailbox.") from exc
    payload = {
        "client_id": cfg.client_id,
        "client_secret": cfg.client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    if cfg.provider == EMAIL_PROVIDER_MICROSOFT:
        payload["scope"] = " ".join(cfg.scopes)
    try:
        token = _http_form(cfg.token_url, payload)
    except EmailProviderAuthorizationError as exc:
        raise EmailNotConnectedError("Email connection expired or was revoked. Please reconnect your mailbox.") from exc
    access_token = str(token.get("access_token") or "").strip()
    if not access_token:
        raise EmailConnectionError("Email provider did not return an access token.")
    rotated = str(token.get("refresh_token") or "").strip()
    if rotated:
        # Remains in the caller's existing SQLAlchemy transaction; never commit
        # through the email helper because PO state may still need rollback.
        row.encrypted_refresh_token = encrypt_secret(rotated)
        row.updated_at = utcnow()
    return access_token


def _google_send(*, access_token: str, sender_email: str, recipient: str, subject: str, text_body: str, html_body: str | None, attachments: list[EmailAttachment]) -> None:
    message = EmailMessage()
    message["From"] = sender_email
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(text_body)
    if html_body:
        message.add_alternative(html_body, subtype="html")
    for attachment in attachments:
        mimetype = str(attachment.mimetype or "application/octet-stream")
        maintype, subtype = mimetype.split("/", 1) if "/" in mimetype else ("application", "octet-stream")
        message.add_attachment(bytes(attachment.content), maintype=maintype, subtype=subtype, filename=attachment.filename)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    status, _ = _http_json(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        method="POST",
        headers={"Authorization": f"Bearer {access_token}"},
        payload={"raw": raw},
    )
    if status not in {200, 201}:
        raise EmailConnectionError("Gmail did not accept the message.")


MICROSOFT_SENDMAIL_INLINE_ATTACHMENT_BINARY_LIMIT = 2_500_000


def _microsoft_send(*, access_token: str, recipient: str, subject: str, text_body: str, html_body: str | None, attachments: list[EmailAttachment]) -> None:
    # Graph write requests are capped at roughly 4 MB and Base64 expands file
    # content. Keep the existing /me/sendMail + fileAttachment path safely below
    # that ceiling. Larger-file upload sessions can be added as a separate
    # workflow later without risking false send failures here.
    total_binary = sum(len(bytes(a.content)) for a in attachments)
    if total_binary > MICROSOFT_SENDMAIL_INLINE_ATTACHMENT_BINARY_LIMIT:
        raise EmailConnectionError(
            "Microsoft 365 attachments are too large for the current direct-send path. "
            "Keep the combined official PO PDF and supporting files below about 2.5 MB."
        )
    attachment_rows = [
        {
            "@odata.type": "#microsoft.graph.fileAttachment",
            "name": str(a.filename),
            "contentType": str(a.mimetype or "application/octet-stream"),
            "contentBytes": base64.b64encode(bytes(a.content)).decode("ascii"),
        }
        for a in attachments
    ]
    status = _http_empty(
        "https://graph.microsoft.com/v1.0/me/sendMail",
        headers={"Authorization": f"Bearer {access_token}"},
        payload={
            "message": {
                "subject": subject,
                "body": {"contentType": "HTML" if html_body else "Text", "content": html_body or text_body},
                "toRecipients": [{"emailAddress": {"address": recipient}}],
                "attachments": attachment_rows,
            },
            "saveToSentItems": True,
        },
    )
    if status != 202:
        raise EmailConnectionError("Microsoft 365 did not accept the message.")


def send_user_email(*, user_id: int, recipient: str, subject: str, text_body: str, html_body: str | None = None, attachments: list[EmailAttachment] | None = None, callback_uri_by_provider: dict[str, str] | None = None) -> EmailSendResult:
    """Send from exactly one ERP User's OAuth-connected mailbox.

    No global SMTP fallback is allowed for user-originated supplier communication.
    The connection is resolved only by the BIGINT user_id supplied by the
    authenticated business service.
    """
    row = db.session.execute(select(UserEmailConnection).where(UserEmailConnection.user_id == int(user_id))).scalar_one_or_none()
    if row is None:
        raise EmailNotConnectedError("EMAIL NOT CONNECTED — Connect your email account before sending supplier emails.")
    if row.connection_status != EMAIL_CONNECTION_CONNECTED:
        raise EmailNotConnectedError("Email connection expired or was revoked. Please reconnect your mailbox.")
    user = db.session.get(User, int(user_id))
    if user is None or normalize_user_email(user.email) != normalize_user_email(row.connected_email):
        raise EmailNotConnectedError("The connected mailbox no longer matches this ERP User email. Please reconnect your mailbox.")
    callbacks = callback_uri_by_provider or {EMAIL_PROVIDER_GOOGLE: "", EMAIL_PROVIDER_MICROSOFT: ""}
    cfg = provider_config(row.provider, callback_uri=callbacks.get(row.provider, ""))
    try:
        access_token = _refresh_access_token(row, cfg)
    except EmailNotConnectedError:
        raise
    except EmailConnectionError as exc:
        return EmailSendResult(False, str(exc)[:500])
    try:
        if row.provider == EMAIL_PROVIDER_GOOGLE:
            _google_send(access_token=access_token, sender_email=row.connected_email, recipient=recipient, subject=subject, text_body=text_body, html_body=html_body, attachments=list(attachments or []))
        elif row.provider == EMAIL_PROVIDER_MICROSOFT:
            _microsoft_send(access_token=access_token, recipient=recipient, subject=subject, text_body=text_body, html_body=html_body, attachments=list(attachments or []))
        else:
            raise EmailConnectionError("Unsupported email provider.")
        return EmailSendResult(True)
    except EmailProviderAuthorizationError as exc:
        raise EmailNotConnectedError("Email connection expired or was revoked. Please reconnect your mailbox.") from exc
    except EmailConnectionError as exc:
        # Provider/API errors never include OAuth token payloads in UI/logs.
        return EmailSendResult(False, str(exc)[:500])


def get_connection_for_user(user_id: int) -> UserEmailConnection | None:
    return db.session.execute(select(UserEmailConnection).where(UserEmailConnection.user_id == int(user_id))).scalar_one_or_none()


def request_password_reset(identifier: str) -> None:
    normalized = str(identifier or "").strip().casefold()
    if not normalized:
        return
    matches = list(db.session.execute(
        select(User).where(
            (func.lower(func.btrim(User.username)) == normalized)
            | (func.lower(func.btrim(User.email)) == normalized)
        ).limit(2)
    ).scalars())
    # An identifier that ambiguously matches one User's username and another
    # User's email must never reset the wrong account. Public behavior remains
    # the same neutral response in all cases.
    if len(matches) != 1:
        return
    user = matches[0]
    if user.access_status == "REMOVED":
        return
    pending = db.session.execute(
        select(PasswordResetRequest).where(PasswordResetRequest.user_id == user.id, PasswordResetRequest.status == "PENDING").with_for_update()
    ).scalar_one_or_none()
    if pending is None:
        db.session.add(PasswordResetRequest(user_id=user.id, status="PENDING"))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()  # concurrent request already created; neutral public result remains identical


def reset_user_password_secure(*, user: User, actor: User, reason: str | None = None) -> str:
    if user.is_admin:
        raise PasswordResetError("The primary Admin password is protected from delegated reset.")
    if user.access_status == "REMOVED":
        raise PasswordResetError("Removed User access cannot be reset. Restore the account according to current access rules first.")
    temporary_password = generate_temporary_password()
    user.set_password(temporary_password)
    user.must_change_password = True
    user.auth_version = int(user.auth_version or 1) + 1
    user.updated_at = utcnow()
    pending = list(db.session.execute(
        select(PasswordResetRequest).where(PasswordResetRequest.user_id == user.id, PasswordResetRequest.status == "PENDING").with_for_update()
    ).scalars())
    now = utcnow()
    for row in pending:
        row.status = "COMPLETED"
        row.completed_at = now
        row.completed_by_user_id = actor.id
    add_audit_event(
        module="admin_users",
        action="password_reset",
        summary=f"Password reset for user {user.username} by {actor.username}.",
        entity_type="user",
        entity_id=user.id,
        reference=user.username,
        metadata={"must_change_password": True, "sessions_revoked": True, "reset_request_count": len(pending), "reason": str(reason or "").strip() or None},
        actor_id=actor.id,
    )
    return temporary_password
