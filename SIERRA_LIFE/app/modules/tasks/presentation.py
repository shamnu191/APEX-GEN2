from __future__ import annotations


TASK_STATUS_PRESENTATION = {
    "OPEN": {"label": "Open", "css_class": "task-status-open"},
    "IN_PROGRESS": {"label": "In Progress", "css_class": "task-status-in-progress"},
    "RESOLVED": {"label": "Resolved", "css_class": "task-status-resolved"},
    "CLOSED": {"label": "Closed", "css_class": "task-status-closed"},
    "CANCELLED": {"label": "Cancelled", "css_class": "task-status-cancelled"},
}


def task_status_presentation(value: object) -> dict[str, str]:
    code = str(value or "").strip().upper()
    return TASK_STATUS_PRESENTATION.get(
        code,
        {"label": code.replace("_", " ").title() or "Unknown", "css_class": "task-status-closed"},
    )


def task_status_class(value: object) -> str:
    return task_status_presentation(value)["css_class"]


def task_status_label(value: object) -> str:
    return task_status_presentation(value)["label"]


def task_status_from_event_key(value: object) -> str | None:
    parts = str(value or "").split(":")
    try:
        index = parts.index("status")
    except ValueError:
        return None
    code = parts[index + 1].strip().upper() if index + 1 < len(parts) else ""
    return code if code in TASK_STATUS_PRESENTATION else None
