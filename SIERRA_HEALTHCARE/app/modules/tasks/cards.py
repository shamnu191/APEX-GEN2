"""Task desk queries. All membership is local and normalized."""
from datetime import date
from flask import abort, current_app, jsonify, render_template, request
from flask_login import current_user
from sqlalchemy import and_, case, func, or_, select, true
from sqlalchemy.orm import lazyload
from sqlalchemy.exc import IntegrityError

from SIERRA_HEALTHCARE.app.core.models import AuditEvent, SalesProfile, User
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.extensions import db
from .assignments import eligible_ids, user_labels, MAX_BIGINT, TaskValidationError
from .models import Task, TaskAssignment as A, TaskMessage as M, TASK_STATUSES, TASK_PRIORITIES, TASK_ACTION_REQUIRED_STATUSES
from .services import (can_team_edit, can_team_view, create_task, reassign_task,
                       change_task_status, add_task_message)

EPOCH = date(1970, 1, 1)
DISPLAY = getattr(User, 'display_name_snapshot', None)
NAME = func.coalesce(DISPLAY, SalesProfile.display_name, User.username)
# Both current histories store pending work as OPEN or IN_PROGRESS.
OPEN = tuple(state for state in TASK_STATUSES
             if state in TASK_ACTION_REQUIRED_STATUSES or state == 'PENDING')


def _id(raw):
    text = str(raw or '')
    if not (text.isascii() and text.isdecimal() and len(text) <= 19 and 0 < int(text) <= MAX_BIGINT):
        abort(400)
    return int(text)


def _labels(ids):
    return {row['id']: [row['display_name'], row['username']] for row in user_labels(ids)}


def _choice(values, raw):
    return values[int(raw)] if raw in {str(i) for i in range(len(values))} else None


def home(task_id=None, new=False):
    tab = request.args.get('tab', 'mine')
    quick = 'unresolved'
    if tab not in ('mine', 'team', 'created'):
        tab = 'mine'
    if task_id is not None:
        row = db.session.execute(select(Task.created_by_user_id, A.id, A.removed_at, Task.status)
            .outerjoin(A, and_(A.task_id == Task.id, A.user_id == current_user.id))
            .where(Task.id == _id(task_id))).one_or_none()
        if not row:
            abort(404)
        if row.id and row.removed_at is None:
            tab = 'mine'
        elif row.created_by_user_id == current_user.id:
            tab = 'created'
        else:
            tab = 'mine' if row.id else 'team'
        # A direct link to a completed/previous assignment must still open
        # that exact task rather than auto-selecting an unrelated open card.
        if row.status not in OPEN or (tab == 'mine' and row.removed_at is not None):
            quick = 'all'
    if tab == 'team' and not can_team_view(current_user):
        abort(403)
    return render_template('tasks/list.html', tab=tab, quick=quick, chosen=str(task_id or ''), new=new)


def _members(task_ids):
    return db.session.execute(select(A.task_id, A.user_id, A.assigned_by_user_id)
        .where(A.task_id.in_(task_ids), A.removed_at.is_(None))
        .order_by(A.task_id, A.assigned_at.desc(), A.id.desc()))


def _cards(records, uid):
    groups = {r.id: [] for r in records}
    if groups:
        for row in _members(list(groups)):
            groups[row.task_id].append(row)
    tasks, names = [], {uid}
    for row in records:
        members = groups[row.id]
        owners = list(dict.fromkeys(m.user_id for m in members))
        # Keep the original 'by' value for filters and third-party Team views.
        # The only assigners of this viewer are on the viewer's own assignments.
        assigners = []
        if uid != row.author:
            assigners = list(dict.fromkeys(m.assigned_by_user_id for m in members if m.user_id == uid))
            if not assigners and row.viewer_by is not None:
                # Previous assignees retain the assigner from their own handoff.
                assigners = [row.viewer_by]
        names.update((row.author, row.by, *owners, *assigners))
        tasks.append(dict(id=str(row.id), title=row.title, ref=row.task_ref,
            author=str(row.author), by=str(row.by), owners=list(map(str, owners)),
            assigners=list(map(str, assigners)),
            s=TASK_STATUSES.index(row.state), p=TASK_PRIORITIES.index(row.priority),
            former=row.former, due=(row.due_date-EPOCH).days if row.due_date else None,
            created=int(row.created_at.timestamp()*1000)))
    return tasks, names


