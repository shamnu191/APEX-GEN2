from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import lazyload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.notifications.services import create_notification, emit_event
from SIERRA_HEALTHCARE.app.modules.tasks.assignments import (
    MAX_TASK_ASSIGNEES, TaskValidationError, active_assignee_ids, eligible_ids,
    assigned_task_predicate, normalize_assignee_ids,
)
from SIERRA_HEALTHCARE.app.modules.tasks.models import (
    TASK_CANCELLED, TASK_CLOSED, TASK_OPEN, TASK_RESOLVED,
    TASK_PRIORITIES, TASK_STATUSES, Task, TaskAssignment, TaskMessage,
)


def _clean_text(value, label: str, *, max_length: int, required: bool = True) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise TaskValidationError(f"{label} is required.")
    if len(text) > max_length:
        raise TaskValidationError(f"{label} must be {max_length:,} characters or fewer.")
    return text


def _eligible_users(user_ids, *, retained_ids=()) -> dict[int, User]:
    # One query/lock for the whole submitted set. SHARE prevents an eligibility
    # update from racing successful assignment validation before this commit.
    users = {user.id: user for user in db.session.execute(
        select(User).where(User.id.in_(user_ids)).order_by(User.id)
        .execution_options(populate_existing=True)
        .with_for_update(read=True, of=User)
    ).scalars()}
    retained = set(retained_ids)
    if len(users) != len(user_ids) or any(
        uid not in retained and (not user.is_active or user.access_status != "ACTIVE")
        for uid, user in users.items()
    ):
        raise TaskValidationError("Select active ERP Users. Missing, blocked or inactive users cannot be newly assigned.")
    additions = [user for uid, user in users.items() if uid not in retained]
    if additions and len(eligible_ids(additions)) != len(additions):
        raise TaskValidationError("Select users with current access to this workspace.")
    return users


def _locked_current_task(task: Task) -> Task:
    # Service callers receive the same concurrency protection as HTTP routes.
    # Do not carry a previously cached assignment version across this lock.
    return db.session.execute(select(Task).where(Task.id == task.id)
        .options(lazyload(Task.created_by), lazyload(Task.assigned_to))
        .execution_options(populate_existing=True).with_for_update(of=Task)).scalar_one()


def can_team_view(user) -> bool:
    return bool(getattr(user, "is_admin", False) or module_permissions(user, "tasks_team").view)


def can_team_edit(user) -> bool:
    return bool(getattr(user, "is_admin", False) or module_permissions(user, "tasks_team").edit)


def can_access_task(user, task: Task) -> bool:
    if can_team_view(user) or int(task.created_by_user_id) == int(user.id):
        return True
    return bool(db.session.execute(select(assigned_task_predicate(user.id, task_id=task.id))).scalar_one())


def can_manage_task(user, task: Task) -> bool:
    return int(task.created_by_user_id) == int(user.id) or can_team_edit(user)


def can_reassign_task(user, task: Task) -> bool:
    if can_manage_task(user, task):
        return True
    return bool(db.session.scalar(select(assigned_task_predicate(user.id, task_id=task.id))))


def create_task(*, actor, title, description, assigned_to_user_id=None,
                assigned_to_user_ids=None, priority="NORMAL", due_date=None, creation_token: str) -> Task:
    token = _clean_text(creation_token, "Task submission token", max_length=64)
    existing = db.session.execute(select(Task).where(Task.creation_token == token)).scalar_one_or_none()
    if existing is not None:
        if int(existing.created_by_user_id) != int(actor.id):
            raise TaskValidationError("This Task submission token is invalid.")
        return existing
    if assigned_to_user_ids is not None and assigned_to_user_id not in (None, ""):
        raise TaskValidationError("Submit one reviewed assignee list.")
    ids = normalize_assignee_ids(assigned_to_user_ids if assigned_to_user_ids is not None else assigned_to_user_id)
    _eligible_users(ids)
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
        status=TASK_OPEN, created_by_user_id=int(actor.id), assigned_to_user_id=ids[0], due_date=parsed_due,
        assignment_version=1,
    )
    db.session.add(task)
    db.session.flush()  # PostgreSQL seeds the first legacy-compatible assignment.
    now = task.created_at
    db.session.add_all(TaskAssignment(task_id=task.id, user_id=uid,
        assigned_by_user_id=int(actor.id), assigned_at=now) for uid in ids[1:])
    db.session.flush()
    add_audit_event(
        module="tasks", action="task_created", summary=f"Task {task.task_ref} created and assigned to {len(ids)} user(s).",
        entity_type="task", entity_id=task.id, reference=task.task_ref, actor_id=int(actor.id),
        metadata={"assigned_to_user_id": ids[0], "assigned_to_user_ids": ids, "assignment_version": 1,
                  "priority": task.priority, "due_date": parsed_due.isoformat() if parsed_due else None},
    )
    recipients = set(ids) - {int(actor.id)}
    if recipients:
        emit_event(
            event_code="TASK_CREATED", user_ids=tuple(sorted(recipients)), message=f"{task.task_ref} — {task.title}",
            source_type="TASK", source_id=task.id, target_action="TASK_DETAIL",
            task_id=task.id, reference=task.task_ref, event_key=f"task:{task.id}:assignment:initial",
            actor_user_id=int(actor.id),
        )
    return task


