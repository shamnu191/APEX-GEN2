from __future__ import annotations

import secrets

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased, joinedload, lazyload

from app.core.models import SalesProfile, User
from app.core.pagination import paginate
from app.extensions import db
from app.modules.tasks.models import Task, TaskMessage, TASK_CANCELLED, TASK_CLOSED, TASK_PRIORITIES, TASK_RESOLVED, TASK_STATUSES
from app.modules.tasks.services import (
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
    stmt = select(Task).options(joinedload(Task.created_by), joinedload(Task.assigned_to))
    uid = int(current_user.id)
    if tab == "team":
        if not can_team_view(current_user):
            abort(403)
    elif tab == "created":
        stmt = stmt.where(Task.created_by_user_id == uid)
    else:
        tab = "mine"
        stmt = stmt.where(Task.assigned_to_user_id == uid)
    return stmt, tab


@bp.get("/")
@login_required
def list_tasks():
    tab = str(request.args.get("tab") or "mine").strip().lower()
    stmt, tab = _task_stmt_for_user(tab)
    q = str(request.args.get("q") or "").strip()
    status = str(request.args.get("status") or "").strip().upper()
    priority = str(request.args.get("priority") or "").strip().upper()
    assigned_to = str(request.args.get("assigned_to") or "").strip()
    assigned_by = str(request.args.get("assigned_by") or "").strip()
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Task.task_ref.ilike(pattern), Task.title.ilike(pattern), Task.description.ilike(pattern)))
    if status in TASK_STATUSES:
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
        stmt = stmt.join(assignee_user, assignee_user.id == Task.assigned_to_user_id).where(
            or_(assignee_user.username.ilike(pattern), assignee_user.email.ilike(pattern))
        )
    if assigned_by:
        creator_user = aliased(User)
        pattern = f"%{assigned_by}%"
        stmt = stmt.join(creator_user, creator_user.id == Task.created_by_user_id).where(
            or_(creator_user.username.ilike(pattern), creator_user.email.ilike(pattern))
        )
    if status:
        # A single-status filter needs only chronological ordering.
        stmt = stmt.order_by(Task.created_at.desc(), Task.id.desc())
    else:
        # Mixed/default lists keep active/non-completed work first.  In the current
        # canonical Task model RESOLVED and CLOSED are the completed states;
        # ordering happens in PostgreSQL before pagination.
        completed_group = case(
            # OPEN / IN_PROGRESS stay first. CANCELLED is terminal but is not
            # labelled completed, so it remains ahead of the completed group.
            (Task.status == TASK_CANCELLED, 1),
            (Task.status.in_((TASK_RESOLVED, TASK_CLOSED)), 2),
            else_=0,
        )
        stmt = stmt.order_by(completed_group.asc(), Task.created_at.desc(), Task.id.desc())
    page_obj = paginate(stmt, page=max(1, request.args.get("page", 1, type=int) or 1), per_page=10)
    return render_template(
        "tasks/list.html", task_page=page_obj, tab=tab, q=q, status=status, priority=priority,
        assigned_to=assigned_to, assigned_by=assigned_by, status_options=TASK_STATUSES,
        priority_options=TASK_PRIORITIES, can_team=can_team_view(current_user),
    )


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new_task():
    if request.method == "POST":
        token = str(request.form.get("creation_token") or "")
        try:
            task = create_task(
                actor=current_user, title=request.form.get("title"), description=request.form.get("description"),
                assigned_to_user_id=request.form.get("assigned_to_user_id"), priority=request.form.get("priority"),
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
            db.session.rollback()
            flash("Unable to create the Task. Nothing was saved.", "error")
    return render_template("tasks/new.html", priority_options=TASK_PRIORITIES, creation_token=secrets.token_urlsafe(24))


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
        "id": int(row.id), "username": row.username, "email": row.email,
        "display_name": row.display_name or row.username,
    } for row in db.session.execute(stmt)])


@bp.get("/<int:task_id>")
@login_required
def task_details(task_id: int):
    task = db.session.execute(
        select(Task).where(Task.id == int(task_id)).options(joinedload(Task.created_by), joinedload(Task.assigned_to))
    ).scalar_one_or_none()
    if task is None:
        abort(404)
    if not can_access_task(current_user, task):
        abort(403)
    messages = list(db.session.execute(
        select(TaskMessage).where(TaskMessage.task_id == task.id).options(joinedload(TaskMessage.sender)).order_by(TaskMessage.created_at.asc(), TaskMessage.id.asc())
    ).scalars())
    return render_template(
        "tasks/details.html", task=task, messages=messages, status_options=TASK_STATUSES,
        reply_token=secrets.token_urlsafe(24), can_reassign=can_reassign_task(current_user, task),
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
    return redirect(url_for("tasks.task_details", task_id=task_id))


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
        reassign_task(task=task, actor=current_user, new_user_id=request.form.get("assigned_to_user_id"), reason=request.form.get("reason"))
        db.session.commit(); flash("Task reassigned successfully.", "success")
    except TaskValidationError as exc:
        db.session.rollback(); flash(str(exc), "error")
    except Exception:
        _log_task_action_exception("reassignment", task_id)
        db.session.rollback(); flash("Unable to reassign the Task. Nothing was changed.", "error")
    return redirect(url_for("tasks.task_details", task_id=task_id))
