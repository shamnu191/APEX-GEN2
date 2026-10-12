from __future__ import annotations

from datetime import date

from sqlalchemy import or_, select

from app.core.audit import add_audit_event
from app.core.models import User
from app.core.references import next_reference
from app.core.security import module_permissions
from app.core.timezone import utcnow
from app.extensions import db
from app.modules.notifications.services import create_notification, emit_event
from app.modules.tasks.models import (
    TASK_CANCELLED, TASK_CLOSED, TASK_IN_PROGRESS, TASK_OPEN, TASK_RESOLVED,
    TASK_PRIORITIES, TASK_STATUSES, Task, TaskMessage,
)


class TaskValidationError(ValueError):
    pass


def _clean_text(value, label: str, *, max_length: int, required: bool = True) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise TaskValidationError(f"{label} is required.")
    if len(text) > max_length:
        raise TaskValidationError(f"{label} must be {max_length:,} characters or fewer.")
    return text


def _active_user(user_id) -> User:
    try:
        value = int(user_id)
    except (TypeError, ValueError):
        raise TaskValidationError("Select an active ERP User.") from None
    user = db.session.execute(
        select(User).where(User.id == value, User.is_active.is_(True), User.access_status == "ACTIVE")
    ).scalar_one_or_none()
    if user is None:
        raise TaskValidationError("Select an active ERP User.")
    return user


def can_team_view(user) -> bool:
    return bool(getattr(user, "is_admin", False) or module_permissions(user, "tasks_team").view)


def can_team_edit(user) -> bool:
    return bool(getattr(user, "is_admin", False) or module_permissions(user, "tasks_team").edit)


def can_access_task(user, task: Task) -> bool:
    if can_team_view(user):
        return True
    uid = int(user.id)
    return uid in {int(task.created_by_user_id), int(task.assigned_to_user_id)}


def can_reassign_task(user, task: Task) -> bool:
    return bool(can_team_edit(user) or int(task.created_by_user_id) == int(user.id))


def create_task(*, actor, title, description, assigned_to_user_id, priority="NORMAL", due_date=None, creation_token: str) -> Task:
    token = _clean_text(creation_token, "Task submission token", max_length=64)
    existing = db.session.execute(select(Task).where(Task.creation_token == token)).scalar_one_or_none()
    if existing is not None:
        if int(existing.created_by_user_id) != int(actor.id):
            raise TaskValidationError("This Task submission token is invalid.")
        return existing
    assignee = _active_user(assigned_to_user_id)
    clean_title = _clean_text(title, "Task Title", max_length=255)
    clean_description = _clean_text(description, "Description / Message", max_length=10000)
    clean_priority = str(priority or "NORMAL").strip().upper()
    if clean_priority not in TASK_PRIORITIES:
        raise TaskValidationError("Priority is invalid.")
    parsed_due = None
    if due_date:
        if isinstance(due_date, date):
            parsed_due = due_date
        else:
            try:
                parsed_due = date.fromisoformat(str(due_date).strip())
            except ValueError:
                raise TaskValidationError("Due Date must be a valid date.") from None
    task = Task(
        task_ref=next_reference("TSK", date_format="%y%m%d"), creation_token=token,
        title=clean_title, description=clean_description, priority=clean_priority,
        status=TASK_OPEN, created_by_user_id=int(actor.id), assigned_to_user_id=int(assignee.id), due_date=parsed_due,
    )
    db.session.add(task)
    db.session.flush()
    add_audit_event(
        module="tasks", action="task_created", summary=f"Task {task.task_ref} created and assigned to {assignee.username}.",
        entity_type="task", entity_id=task.id, reference=task.task_ref, actor_id=int(actor.id),
        metadata={"assigned_to_user_id": int(assignee.id), "priority": task.priority, "due_date": parsed_due.isoformat() if parsed_due else None},
    )
    if int(assignee.id) != int(actor.id):
        emit_event(
            event_code="TASK_CREATED", user_ids=(int(assignee.id),), message=f"{task.task_ref} — {task.title}",
            source_type="TASK", source_id=task.id, target_action="TASK_DETAIL",
            task_id=task.id, reference=task.task_ref, event_key=f"task:{task.id}:assignment:initial",
            actor_user_id=int(actor.id),
        )
    return task


