from __future__ import annotations

import secrets

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased, joinedload, lazyload

from SIERRA_HEALTHCARE.app.core.models import AuditEvent, SalesProfile, User
from SIERRA_HEALTHCARE.app.core.workspaces import workspace_url_for as url_for
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.workflow_actionability import ACTION_REQUIRED, action_first_order, action_required_predicate
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.tasks.models import Task, TaskAssignment, TaskMessage, TASK_ACTION_REQUIRED_STATUSES, TASK_PRIORITIES, TASK_STATUSES
from SIERRA_HEALTHCARE.app.modules.tasks.assignments import (
    MAX_TASK_ASSIGNEES, assigned_task_predicate, normalize_assignee_ids,
    task_assignees_by_task, user_labels,
)
from SIERRA_HEALTHCARE.app.modules.tasks.services import (
    TaskValidationError, add_task_message, can_access_task, can_reassign_task, can_team_view,
    change_task_status, create_task, reassign_task,
)

bp = Blueprint("tasks", __name__, url_prefix="/tasks", template_folder="templates")


def _locked_task(task_id: int) -> Task | None:
    """Lock only the canonical tasks row.

    Task.created_by / Task.assigned_to are joined-eager by default.  PostgreSQL
    rejects an unrestricted FOR UPDATE when those relationships expand the
    SELECT into LEFT OUTER JOINs.  Suppress them for write locks and explicitly
    lock the tasks table only.
    """
    stmt = (
        select(Task)
        .where(Task.id == int(task_id))
        .options(lazyload(Task.created_by), lazyload(Task.assigned_to))
        .execution_options(populate_existing=True)
        .with_for_update(of=Task)
    )
    return db.session.execute(stmt).scalar_one_or_none()


def _log_task_action_exception(action: str, task_id: int) -> None:
    safe_fields = sorted(key for key in request.form.keys() if key not in {"csrf_token"})
    current_app.logger.exception(
        "Task %s failed | endpoint=%s method=%s actor_user_id=%s task_id=%s fields=%s",
        action, request.endpoint, request.method, getattr(current_user, "id", None), int(task_id), safe_fields,
    )


def _task_stmt_for_user(tab: str):
    stmt = select(Task).options(joinedload(Task.created_by), lazyload(Task.assigned_to))
    uid = int(current_user.id)
    if tab == "team":
        if not can_team_view(current_user):
            abort(403)
    elif tab == "created":
        stmt = stmt.where(Task.created_by_user_id == uid)
    else:
        tab = "mine"
        stmt = stmt.where(assigned_task_predicate(uid))
    return stmt, tab



def _filtered_list_tasks(args):
    from werkzeug.datastructures import MultiDict
    args = MultiDict(args)
    tab = str(args.get("tab") or "mine").strip().lower()
    stmt, tab = _task_stmt_for_user(tab)
    q = str(args.get("q") or "").strip()
    status = str(args.get("status") or "").strip().upper()
    priority = str(args.get("priority") or "").strip().upper()
    assigned_to = str(args.get("assigned_to") or "").strip()
    assigned_by = str(args.get("assigned_by") or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Task.task_ref.ilike(pattern), Task.title.ilike(pattern), Task.description.ilike(pattern)))
    if status == ACTION_REQUIRED:
        stmt = stmt.where(action_required_predicate("tasks", Task.status))
    elif status in TASK_STATUSES:
        stmt = stmt.where(Task.status == status)
    else:
        status = ""
    if priority in TASK_PRIORITIES:
        stmt = stmt.where(Task.priority == priority)
    else:
        priority = ""
    if assigned_to:
        assignee_user = aliased(User)
        pattern = f"%{assigned_to}%"
        stmt = stmt.where(select(TaskAssignment.id)
            .join(assignee_user, assignee_user.id == TaskAssignment.user_id)
            .where(TaskAssignment.task_id == Task.id, TaskAssignment.removed_at.is_(None),
                or_(assignee_user.username.ilike(pattern), assignee_user.email.ilike(pattern)))
            .exists())
    if assigned_by:
        creator_user = aliased(User)
        pattern = f"%{assigned_by}%"
        stmt = stmt.join(creator_user, creator_user.id == Task.created_by_user_id).where(
            or_(creator_user.username.ilike(pattern), creator_user.email.ilike(pattern))
        )
    from apex_runtime.action_registry import destination
    stmt = destination(stmt, "task", Task.id, current_user)
    stmt = stmt.order_by(*action_first_order("tasks", Task.status, Task.created_at, Task.id))
    return stmt, tab, q, status, priority, assigned_to, assigned_by


