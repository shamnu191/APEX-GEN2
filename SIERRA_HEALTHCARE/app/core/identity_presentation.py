"""Request-bound display labels; never change business identities or access."""
from flask import g, has_request_context, current_app
from hmac import digest

from SIERRA_HEALTHCARE.app.federation import WORKSPACE


def _readable(value):
    """Technical local actor labels are not names for the application chrome."""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if not value or value.isdecimal() or value.casefold().startswith("identity:"):
        return ""
    return value


def _principal(actor):
    if WORKSPACE != "life":
        return actor
    if (has_request_context()
            and getattr(g, "business_database", None) == "life"
            and getattr(g, "life_actor_id", None) == getattr(actor, "id", None)):
        return getattr(g, "shared_identity", None)
    return None


def display_name(actor, *, preferred=None):
    """Resolve a name using this actor's already authenticated request context.

    A local Sales display name retains its established priority when supplied.
    Life's central principal is the one bound by authenticated session
    introspection, never a browser-provided ID or another local actor.
    This helper performs no database queries, writes or remote requests.
    """
    if not getattr(actor, "is_authenticated", False):
        return ""
    chosen = _readable(preferred)
    if chosen:
        return chosen
    principal = _principal(actor)
    if principal is not None:
        for field in ("display_name", "username"):
            chosen = _readable(getattr(principal, field, None))
            if chosen:
                return chosen
    return _readable(getattr(actor, "username", None)) or "ERP User"


def login_presentation(actor):
    """Keep account identifiers, exact login username and display name distinct."""
    if not getattr(actor, "is_authenticated", False):
        return {"shared_login_id": "", "shared_login_name": "",
                "shared_login_display_name": ""}
    principal = _principal(actor)
    identity = principal if principal is not None else actor
    username = str(getattr(identity, "username", "") or "").strip()
    if principal is None and WORKSPACE == "life":
        username = _readable(username)
    # Local presentation key only. Never authorize with this digest.
    subject = str(getattr(identity, "id", "") or "")
    namespace = ""
    if has_request_context() and subject:
        key = current_app.secret_key
        if key:
            namespace = digest(key.encode() if isinstance(key, str) else key,
                f"apex153:{WORKSPACE}:{subject}:display-mode".encode(), "sha256").hex()[:32]
    return {
        "display_subject": namespace,
        "shared_login_id": subject,
        "shared_login_name": username or "ERP User",
        "shared_login_display_name": display_name(actor),
    }
