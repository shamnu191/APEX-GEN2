"""Bounded destination names for signed, active Life identities."""
from sqlalchemy import select,or_
from ..extensions import db
from ..core.models import User
from ..modules.warehouses.models import Warehouse
from .transport import RemoteError

def lookup(payload):
    from apex_runtime.user_access import central_access_state
    try:actor=int(payload.get('actor',''))
    except (TypeError,ValueError):raise RemoteError('Choose an authorized Life account.',403)
    user=db.session.get(User,actor)
    if not user or not central_access_state(user,bootstrap=False).get('life'):
        raise RemoteError('Life access is unavailable.',403)
    stmt=select(Warehouse).where(Warehouse.is_active)
    if payload.get('id'):
        try:pk=int(payload['id'])
        except (ValueError,TypeError):raise RemoteError('Invalid warehouse.',400)
        stmt=stmt.where(Warehouse.id==pk)
    elif payload.get('q'):
        q=str(payload['q']).strip()[:120]
        stmt=stmt.where(or_(Warehouse.warehouse_code.icontains(q,autoescape=True),Warehouse.warehouse_name.icontains(q,autoescape=True)))
    return {'rows':[{'id':str(w.id),'label':f'{w.warehouse_code} · {w.warehouse_name}'} for w in db.session.scalars(stmt.order_by(Warehouse.warehouse_code).limit(50))]}