def _query(tab, uid):
    # The viewer's own assignment takes precedence over the latest assignment
    # to another person. The creator always remains a separate field.
    alias = A.__table__.alias('current_assignment').c
    latest = select(alias.assigned_by_user_id).where(alias.task_id == Task.id, alias.removed_at.is_(None)).order_by(
        alias.assigned_at.desc(), alias.id.desc()).limit(1).correlate(Task).scalar_subquery()
    former = A.removed_at.is_not(None) if tab == 'mine' else ~true()
    by = func.coalesce(case((A.removed_at.is_(None), A.assigned_by_user_id)), latest, Task.created_by_user_id)
    if tab == 'mine':
        by = func.coalesce(A.assigned_by_user_id, Task.created_by_user_id)
    state = case((former, 'RESOLVED'), else_=Task.status)
    stmt = select(Task.id, Task.title, Task.task_ref, Task.created_at, Task.priority, Task.due_date,
        case((former, A.removed_at), else_=Task.updated_at).label('updated'),
        Task.created_by_user_id.label('author'), by.label('by'), A.assigned_by_user_id.label('viewer_by'),
        former.label('former'), state.label('state')
        ).outerjoin(A, and_(A.task_id == Task.id, A.user_id == uid))
    if tab == 'mine':
        stmt = stmt.where(A.id.is_not(None))
    elif tab == 'created':
        stmt = stmt.where(Task.created_by_user_id == uid)
    elif tab != 'team' or not can_team_view(current_user):
        abort(403)
    return stmt


def _match(phrase):
    return select(User.id).outerjoin(SalesProfile, SalesProfile.user_id == User.id).where(
        or_(User.username.ilike(phrase), User.email.ilike(phrase), NAME.ilike(phrase)))


