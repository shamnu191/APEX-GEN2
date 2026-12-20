"""Read only the active assignment of the authenticated workspace user."""
from sqlalchemy import func, select
from .notification_state import module


def _active(workspace, user):
    models = module('modules.tasks.models', workspace)
    task, assignment = models.Task, models.TaskAssignment
    # One permanent assignment per task/user pair (including prior cycles).
    scope = (assignment.user_id == int(user.id), assignment.removed_at.is_(None),
             task.status.in_(models.TASK_ACTION_REQUIRED_STATUSES))
    return task, assignment, scope


def summary(workspace, user):
    task, assignment, scope = _active(workspace, user)
    return (select(func.json_build_array(func.count(task.id), func.max(task.updated_at)))
            .select_from(assignment).join(task, task.id == assignment.task_id)
            .where(*scope).scalar_subquery())


def page(workspace, user, before):
    task, assignment, scope = _active(workspace, user)
    db = module('extensions', workspace).db
    url = module('core.workspaces', workspace).workspace_url_for
    statement = (select(task.id, task.title, task.task_ref, task.status, task.due_date,
                        assignment.assigned_by_user_id)
                 .select_from(assignment).join(task, task.id == assignment.task_id)
                 .where(*scope).order_by(task.id.desc()).limit(21))
    if before:
        if not before.isascii() or not before.isdecimal() or len(before)>19 or not 0<int(before)<2**63:
            raise ValueError('Choose a valid inbox position.')
        statement = statement.where(task.id < int(before))
    rows = db.session.execute(statement).all()
    people = module('modules.tasks.assignments', workspace).user_labels(
        row.assigned_by_user_id for row in rows[:20])
    names = {entry['id']:entry['display_name'] for entry in people}
    return dict(ok=True, workspace=workspace, user_id=str(user.id),
        next=str(rows[19].id) if len(rows)>20 else None,
        items=[dict(id=str(row.id), title=row.title, reference=row.task_ref,
                    status=row.status, due=row.due_date.isoformat() if row.due_date else None,
                    assigner=names.get(str(row.assigned_by_user_id), '—'),
                    url=url('tasks.task_details', task_id=row.id)) for row in rows[:20]])

