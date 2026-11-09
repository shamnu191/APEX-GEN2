from __future__ import annotations

# Legacy notification-type labels remain centralized here so existing Task and
# workflow notifications keep their familiar titles.  Phase 2 presentation is
# driven by presentation_type and never changes the underlying business status.
NOTIFICATION_PRESENTATION = {
    "TASK_ASSIGNMENT": {"label": "Task Assignment", "icon": "T", "tone": "info"},
    "TASK_REPLY": {"label": "Task Reply", "icon": "↩", "tone": "info"},
    "TASK_STATUS": {"label": "Task Status", "icon": "✓", "tone": "success"},
    "DELIVERY_REQUEST": {"label": "Delivery Request", "icon": "D", "tone": "warning"},
    "WAREHOUSE_RECEIVING": {"label": "Warehouse Receiving", "icon": "W", "tone": "warning"},
    "PROCUREMENT_ACTION": {"label": "Procurement Activity", "icon": "P", "tone": "info"},
    "OPERATIONS_ACTION": {"label": "Operations Activity", "icon": "O", "tone": "info"},
    "SYSTEM": {"label": "System", "icon": "i", "tone": "neutral"},
}

PRESENTATION_TYPE_PRESENTATION = {
    "ACTIVITY": {"label": "Activity", "icon": "i", "tone": "info"},
    "ACTION_REQUIRED": {"label": "Action Required", "icon": "!", "tone": "warning"},
    "WARNING": {"label": "Warning", "icon": "!", "tone": "danger"},
    "COMPLETED": {"label": "Completed", "icon": "✓", "tone": "success"},
}

DEFAULT_NOTIFICATION_PRESENTATION = {"label": "Notification", "icon": "i", "tone": "neutral"}


def notification_presentation(notification_type: str, presentation_type: str | None = None) -> dict[str, str]:
    if presentation_type:
        phase2 = PRESENTATION_TYPE_PRESENTATION.get(str(presentation_type).upper())
        if phase2:
            return phase2
    return NOTIFICATION_PRESENTATION.get(str(notification_type or "").upper(), DEFAULT_NOTIFICATION_PRESENTATION)
