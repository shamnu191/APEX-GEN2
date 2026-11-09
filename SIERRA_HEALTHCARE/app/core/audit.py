from __future__ import annotations

from flask import g, has_request_context, request
from flask_login import current_user

from SIERRA_HEALTHCARE.app.core.models import AuditEvent
from SIERRA_HEALTHCARE.app.extensions import db


def add_audit_event(
    *,
    module: str,
    action: str,
    summary: str,
    entity_type: str | None = None,
    entity_id: int | None = None,
    reference: str | None = None,
    metadata: dict | None = None,
    actor_id: int | None = None,
) -> AuditEvent:
    if actor_id is None and has_request_context() and getattr(current_user, "is_authenticated", False):
        actor_id = current_user.id

    # The workspace boundary validates this request context before an action.
    # Annotate new history only; never infer it from a client header, rewrite
    # historical rows, mutate the caller's dictionary or create switch events.
    event_metadata = dict(metadata) if metadata is not None else None
    workspace = getattr(g, "workspace", None) if has_request_context() else None
    if workspace in {"healthcare", "life"}:
        event_metadata = event_metadata or {}
        event_metadata.setdefault("workspace", workspace)

    event = AuditEvent(
        actor_id=actor_id,
        module=module,
        action=action,
        summary=summary,
        entity_type=entity_type,
        entity_id=entity_id,
        reference=reference,
        event_metadata=event_metadata,
        request_id=request.headers.get("X-Request-ID") if has_request_context() else None,
        remote_addr=request.headers.get("X-Forwarded-For", request.remote_addr)[:64] if has_request_context() and (request.headers.get("X-Forwarded-For") or request.remote_addr) else None,
        user_agent=request.user_agent.string[:256] if has_request_context() and request.user_agent else None,
    )
    db.session.add(event)
    return event
