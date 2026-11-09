"""Delivery-workflow notification boundary using central services and savepoints.

A notification/email-queue failure must not undo a valid Warehouse revision.
In-app delivery is retried without email rendering, using the same event key,
recipients, permission checks and channel preferences. Failure is audited and
reported as a communication warning, never as an unsaved stock proposal.
"""
from flask import current_app, g, has_request_context
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.notifications import services as central
from SIERRA_HEALTHCARE.app.modules.notifications.events import event_definition


def warnings():
    return list(getattr(g, "delivery_communication_warnings", [])) if has_request_context() else []


def _emit(permission_event, values):
    # Flush BUSINESS changes outside the recovery boundary. A genuine stock or
    # constraint failure must propagate; it is not a notification failure.
    db.session.flush()
    emitter = central.emit_permission_event if permission_event else central.emit_event
    try:
        with db.session.begin_nested():
            return emitter(**values)
    except Exception:
        current_app.logger.exception("Delivery notification failed event=%s key=%s; business transaction is retained", values.get("event_code"), values.get("event_key"))
    delivered = 0
    try:
        with db.session.begin_nested():
            definition = event_definition(values["event_code"])
            fallback = {key: value for key, value in values.items() if key not in {"event_code", "title", "actor_user_id"}}
            fallback.update(notification_type=definition.notification_type,
                category=definition.category, presentation_type=definition.presentation_type,
                title=values.get("title") or definition.title, event_code=None)
            # Central channel preference logic still decides whether an in-app
            # notification is enabled. No duplicate events/emails are created.
            delivered = (central.notify_permission_users if permission_event else central.notify_user_ids)(**fallback)
    except Exception:
        current_app.logger.exception("Delivery in-app notification retry failed key=%s", values.get("event_key"))
    notice = "Response saved; a communication could not be queued. The event was logged for follow-up."
    if has_request_context():
        messages = getattr(g, "delivery_communication_warnings", [])
        if notice not in messages:
            messages.append(notice)
        g.delivery_communication_warnings = messages
    try:
        from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
        with db.session.begin_nested():
            add_audit_event(module="delivery_requests", action="delivery_communication_failed",
                summary="Stock/request transaction retained after notification queue failure.",
                entity_type=values.get("source_type", "DELIVERY_REQUEST"), entity_id=values.get("source_id"),
                reference=values.get("reference"), metadata={"event_code": values.get("event_code"),
                    "event_key": values.get("event_key"), "in_app_retry_count": delivered, "retry_required": True})
    except Exception:
        current_app.logger.exception("Could not add communication failure audit; see application log")
    return delivered


def emit_event(**values):
    return _emit(False, values)


def emit_permission_event(**values):
    return _emit(True, values)