def add_task_message(*, task: Task, actor, message_text, client_token: str) -> TaskMessage:
    task = _locked_current_task(task)
    if not can_reassign_task(actor, task):
        raise TaskValidationError("You are not authorized to reply to this Task.")
    token = _clean_text(client_token, "Reply token", max_length=64)
    existing = db.session.execute(select(TaskMessage).where(TaskMessage.client_token == token)).scalar_one_or_none()
    if existing is not None:
        if int(existing.task_id) != int(task.id) or int(existing.sender_user_id) != int(actor.id):
            raise TaskValidationError("This reply token is invalid.")
        return existing
    if task.status in {TASK_CLOSED, TASK_CANCELLED}:
        raise TaskValidationError("Reopen this task before replying.")
    text = _clean_text(message_text, "Reply", max_length=10000)
    message = TaskMessage(task_id=task.id, sender_user_id=int(actor.id), client_token=token, message_text=text)
    db.session.add(message)
    task.updated_at = utcnow()
    db.session.flush()
    recipients = (active_assignee_ids(task.id) | {int(task.created_by_user_id)}) - {int(actor.id)}
    add_audit_event(module="tasks", action="task_reply", summary=f"Reply added to {task.task_ref}.",
        entity_type="task", entity_id=task.id, reference=task.task_ref, actor_id=int(actor.id),
        metadata={"message_id": message.id})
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
    task = _locked_current_task(task)
    status = str(new_status or "").strip().upper()
    if status not in TASK_STATUSES:
        raise TaskValidationError("Task status is invalid.")
    if not can_reassign_task(actor, task):
        raise TaskValidationError("You are not authorized to update this Task.")
    if task.status in {TASK_CLOSED, TASK_CANCELLED}:
        if int(task.created_by_user_id) != int(actor.id) or status not in {TASK_OPEN, TASK_RESOLVED}:
            raise TaskValidationError("Only the requester can reopen or resolve a closed or cancelled task.")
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
    for user_id in sorted((active_assignee_ids(task.id) | {int(task.created_by_user_id)}) - {int(actor.id)}):
        create_notification(
            recipient_user_id=user_id, notification_type="TASK_STATUS",
            title=("Task Completed" if email_event == "TASK_COMPLETED" else ("Task Cancelled" if email_event == "TASK_CANCELLED" else "Task Status Updated")),
            message=f"{task.task_ref} is now {status.replace('_', ' ').title()}.", source_type="TASK", source_id=task.id,
            target_action="TASK_DETAIL", task_id=task.id, reference=task.task_ref,
            event_key=f"task:{task.id}:status:{status}:{int(now.timestamp() * 1000000)}",
            event_code=email_event, actor_user_id=int(actor.id),
        )
    return task


