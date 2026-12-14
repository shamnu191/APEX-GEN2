"""Read-only, signed lookup of currently entitled Life identities."""
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import contains_eager, lazyload

from ..core.access_models import UserWorkspaceAccessState as State
from ..core.models import SalesProfile, User
from ..extensions import db
from .transport import RemoteError


def staff_page(payload):
    from apex_runtime.user_access import central_access_states
    from .api import identity_data

    size, page = payload.get('size'), payload.get('page')
    search = payload.get('q', '')
    local_match = payload.get('identity')
    if (type(page) is not int or not 1 <= page <= 2147483647
            or type(size) is not int or not 1 <= size <= 100
            or not isinstance(search, str) or len(search)>120
            or (local_match is not None and (type(local_match) is not int or not 0 < local_match < 2**63))):
        raise RemoteError('Invalid staff directory filters.', 400)
    eligible = and_(State.status == 'READY', State.applied_revision == State.revision,
                    State.remote_snapshot['entitled'].astext == 'true')
    stmt = (select(User).outerjoin(SalesProfile, SalesProfile.user_id == User.id)
            .outerjoin(State, and_(State.user_id == User.id, State.workspace == 'life'))
            .where(User.is_active, User.access_status == 'ACTIVE', or_(User.is_admin, eligible)))
    if search:
        ids = [local_match] if local_match else []
        if search.isascii() and search.isdigit() and 0 < int(search) < 2**63:
            ids.append(int(search))
        stmt = stmt.where(or_(User.id.in_(ids), User.username.icontains(search, autoescape=True),
                              SalesProfile.display_name.icontains(search, autoescape=True)))
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery()))
    users = list(db.session.scalars(stmt.options(lazyload('*'), contains_eager(User.sales_profile))
                    .order_by(User.username, User.id).offset((page-1)*size).limit(size)))
    states = central_access_states(users)
    fields = ('id','username','display_name','identity_created_at','email','is_active','access_status',
              'is_admin','life_access','life_access_revision','life_access_status','life_legacy_entitled')
    result = []
    for user in users:
        if states[user.id]['life']:
            info = identity_data(user, states[user.id])
            result.append({k:info[k] for k in fields})
    return {'users':result, 'total':total}