def add_task_message(*, task: Task, actor, message_text, client_token: str) -> TaskMessage:
    if not can_access_task(actor, task):
        raise TaskValidationError("You are not authorized to reply to this Task.")
    token = _clean_text(client_token, "Reply token", max_length=64)
    existing = db.session.execute(select(TaskMessage).where(TaskMessage.client_token == token)).scalar_one_or_none()
    if existing is not None:
        if int(existing.task_id) != int(task.id) or int(existing.sender_user_id) != int(actor.id):
            raise TaskValidationError("This reply token is invalid.")
        return existing
    text = _clean_text(message_text, "Reply", max_length=10000)
    message = TaskMessage(task_id=task.id, sender_user_id=int(actor.id), client_token=token, message_text=text)
    db.session.add(message)
    task.updated_at = utcnow()
    db.session.flush()
    recipients = {int(task.created_by_user_id), int(task.assigned_to_user_id)} - {int(actor.id)}
    if can_team_view(actor) and int(actor.id) not in {int(task.created_by_user_id), int(task.assigned_to_user_id)}:
        recipients = {int(task.created_by_user_id), int(task.assigned_to_user_id)}
    preview = " ".join(text.split())[:180]
    if recipients:
        emit_event(
            event_code="TASK_REPLY", user_ids=tuple(sorted(recipients)),
            message=f"{actor.username} replied to {task.task_ref}: {preview}", source_type="TASK", source_id=task.id,
            target_action="TASK_DETAIL", task_id=task.id, task_message_id=message.id, reference=task.task_ref,
            event_key=f"task-message:{message.id}", actor_user_id=int(actor.id),
        )
    return message


def change_task_status(*, task: Task, actor, new_status: str) -> Task:
    status = str(new_status or "").strip().upper()
    if status not in TASK_STATUSES:
        raise TaskValidationError("Task status is invalid.")
    if not can_access_task(actor, task):
        raise TaskValidationError("You are not authorized to update this Task.")
    if task.status in {TASK_CLOSED, TASK_CANCELLED}:
        raise TaskValidationError("Closed or Cancelled Tasks are read-only.")
    if status in {TASK_CLOSED, TASK_CANCELLED} and not (can_team_edit(actor) or int(task.created_by_user_id) == int(actor.id)):
        raise TaskValidationError("Only the Task creator or an authorized Task supervisor may close/cancel this Task.")
    if status == task.status:
        return task
    old = task.status
    now = utcnow()
    task.status = status
    task.updated_at = now
    task.resolved_at = now if status == TASK_RESOLVED else task.resolved_at
    task.closed_at = now if status == TASK_CLOSED else task.closed_at
    task.cancelled_at = now if status == TASK_CANCELLED else task.cancelled_at
    db.session.flush()
    add_audit_event(
        module="tasks", action="task_status_changed", summary=f"Task {task.task_ref} changed from {old} to {status}.",
        entity_type="task", entity_id=task.id, reference=task.task_ref, actor_id=int(actor.id),
        metadata={"old_status": old, "new_status": status},
    )
    email_event = "TASK_COMPLETED" if status in {TASK_RESOLVED, TASK_CLOSED} else ("TASK_CANCELLED" if status == TASK_CANCELLED else None)
    for user_id in sorted({int(task.created_by_user_id), int(task.assigned_to_user_id)} - {int(actor.id)}):
        create_notification(
            recipient_user_id=user_id, notification_type="TASK_STATUS",
            title=("Task Completed" if email_event == "TASK_COMPLETED" else ("Task Cancelled" if email_event == "TASK_CANCELLED" else "Task Status Updated")),
            message=f"{task.task_ref} is now {status.replace('_', ' ').title()}.", source_type="TASK", source_id=task.id,
            target_action="TASK_DETAIL", task_id=task.id, reference=task.task_ref,
            event_key=f"task:{task.id}:status:{status}:{int(now.timestamp() * 1000000)}",
            event_code=email_event, actor_user_id=int(actor.id),
        )
    return task


def reassign_task(*, task: Task, actor, new_user_id, reason) -> Task:
    if not can_reassign_task(actor, task):
        raise TaskValidationError("You are not authorized to reassign this Task.")
    if task.status in {TASK_CLOSED, TASK_CANCELLED}:
        raise TaskValidationError("Closed or Cancelled Tasks cannot be reassigned.")
    assignee = _active_user(new_user_id)
    reason_text = _clean_text(reason, "Reassignment Reason", max_length=1000)
    old_user_id = int(task.assigned_to_user_id)
    old_assignee = db.session.get(User, old_user_id)
    if old_user_id == int(assignee.id):
        raise TaskValidationError("Select a different assignee.")
    now = utcnow()
    task.assigned_to_user_id = int(assignee.id)
    task.updated_at = now
    db.session.flush()
    add_audit_event(
        module="tasks", action="task_reassigned", summary=f"Task {task.task_ref} reassigned to {assignee.username}.",
        entity_type="task", entity_id=task.id, reference=task.task_ref, actor_id=int(actor.id),
        metadata={"old_assigned_to_user_id": old_user_id, "new_assigned_to_user_id": int(assignee.id), "reason": reason_text},
    )
    if int(assignee.id) != int(actor.id):
        emit_event(
            event_code="TASK_REASSIGNED", user_ids=(int(assignee.id),), title="Task Reassigned to You",
            message=f"{task.task_ref} — {task.title}. Previous assignee: {getattr(old_assignee, 'username', '—')}. Reason: {reason_text}", source_type="TASK", source_id=task.id,
            target_action="TASK_DETAIL", task_id=task.id, reference=task.task_ref,
            event_key=f"task:{task.id}:reassign:{int(now.timestamp() * 1000000)}", actor_user_id=int(actor.id),
        )
    return task