@bp.get("/")
@login_required
def list_tasks():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import Facet, enum, render_facets
        return render_facets(lambda a: _filtered_list_tasks(a)[0], {'status': enum('ACTION_REQUIRED',*TASK_STATUSES), 'priority': Facet(Task.priority)})
    stmt, tab, q, status, priority, assigned_to, assigned_by = _filtered_list_tasks(request.args)
    page_obj = paginate(stmt, page=max(1, request.args.get("page", 1, type=int) or 1), per_page=10)
    return render_template(
        "tasks/list.html", task_page=page_obj, tab=tab, q=q, status=status, priority=priority,
        assigned_to=assigned_to, assigned_by=assigned_by, status_options=TASK_STATUSES,
        priority_options=TASK_PRIORITIES, can_team=can_team_view(current_user),
        task_assignees_by_task=task_assignees_by_task(task.id for task in page_obj.items),
    )


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new_task():
    token = str(request.form.get("creation_token") or "") if request.method == "POST" else secrets.token_urlsafe(24)
    selected_ids = request.form.getlist("assigned_to_user_ids") if "assigned_to_user_ids" in request.form else None
    if request.method == "POST":
        try:
            task = create_task(
                actor=current_user, title=request.form.get("title"), description=request.form.get("description"),
                assigned_to_user_id=request.form.get("assigned_to_user_id"), assigned_to_user_ids=selected_ids,
                priority=request.form.get("priority"),
                due_date=request.form.get("due_date"), creation_token=token,
            )
            db.session.commit()
            flash(f"Task {task.task_ref} created successfully.", "success")
            return redirect(url_for("tasks.task_details", task_id=task.id))
        except TaskValidationError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        except IntegrityError:
            db.session.rollback()
            existing = db.session.execute(select(Task).where(Task.creation_token == token)).scalar_one_or_none()
            if existing is not None and int(existing.created_by_user_id) == int(current_user.id):
                flash(f"Task {existing.task_ref} was already created from this submission.", "success")
                return redirect(url_for("tasks.task_details", task_id=existing.id))
            flash("Unable to create the Task because the request conflicted with another update.", "error")
        except Exception:
            _log_task_action_exception("creation", 0)
            db.session.rollback()
            flash("Unable to create the Task. Nothing was saved.", "error")
    try:
        ids = normalize_assignee_ids(selected_ids if selected_ids is not None else request.form.get("assigned_to_user_id"))
    except TaskValidationError:
        ids = []
    return render_template("tasks/new.html", priority_options=TASK_PRIORITIES,
        creation_token=token if token and len(token) <= 64 else secrets.token_urlsafe(24),
        selected_assignees=user_labels(ids, active_only=True),
        form_values={key: request.form.get(key, "") for key in ("title", "description", "priority", "due_date")},
        max_assignees=MAX_TASK_ASSIGNEES)


@bp.get("/users/lookup")
@login_required
def user_lookup():
    q = str(request.args.get("q") or "").strip().casefold()
    if len(q) < 1:
        return jsonify(ok=True, results=[])
    pattern = q + "%"
    stmt = (
        select(User.id, User.username, User.email, SalesProfile.display_name)
        .outerjoin(SalesProfile, SalesProfile.user_id == User.id)
        .where(
            User.is_active.is_(True), User.access_status == "ACTIVE",
            or_(func.lower(User.username).like(pattern), func.lower(func.coalesce(User.email, "")).like(pattern), func.lower(func.coalesce(SalesProfile.display_name, "")).like(pattern)),
        )
        .order_by(User.username.asc(), User.id.asc()).limit(20)
    )
    return jsonify(ok=True, results=[{
        "id": str(row.id), "username": row.username, "email": row.email,
        "display_name": row.display_name or row.username,
    } for row in db.session.execute(stmt)])


