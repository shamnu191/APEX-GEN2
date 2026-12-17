"""Live central identity validation over authenticated HTTP, local business actors."""
from types import SimpleNamespace
from flask import g, has_request_context, session as browser_session
from sqlalchemy import select
from SIERRA_LIFE.app.core.models import User
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.independent.database import target
from SIERRA_LIFE.app.independent.models import LifeIdentity
from .transport import remote_call, RemoteError


def principal(value):
    return SimpleNamespace(**value)


def remote_identities(ids):
    ids=sorted({int(value) for value in ids})
    if len(ids)>1000: raise ValueError('Identity lookup is limited to 1000 records.')
    result=remote_call('identity/users',{'ids':ids})
    return {int(row['id']):principal(row) for row in result['users']}


def state(value):
    active=bool(value.is_active and value.access_status=='ACTIVE')
    return {'active':active,'admin':bool(active and value.is_admin),
            'signed_access_revision':getattr(value,'life_access_revision',-1),
            'signed_access_status':getattr(value,'life_access_status',None),
            'healthcare':bool(active and value.healthcare_access),
            'life':bool(active and getattr(value,'life_access',False))}


def load_life_user(user_id):
    token=browser_session.get('federation_token')
    if not token: return None
    result=remote_call('identity/session/introspect',{'token':token})
    if not result.get('active'):
        from .sessions import forget_authentication
        forget_authentication()
        return None
    from .sessions import persist_browser_session
    persist_browser_session()
    p=principal(result['user'])
    if p.must_change_password: return None
    from SIERRA_LIFE.app.independent.identity import local_actor
    from apex_runtime.identity_binding import IdentityConflict
    try:
        actor=local_actor(db.session,p,existing_id=user_id,remember_legacy=False)
    except IdentityConflict:
        db.session.rollback()
        from .sessions import forget_authentication
        forget_authentication()
        return None
    from apex_runtime.user_access import local_life_authorized
    authorized = local_life_authorized(actor, p, record_legacy=True)
    legacy_changed=db.session.info.pop('access_legacy_changed',False)
    if db.session.new or legacy_changed or db.session.is_modified(actor,include_collections=False):db.session.commit()
    if str(actor.id)!=str(user_id): return None
    g.shared_identity=p;g.shared_identity_access=state(p);g.life_actor_id=actor.id
    g.shared_identity_access['life']=authorized
    g.business_database='life'
    # Preserve existing business Admin decisions without enabling administration UI.
    db.session.info['shared_administrator_id']=actor.id
    from SIERRA_LIFE.app.independent.identity import project_shared_administrator
    project_shared_administrator(actor)
    return actor


def canonical_access_state(actor):
    from apex_runtime.notification_projection import permission_cache
    projection_cache = permission_cache(actor)
    if projection_cache is not None and 'identity_access' in projection_cache:
        return projection_cache['identity_access']
    if has_request_context() and getattr(g,'life_actor_id',None)==getattr(actor,'id',None):
        return g.shared_identity_access
    mapping=db.session.scalar(select(LifeIdentity).where(LifeIdentity.user_id==actor.id))
    if not mapping:return {'active':False,'admin':False,'healthcare':False,'life':False}
    identity=mapping.healthcare_identity_id
    key='remote_access_'+str(identity)
    if has_request_context() and hasattr(g,key):return getattr(g,key)
    p=remote_identities([identity]).get(identity)
    from apex_runtime.identity_binding import binding_problem
    if p and binding_problem(mapping,actor,p): p=None
    value=state(p) if p else {'active':False,'admin':False,'healthcare':False,'life':False}
    if p:
        from apex_runtime.user_access import local_life_authorized
        value['life']=local_life_authorized(actor,p)
    if has_request_context():setattr(g,key,value)
    if projection_cache is not None:projection_cache['identity_access']=value
    return value


def administrator_ids():
    key='remote_admin_ids'
    if has_request_context() and hasattr(g,key):return getattr(g,key)
    result=tuple(remote_call('identity/admins',{})['ids'])
    if has_request_context():setattr(g,key,result)
    return result
