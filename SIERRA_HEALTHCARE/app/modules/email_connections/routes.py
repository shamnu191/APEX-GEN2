from __future__ import annotations

import secrets

from flask import Blueprint, flash, redirect, request, session, url_for
from flask_login import current_user, login_required

from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, default_workspace, invalidate_access_state, workspace_entitled, workspace_url_for
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.email_connections.models import EMAIL_PROVIDER_GOOGLE, EMAIL_PROVIDER_MICROSOFT
from SIERRA_HEALTHCARE.app.modules.email_connections.services import (
    EmailConnectionError,
    authorization_url,
    configured_providers,
    disconnect_connection,
    exchange_authorization_code,
    new_pkce_pair,
    provider_config,
    provider_identity,
    save_connection,
)

bp = Blueprint("email_connections", __name__, url_prefix="/email-settings", template_folder="templates")


def _callback_uri(provider: str) -> str:
    return url_for("email_connections.oauth_callback", provider=provider.lower(), _external=True)


def _callbacks() -> dict[str, str]:
    return {
        EMAIL_PROVIDER_GOOGLE: _callback_uri(EMAIL_PROVIDER_GOOGLE),
        EMAIL_PROVIDER_MICROSOFT: _callback_uri(EMAIL_PROVIDER_MICROSOFT),
    }


def _profile_redirect(workspace: str | None = None):
    """Return to the initiating entitled shell without changing OAuth identity.

    The OAuth destination is stored only in the existing signed, user-bound
    state. Revalidate after the provider round trip; revocation cannot grant a
    workspace through a previously saved return destination.
    """
    invalidate_access_state(current_user.id)
    target = workspace or current_workspace()
    if not workspace_entitled(current_user, target):
        target = default_workspace(current_user)
    if not workspace_entitled(current_user, target):
        return redirect(url_for("workspaces.no_access"))
    return redirect(workspace_url_for("auth.my_profile", workspace=target))


@bp.get("/")
@login_required
def settings():
    # Backward-compatible entry point. OAuth callback URLs stay under
    # /email-settings; the normal user-facing settings surface is My Profile.
    return _profile_redirect()


@bp.get("/connect/<provider>")
@login_required
def connect(provider: str):
    code = str(provider or "").strip().upper()
    try:
        cfg = provider_config(code, callback_uri=_callback_uri(code))
        # Also validates that token encryption is available before redirecting.
        providers = configured_providers(callback_uri_by_provider=_callbacks())
        if not any(row["provider"] == code for row in providers):
            raise EmailConnectionError("This email provider is not fully configured for this ERP deployment.")
        state = secrets.token_urlsafe(32)
        verifier, challenge = new_pkce_pair()
        session["email_oauth_state"] = {"state": state, "provider": code, "user_id": int(current_user.id),
            "verifier": verifier, "workspace": current_workspace()}
        return redirect(authorization_url(cfg, state=state, code_challenge=challenge))
    except EmailConnectionError as exc:
        flash(str(exc), "error")
        return _profile_redirect()


@bp.get("/callback/<provider>")
@login_required
def oauth_callback(provider: str):
    saved = session.pop("email_oauth_state", None) or {}
    code_name = str(provider or "").strip().upper()
    if (
        not saved
        or saved.get("provider") != code_name
        or int(saved.get("user_id") or 0) != int(current_user.id)
        or not secrets.compare_digest(str(saved.get("state") or ""), str(request.args.get("state") or ""))
    ):
        flash("Email authorization session is invalid or expired. Start the connection again.", "error")
        return _profile_redirect()
    if request.args.get("error"):
        flash("Email authorization was cancelled or denied.", "error")
        return _profile_redirect(saved.get("workspace"))
    auth_code = str(request.args.get("code") or "").strip()
    if not auth_code:
        flash("Email provider did not return an authorization code.", "error")
        return _profile_redirect(saved.get("workspace"))
    try:
        cfg = provider_config(code_name, callback_uri=_callback_uri(code_name))
        token = exchange_authorization_code(cfg, code=auth_code, code_verifier=str(saved.get("verifier") or ""))
        identity = provider_identity(code_name, str(token["access_token"]))
        save_connection(user=current_user, cfg=cfg, identity=identity, token=token)
        flash(f"{cfg.label} mailbox connected successfully.", "success")
    except EmailConnectionError as exc:
        db.session.rollback()
        flash(str(exc), "error")
    except Exception:
        db.session.rollback()
        flash("Unable to complete email connection. No mailbox credentials were saved.", "error")
    return _profile_redirect(saved.get("workspace"))


@bp.post("/disconnect")
@login_required
def disconnect():
    try:
        removed = disconnect_connection(user=current_user)
        flash("Email connection disconnected." if removed else "No email connection was active.", "success")
    except Exception:
        db.session.rollback()
        flash("Unable to disconnect the email connection.", "error")
    return _profile_redirect()