@bp.get("/<int:task_id>")
@login_required
def task_details(task_id: int):
    task = db.session.execute(
        select(Task).where(Task.id == int(task_id)).options(joinedload(Task.created_by), lazyload(Task.assigned_to))
    ).scalar_one_or_none()
    if task is None:
        abort(404)
    if not can_access_task(current_user, task):
        abort(403)
    message_stmt = select(TaskMessage).where(TaskMessage.task_id == task.id).options(
        joinedload(TaskMessage.sender)).order_by(TaskMessage.created_at.asc(), TaskMessage.id.asc())
    message_number = request.args.get('message_page', 1, type=int) or 1
    if request.args.get('message_page') == 'last':
        count = int(db.session.scalar(select(func.count(TaskMessage.id)).where(TaskMessage.task_id == task.id)) or 0)
        message_number = max(1, (count + 19) // 20)
    message_page = paginate(message_stmt, page=message_number, per_page=20, max_per_page=100)
    messages = message_page.items
    assignment_history = paginate(select(AuditEvent).where(AuditEvent.module == 'tasks',
        AuditEvent.entity_type == 'task', AuditEvent.entity_id == task.id,
        AuditEvent.action == 'task_reassigned').options(joinedload(AuditEvent.actor))
        .order_by(AuditEvent.id.desc()), page=request.args.get('history_page', 1, type=int) or 1, per_page=10)
    history_ids = {int(uid) for event in assignment_history.items
        for key in ('old_assigned_to_user_ids', 'new_assigned_to_user_ids')
        for uid in (event.event_metadata or {}).get(key, [])}
    return render_template(
        "tasks/details.html", task=task, messages=messages, message_page=message_page, status_options=TASK_STATUSES,
        reply_token=secrets.token_urlsafe(24), can_reassign=can_reassign_task(current_user, task),
        task_assignees=task_assignees_by_task([task.id])[task.id],
        assignment_version=str(task.assignment_version), max_assignees=MAX_TASK_ASSIGNEES,
        assignment_history=assignment_history, assignment_history_users={int(u['id']): u for u in user_labels(history_ids)},
    )


@bp.post("/<int:task_id>/reply")
@login_required
def reply_task(task_id: int):
    task = _locked_task(task_id)
    if task is None:
        abort(404)
    try:
        add_task_message(task=task, actor=current_user, message_text=request.form.get("message_text"), client_token=request.form.get("client_token"))
        db.session.commit()
        flash("Reply sent.", "success")
    except TaskValidationError as exc:
        db.session.rollback(); flash(str(exc), "error")
    except IntegrityError:
        token = str(request.form.get("client_token") or "")
        db.session.rollback()
        existing = db.session.execute(select(TaskMessage).where(TaskMessage.client_token == token)).scalar_one_or_none()
        if existing is not None and int(existing.task_id) == int(task_id) and int(existing.sender_user_id) == int(current_user.id):
            flash("This reply was already saved.", "success")
        else:
            flash("Unable to send the reply because the request conflicted with another update.", "error")
    except Exception:
        _log_task_action_exception("reply", task_id)
        db.session.rollback(); flash("Unable to send the reply. Nothing was saved.", "error")
    return redirect(url_for("tasks.task_details", task_id=task_id, message_page="last", _anchor="conversation"))


@bp.post("/<int:task_id>/status")
@login_required
def update_status(task_id: int):
    task = _locked_task(task_id)
    if task is None:
        abort(404)
    try:
        change_task_status(task=task, actor=current_user, new_status=request.form.get("status"))
        db.session.commit(); flash("Task status updated.", "success")
    except TaskValidationError as exc:
        db.session.rollback(); flash(str(exc), "error")
    except Exception:
        _log_task_action_exception("status update", task_id)
        db.session.rollback(); flash("Unable to update Task status. Nothing was changed.", "error")
    return redirect(url_for("tasks.task_details", task_id=task_id))


@bp.post("/<int:task_id>/reassign")
@login_required
def reassign(task_id: int):
    task = _locked_task(task_id)
    if task is None:
        abort(404)
    try:
        plural = "assigned_to_user_ids" in request.form or "assignment_mode" in request.form
        reassign_task(task=task, actor=current_user,
            new_user_id=request.form.get("assigned_to_user_id"),
            new_user_ids=request.form.getlist("assigned_to_user_ids") if plural else None,
            assignment_mode=request.form.get("assignment_mode"),
            assignment_version=request.form.get("assignment_version"), reason=request.form.get("reason"))
        db.session.commit(); flash("Task assignments saved successfully.", "success")
    except TaskValidationError as exc:
        db.session.rollback(); flash(str(exc), "error")
    except Exception:
        _log_task_action_exception("reassignment", task_id)
        db.session.rollback(); flash("Unable to reassign the Task. Nothing was changed.", "error")
    return redirect(url_for("tasks.task_details", task_id=task_id))
