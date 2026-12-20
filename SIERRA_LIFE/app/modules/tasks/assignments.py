"""Canonical relational Task membership and bounded, batched presentation.

The legacy tasks.assigned_to_user_id is a database-maintained compatibility
projection. It is deliberately never consulted for authorization or counts.
"""
from __future__ import annotations

from sqlalchemy import select, func

from SIERRA_LIFE.app.core.models import SalesProfile, User
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.tasks.models import Task, TaskAssignment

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
    statement = select(User.id, User.username, func.coalesce(User.display_name_snapshot, SalesProfile.display_name).label("display_name"))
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
        TaskAssignment.task_id, User.id, User.username, func.coalesce(User.display_name_snapshot, SalesProfile.display_name).label("display_name"),
    ).join(User, User.id == TaskAssignment.user_id)
      .outerjoin(SalesProfile, SalesProfile.user_id == User.id)
      .where(TaskAssignment.task_id.in_(ids), TaskAssignment.removed_at.is_(None))
      .order_by(TaskAssignment.task_id.asc(), User.username.asc(), User.id.asc()))
    for row in rows:
        result[row.task_id].append({"id": str(row.id), "username": row.username,
                                   "display_name": row.display_name or row.username})
    return result


def eligible_ids(users):
    # Life actor IDs are independent of the shared login IDs. Resolve a
    # bounded set in one signed request and verify the local grant revision.
    from SIERRA_LIFE.app.independent.models import LifeIdentity
    from SIERRA_LIFE.app.core.access_models import UserWorkspaceAccessState, UserSubmoduleGrant
    from SIERRA_LIFE.app.federation.identity import remote_identities
    from apex_runtime.identity_binding import require_binding, IdentityConflict
    from apex_runtime.user_access import _local_entitled

    actors = {u.id: u for u in users}
    if not actors:
        return set()
    links = list(db.session.scalars(select(LifeIdentity).where(LifeIdentity.user_id.in_(actors))))
    if not links:
        return set()
    principals = remote_identities([row.healthcare_identity_id for row in links])
    by_user = {}
    for row in links:
        principal = principals.get(row.healthcare_identity_id)
        if not principal or not principal.is_active or principal.access_status != 'ACTIVE':
            continue
        try:
            require_binding(row, actors[row.user_id], principal)
        except IdentityConflict:
            continue
        by_user[row.user_id] = principal
    states = {s.user_id: s for s in db.session.scalars(select(UserWorkspaceAccessState).where(
        UserWorkspaceAccessState.workspace == 'life', UserWorkspaceAccessState.user_id.in_(by_user)))}
    grants = {uid: {} for uid in by_user}
    for grant in db.session.scalars(select(UserSubmoduleGrant).where(UserSubmoduleGrant.user_id.in_(by_user))):
        uid = grant.user_id
        legacy = bool(getattr(by_user[uid], 'life_legacy_entitled', False))
        snapshot = (states[uid].remote_snapshot or {}) if uid in states else {}
        allowed = legacy and snapshot.get('legacy_identity_entitled', legacy)
        grants[uid][grant.definition.key] = dict(mode=grant.mode,
            legacy_capabilities=grant.legacy_capabilities if allowed else {})
    return {uid for uid,p in by_user.items() if p.is_admin or (
        p.life_access and p.life_access_status == 'READY' and
        int(p.life_access_revision) == (states[uid].revision if uid in states else 0) and
        _local_entitled(actors[uid], grants[uid], principal=p))}