def listing():
    from apex_runtime.action_registry import destination
    args = request.args
    uid = int(current_user.id)
    tab = args.get('tab', 'mine')
    stmt = _query(tab, uid)
    by = stmt.selected_columns.by
    stmt = destination(stmt, 'task', Task.id, current_user)
    if args.get('q','').strip():
        pattern = '%' + args['q'].strip()[:200] + '%'
        persons = _match(pattern)
        stmt = stmt.where(or_(Task.task_ref.ilike(pattern), Task.title.ilike(pattern),
            Task.description.ilike(pattern), Task.created_by_user_id.in_(persons), by.in_(persons),
            Task.id.in_(select(A.task_id).where(A.removed_at.is_(None), A.user_id.in_(persons)))))
    if args.get('_menu'):
        visible = stmt.with_only_columns(Task.id, by.label('assigned_by')).cte('filter_users')
        eligible = select(A.user_id).where(A.task_id.in_(select(visible.c.id)), A.removed_at.is_(None)).union(select(visible.c.assigned_by))
    if args.get('owner'):
        stmt = stmt.where(Task.id.in_(select(A.task_id).where(A.removed_at.is_(None), A.user_id == _id(args['owner']))))
    if args.get('author'):
        stmt = stmt.where(by == _id(args['author']))
    if args.get('assigned_by'):
        stmt = stmt.where(by.in_(_match('%' + args['assigned_by'][:100] + '%')))
    if args.get('assigned_to'):
        stmt = stmt.where(Task.id.in_(select(A.task_id).where(A.removed_at.is_(None),
            A.user_id.in_(_match('%' + args['assigned_to'][:100] + '%')))))
    priority = _choice(TASK_PRIORITIES, args.get('p'))
    if priority:
        stmt = stmt.where(Task.priority == priority)
    rows = stmt.cte('scoped_tasks')
    c = rows.c
    active = c.state.in_(OPEN)
    status = _choice(TASK_STATUSES, args.get('s'))
    by_state = active if args.get('s') == 'active' else (c.state == status if status else true())
    today = business_today()
    # The state in this CTE is personal to this view. A former assignee
    # sees RESOLVED even when the original requester still has an open task.
    late = and_(active, c.due_date.is_not(None), c.due_date < today)
    due = and_(active, c.due_date == today)
    by_due = {'unresolved': active, 'late': late, 'all': true(),
              'today': due}.get(args.get('due'), active)
    count = func.count()
    # Keep the 0357 deadlines tuple for already open clients. Calculate the
    # quick counts before the selected quick view, ordering and page limit.
    metrics = db.session.execute(select(
        count.filter(by_state).label('all_tasks'),
        count.filter(by_state, late).label('overdue'),
        count.filter(by_state, due).label('today'),
        count.filter(by_state, active).label('unresolved'),
        count.filter(by_state, by_due).label('total'),
        *(count.filter(by_due, c.state == s) for s in TASK_STATUSES))).one()
    total = metrics.total
    quick_counts = dict(unresolved=metrics.unresolved, late=metrics.overdue, all=metrics.all_tasks)
    statuses = list(metrics[5:])
    if args.get('_menu'):
        # Filter identities come only from this authorized scope.
        if 'member_q' in args:
            ids = select(User.id).where(User.id.in_(eligible))
            term = args['member_q'].strip()[:90]
            if term:
                ids = ids.where(User.id.in_(_match('%' + term + '%')))
            matches = list(db.session.scalars(ids.order_by(User.username, User.id).limit(41)))
            return jsonify(ok=True, people=_labels(matches[:40]), more=len(matches) > 40)
        return jsonify(ok=True, statuses=statuses, total=total, people=_labels(db.session.scalars(eligible)))
    scopes = dict(mine=db.session.scalar(select(func.count()).where(A.user_id == uid)),
                  created=db.session.scalar(select(func.count()).where(Task.created_by_user_id == uid)))
    if can_team_view(current_user):
        scopes['team'] = db.session.scalar(select(func.count(Task.id)))
    size = args.get('size', 10, int)
    if size not in (5,10,20,50):
        size = 10
    page = args.get('page', 1, int)
    order = {
        'deadline': [active.desc(), c.due_date.asc().nulls_last()],
        'priority': [case({s: n for n,s in enumerate(TASK_PRIORITIES)}, value=c.priority).desc()],
        'newest': [c.created_at.desc()], 'oldest': [c.created_at.asc()]
    }.get(args.get('sort'), [])
    order.extend([c.updated.desc(), c.id.desc()])
    query = select(rows).where(by_state, by_due)
    if args.get('focus'):
        ranks = query.with_only_columns(c.id, func.row_number().over(order_by=order).label('n')).subquery()
        rank = db.session.scalar(select(ranks.c.n).where(ranks.c.id == _id(args['focus'])))
        if rank:
            page = (rank - 1) // size + 1
    page = max(1, min(page, (total + size - 1) // size))
    tasks, names = _cards(db.session.execute(query.order_by(*order).offset((page-1)*size).limit(size)).all(), uid)
    for field in ('author', 'owner'):
        if args.get(field) and total:
            names.add(_id(args[field]))
    return jsonify(ok=True, tasks=tasks, scopes=scopes, statuses=statuses, deadlines=list(metrics[:3]),
                   quick_counts=quick_counts, total=total,
                   people=_labels(names), page=page, today=(today-EPOCH).days)


def lookup():
    q = request.args.get('q', '').strip()[:90]
    search = (select(User).options(lazyload('*')).outerjoin(SalesProfile, SalesProfile.user_id == User.id)
              .where(User.is_active.is_(True), User.access_status == 'ACTIVE'))
    if q:
        search = search.where(User.id.in_(_match('%'+q+'%')))
    skip = request.args.get('skip', 0, int)
    users = list(db.session.scalars(search.order_by(NAME, User.id).offset(max(0,skip)).limit(41)))
    ids = eligible_ids(users[:40])
    return jsonify(ok=True, results=user_labels(ids), more=len(users)>40)


def _activity(task_id, cutoff, offset, limit, names):
    history = []
    events = select(AuditEvent.created_at, AuditEvent.actor_id, AuditEvent.action, AuditEvent.event_metadata).where(
        AuditEvent.entity_type == 'task', AuditEvent.entity_id == task_id, AuditEvent.module == 'tasks',
        AuditEvent.action.in_(('task_created','task_reassigned','task_status_changed')))
    if cutoff:
        events = events.where(AuditEvent.created_at <= cutoff)
    for at, actor, action, meta in db.session.execute(events.order_by(AuditEvent.id.desc()).offset(offset).limit(limit)):
        meta = meta or {}
        def group(key):
            group_ids = meta.get(key+'_ids') or [meta.get(key+'_id')]
            ids = [int(i) for i in group_ids if i]
            names.update(ids)
            return list(map(str, ids))
        if actor:
            names.add(actor)
        data = {'by': str(actor or 0), 'at': int(at.timestamp()*1000)}
        if action == 'task_created':
            data.update(kind='new', owners=group('assigned_to_user'))
        elif action == 'task_reassigned':
            data.update(kind='assign', reason=meta.get('reason',''),
                **{'from':group('old_assigned_to_user'), 'to':group('new_assigned_to_user'),
                   'added':group('added_user'), 'removed':group('removed_user')})
        else:
            old,new=meta.get('old_status'),meta.get('new_status')
            if old not in TASK_STATUSES or new not in TASK_STATUSES:
                continue
            data.update(kind='status', **{'from':TASK_STATUSES.index(old), 'to':TASK_STATUSES.index(new)})
        history.append(data)
    return history


def detail(task_id):
    uid = int(current_user.id)
    tab = request.args.get('tab','mine')
    row = db.session.execute(_query(tab, uid).where(Task.id == _id(task_id))
        .add_columns(Task.description, Task.updated_at, Task.assignment_version, A.removed_at, A.id.label('relation'))).first()
    if row is None:
        abort(403)
    tasks, names = _cards([row], uid)
    item = tasks[0]
    creator = uid == row.author
    manage = creator or can_team_edit(current_user)
    retired = row.former and not (manage or can_team_view(current_user))
    editable = not row.former and (manage or (bool(row.relation) and row.removed_at is None))
    terminal = row.state in ('CLOSED', 'CANCELLED')
    choices = ([0,2] if terminal and creator else [] if terminal else list(range(5 if manage else 3))) if editable else []
    # Only the requester can override terminal closure. Former participants see
    # their history up to the handoff, without subsequent private discussion.
    cut = row.removed_at if retired else None
    offset = max(0, request.args.get('offset', 0, int))
    limit = 40
    msgs = select(M.id, M.created_at, M.sender_user_id, M.message_text).where(M.task_id==task_id)
    if cut:
        msgs = msgs.where(M.created_at <= cut)
    count = db.session.scalar(select(func.count()).select_from(msgs.subquery()))
    replies = []
    for mid, at, author, body in db.session.execute(msgs.order_by(M.id.desc()).offset(offset).limit(limit)):
        names.add(author)
        replies.append(dict(id=str(mid), at=int(at.timestamp()*1000), by=str(author), text=body))
    history = _activity(task_id, cut, offset, limit + 1, names)
    item.update(body=row.description, manage=manage, changes=choices, canAssign=editable and not terminal,
                reply=editable and not terminal, replies=replies[::-1], history=history[:limit],offset=offset,
                version=str(row.assignment_version), stamp=row.updated_at.isoformat(), replyCount=count,
                more=len(history)>limit or count > limit + offset)
    return jsonify(ok=True, task=item, people=_labels(names))


def save(kind, task=None):
    f = request.form
    try:
        from SIERRA_HEALTHCARE.app.federation import WORKSPACE
        if f.get('workspace') != WORKSPACE or f.get('viewer') != str(current_user.id):
            raise TaskValidationError("Your session changed. Open Tasks again.")
        if kind == 'create':
            task = create_task(actor=current_user, title=f.get('subject'), description=f.get('body'),
                assigned_to_user_ids=f.getlist('assignees'), priority=_choice(TASK_PRIORITIES, f.get('priority')) or 'NORMAL',
                due_date=f.get('due'), creation_token=f.get('token'))
        elif kind == 'reply':
            add_task_message(task=task, actor=current_user, message_text=f.get('message'), client_token=f.get('token'))
        elif f.get('stamp') != task.updated_at.isoformat():
            raise TaskValidationError("The task changed. Refresh and review the latest task before saving.")
        elif kind == 'status':
            change_task_status(task=task, actor=current_user, new_status=_choice(TASK_STATUSES, f.get('status')))
        elif kind == 'reassign':
            reassign_task(task=task, actor=current_user, new_user_ids=f.getlist('assignees'),
                assignment_mode=f.get('mode'), assignment_version=f.get('version'), reason=f.get('reason'))
        else:
            abort(400)
        result = str(task.id)
        db.session.commit()
        return jsonify(ok=True,id=result)
    except TaskValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False,error=str(exc)),409
    except IntegrityError:
        db.session.rollback()
        if kind == 'create':
            found = db.session.scalar(select(Task.id).where(Task.creation_token == f.get('token'),
                                                            Task.created_by_user_id == current_user.id))
            if found:
                return jsonify(ok=True,id=str(found))
        return jsonify(ok=False,error='A conflicting update prevented this change. Review and try again.'),409
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Task change failed')
        return jsonify(ok=False,error='Unable to save. Refresh and review the current task.'),500

