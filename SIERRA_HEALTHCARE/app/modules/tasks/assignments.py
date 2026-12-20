"""Canonical relational Task membership and bounded, batched presentation.

The legacy tasks.assigned_to_user_id is a database-maintained compatibility
projection. It is deliberately never consulted for authorization or counts.
"""
from __future__ import annotations

from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.models import SalesProfile, User
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.tasks.models import Task, TaskAssignment

MAX_TASK_ASSIGNEES = 100
MAX_BIGINT = 9223372036854775807


class TaskValidationError(ValueError):
    pass


def normalize_assignee_ids(values) -> list[int]:
    if values is None:
        values = []
    if isinstance(values, (str, int)):
        values = [values]
    result = set()
    for value in values:
        text = str(value).strip()
        if not text:
            continue
        if not text.isascii() or not text.isdecimal() or len(text) > 19:
            raise TaskValidationError("Select a valid ERP User from the search results.")
        user_id = int(text)
        if not 0 < user_id <= MAX_BIGINT:
            raise TaskValidationError("Select a valid ERP User from the search results.")
        if user_id in result:
            raise TaskValidationError("Each user may appear only once.")
        result.add(user_id)
        if len(result) > MAX_TASK_ASSIGNEES:
            raise TaskValidationError(f"A Task supports up to {MAX_TASK_ASSIGNEES} assigned users.")
    if not result:
        raise TaskValidationError("Select at least one ERP User.")
    return sorted(result)


def assigned_task_predicate(user_id, *, task_id=Task.id):
    """Correlated EXISTS preserves one canonical Task row in every list/count."""
    return select(TaskAssignment.id).where(
        TaskAssignment.task_id == task_id,
        TaskAssignment.user_id == int(user_id),
        TaskAssignment.removed_at.is_(None),
    ).exists()


def active_assignee_ids(task_id: int) -> set[int]:
    return set(db.session.execute(select(TaskAssignment.user_id).where(
        TaskAssignment.task_id == int(task_id), TaskAssignment.removed_at.is_(None),
    )).scalars())


def user_labels(user_ids, *, active_only=False) -> list[dict]:
    """Only already-selected IDs; no full User Master enumeration or secrets."""
    ids = sorted({int(value) for value in user_ids})
    if not ids:
        return []
    statement = select(User.id, User.username, SalesProfile.display_name)
    statement = (statement
        .outerjoin(SalesProfile, SalesProfile.user_id == User.id)
        .where(User.id.in_(ids)).order_by(User.username.asc(), User.id.asc()))
    if active_only:
        statement = statement.where(User.is_active.is_(True), User.access_status == "ACTIVE")
    rows = db.session.execute(statement)
    return [{"id": str(row.id), "username": row.username,
             "display_name": row.display_name or row.username} for row in rows]


def task_assignees_by_task(task_ids) -> dict[int, list[dict]]:
    """One query for the current page, including retained inactive assignees."""
    ids = sorted({int(value) for value in task_ids})
    result = {value: [] for value in ids}
    if not ids:
        return result
    rows = db.session.execute(select(
        TaskAssignment.task_id, User.id, User.username, SalesProfile.display_name,
    ).join(User, User.id == TaskAssignment.user_id)
      .outerjoin(SalesProfile, SalesProfile.user_id == User.id)
      .where(TaskAssignment.task_id.in_(ids), TaskAssignment.removed_at.is_(None))
      .order_by(TaskAssignment.task_id.asc(), User.username.asc(), User.id.asc()))
    for row in rows:
        result[row.task_id].append({"id": str(row.id), "username": row.username,
                                   "display_name": row.display_name or row.username})
    return result


def eligible_ids(users):
    from apex_runtime.user_access import central_access_states
    states = central_access_states(users)
    return {uid for uid, state in states.items() if state['healthcare']}
