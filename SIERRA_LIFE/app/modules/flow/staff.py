"""Batch lookup of verified Life staff across the signed identity boundary."""
from types import SimpleNamespace

from flask_sqlalchemy.pagination import Pagination
from sqlalchemy import and_, select

from apex_runtime.identity_binding import binding_problem
from apex_runtime.user_access import _local_entitled
from ...core.access_models import UserSubmoduleGrant, UserWorkspaceAccessState as State
from ...core.models import User
from ...extensions import db
from ...federation.identity import remote_identities
from ...federation.transport import remote_call, RemoteError
from ...independent.models import LifeIdentity
from .common import tr


class StaffPage(Pagination):
    """Keep the shared compact pager and page-size contract."""

    def _query_items(self):
        return self._query_args['people']

    def _query_count(self):
        return self._query_args['total']


def _users():
    return (select(LifeIdentity.user_id, LifeIdentity.healthcare_identity_id, LifeIdentity.central_created_at,
                   User.id, User.created_at, User.email, State.revision, State.remote_snapshot)
            .join(User, User.id == LifeIdentity.user_id)
            .outerjoin(State, and_(State.user_id == User.id, State.workspace == 'life'))
            .where(User.is_active, User.access_status == 'ACTIVE'))


def _verified(candidates, principals):
    """Check live binding, revision and local grants with no per-user query."""
    if not candidates:
        return {}
    grants = {row.id:{} for row in candidates}
    legacy = {row.id:(row.remote_snapshot or {}).get('legacy_identity_entitled', True)
              for row in candidates}
    for grant in db.session.scalars(select(UserSubmoduleGrant).where(
            UserSubmoduleGrant.user_id.in_(grants), UserSubmoduleGrant.mode != 'NONE')):
        if grant.mode == 'LEGACY' and not legacy[grant.user_id]:
            continue
        grants[grant.user_id][grant.definition.key] = grant
    verified = {}
    for row in candidates:
        p = principals.get(row.healthcare_identity_id)
        if (not p or not p.is_active or p.access_status != 'ACTIVE' or not p.life_access
                or binding_problem(row, row, p)):
            continue
        if not p.is_admin:
            if p.life_access_status != 'READY' or p.life_access_revision != (row.revision or 0):
                continue
            local = grants[row.id]
            if not p.life_legacy_entitled:
                local = {k:v for k,v in local.items() if v.mode != 'LEGACY'}
            if not _local_entitled(row, local, principal=p):
                continue
        verified[row.id] = SimpleNamespace(id=row.id, login_id=p.id, username=p.username,
                                          name=p.display_name or p.username)
    return verified


def staff_for_ids(ids, *, lock=False):
    """Use Life IDs for all relationships and checked central IDs only for display."""
    ids = sorted(set(ids))
    if not ids:
        return {}
    stmt = _users().where(User.id.in_(ids)).order_by(User.id)
    if lock:
        # Access changes also lock User before touching workspace state.
        # Read the state in a fresh snapshot once competing grants finish.
        db.session.execute(select(User.id).where(User.id.in_(ids))
                           .order_by(User.id).with_for_update(read=True))
        stmt = stmt.with_for_update(read=True, of=LifeIdentity)
    candidates = db.session.execute(stmt).all()
    principals = {}
    try:
        for offset in range(0, len(candidates), 1000):
            principals.update(remote_identities(r.healthcare_identity_id for r in candidates[offset:offset+1000]))
    except RemoteError as exc:
        raise ValueError(tr('Unable to verify staff access. Check the Healthcare connection and retry.',
                            'تعذّر التحقق من صلاحيات الموظفين. تحقق من اتصال هيلث كير وأعد المحاولة.')) from exc
    return _verified(candidates, principals)


def staff_page(q, page, size):
    """Look up real account names, never the local reserved identity:<id> label."""
    q = q.strip()[:120]
    size = max(1,min(size,100))
    page = max(1,min(page,2147483647))
    login_id = None
    if q.isascii() and q.isdigit() and 0 < int(q) < 2**63:
        login_id = db.session.scalar(select(LifeIdentity.healthcare_identity_id)
                                     .where(LifeIdentity.user_id==int(q)))
    try:
        result = remote_call('identity/life-staff',dict(page=page,size=size,q=q,identity=login_id))
    except RemoteError as exc:
        raise ValueError(tr('Unable to load Life staff. Check the Healthcare connection and retry.',
                            'تعذّر تحميل موظفي لايف. تحقق من اتصال هيلث كير وأعد المحاولة.')) from exc
    principals = {info['id']:SimpleNamespace(**info) for info in result['users']}
    candidates = db.session.execute(_users().where(LifeIdentity.healthcare_identity_id.in_(principals))).all()
    people = _verified(candidates, principals)
    by_login = {u.login_id:u for u in people.values()}
    items = [by_login[uid] for uid in principals if uid in by_login]
    return StaffPage(page=page, per_page=size, people=items, total=result['total'], error_out=False)