def reassign_task(*, task: Task, actor, new_user_id=None, new_user_ids=None,
                  assignment_mode=None, assignment_version=None, reason) -> Task:
    task = _locked_current_task(task)
    if not can_reassign_task(actor, task):
        raise TaskValidationError("You are not authorized to reassign this Task.")
    if task.status in {TASK_CLOSED, TASK_CANCELLED}:
        raise TaskValidationError("Closed or Cancelled Tasks cannot be reassigned.")
    reason_text = _clean_text(reason, "Reassignment Reason", max_length=1000)
    current = active_assignee_ids(task.id)
    legacy = new_user_ids is None and assignment_mode is None
    if legacy:
        # Older single-user forms remain supported for single-assignee Tasks.
        # They cannot silently replace an unseen shared assignment set.
        if len(current) != 1:
            raise TaskValidationError("This Task has multiple assignees. Reload and use Add, Remove or Replace Assigned Users.")
        mode = "REPLACE"
        ids = normalize_assignee_ids(new_user_id)
        # An old form has no snapshot token. It is safe only before any
        # assignment change since migration/creation. A second old concurrent
        # submission must reload instead of overwriting the first one.
        if assignment_version in (None, ""):
            assignment_version = 1
    else:
        if new_user_id not in (None, ""):
            raise TaskValidationError("Submit one reviewed assignee list.")
        mode = str(assignment_mode or "").strip().upper()
        if mode not in {"ADD", "REMOVE", "REPLACE"}:
            raise TaskValidationError("Choose Add Users, Remove Users or Replace Assigned Users.")
        ids = normalize_assignee_ids(new_user_ids)
    version_text = str(assignment_version).strip()
    if not version_text.isascii() or not version_text.isdecimal() or len(version_text) > 19:
        raise TaskValidationError("Reload the Task before changing its assignments.")
    if int(version_text) != task.assignment_version:
        raise TaskValidationError("Task assignments changed after this page was opened. Reload and review the current assignees before saving.")
    requested = set(ids)
    if mode == "REMOVE":
        if not requested.issubset(current):
            raise TaskValidationError("Remove only users currently assigned to this Task.")
        desired = current - requested
        _eligible_users(ids, retained_ids=current)
    else:
        _eligible_users(ids, retained_ids=current)
        desired = current | requested if mode == "ADD" else requested
    if not can_manage_task(actor, task):
        # An assignee can hand off their own responsibility only. Preserve
        # colleagues even when an older client sends just a replacement ID.
        if mode == "REMOVE" and requested != {int(actor.id)}:
            raise TaskValidationError("Only a requester or supervisor can remove another assignee.")
        if mode == "REPLACE":
            desired |= current - {int(actor.id)}
    if not desired:
        raise TaskValidationError("A Task must retain at least one assigned user.")
    if len(desired) > MAX_TASK_ASSIGNEES:
        raise TaskValidationError(f"A Task supports up to {MAX_TASK_ASSIGNEES} assigned users.")
    added, removed = desired - current, current - desired
    if not added and not removed:
        return task
    now = utcnow()
    # Select only touched relationships, not the Task's complete removal history.
    rows = {row.user_id: row for row in db.session.execute(select(TaskAssignment).where(
        TaskAssignment.task_id == task.id, TaskAssignment.user_id.in_(sorted(added | removed)),
    ).execution_options(populate_existing=True)).scalars()}
    # The normalized table retains one projection per task/user. Persist
    # complete immutable cycle evidence before updating an existing row.
    prior_cycles = [
        {"id": row.id, "user_id": row.user_id, "assigned_by": row.assigned_by_user_id,
         "assigned_at": row.assigned_at.isoformat(), "removed_by": row.removed_by_user_id,
         "removed_at": row.removed_at.isoformat()}
        for row in rows.values() if row.user_id in added and row.removed_at is not None
    ]
    for uid in sorted(added):
        row = rows.get(uid)
        if row is None:
            db.session.add(TaskAssignment(task_id=task.id, user_id=uid,
                assigned_by_user_id=int(actor.id), assigned_at=now))
        else:
            row.assigned_by_user_id = int(actor.id); row.assigned_at = now
            row.removed_by_user_id = None; row.removed_at = None
    # Add first: no intermediate empty set or invalid compatibility projection.
    db.session.flush()
    for uid in sorted(removed):
        rows[uid].removed_by_user_id = int(actor.id); rows[uid].removed_at = now
    task.assignment_version += 1
    task.updated_at = now
    db.session.flush()
    db.session.expire(task, ["assigned_to_user_id", "assigned_to", "assignments"])
    add_audit_event(
        module="tasks", action="task_reassigned", summary=f"Task {task.task_ref} assignments updated: {len(added)} added, {len(removed)} removed.",
        entity_type="task", entity_id=task.id, reference=task.task_ref, actor_id=int(actor.id),
        metadata={"assignment_mode": mode, "prior_cycles": prior_cycles, "changed_at": now.isoformat(), "old_assigned_to_user_ids": sorted(current),
                  "new_assigned_to_user_ids": sorted(desired), "added_user_ids": sorted(added),
                  "removed_user_ids": sorted(removed), "assignment_version": task.assignment_version,
                  "old_assigned_to_user_id": min(current), "new_assigned_to_user_id": min(desired), "reason": reason_text},
    )
    recipients = added - {int(actor.id)}
    if recipients:
        emit_event(
            event_code="TASK_REASSIGNED", user_ids=tuple(sorted(recipients)), title="Task Assigned to You",
            message=f"{task.task_ref} — {task.title}. Reason: {reason_text}", source_type="TASK", source_id=task.id,
            target_action="TASK_DETAIL", task_id=task.id, reference=task.task_ref,
            event_key=f"task:{task.id}:assignments:{task.assignment_version}", actor_user_id=int(actor.id),
        )
    return task
