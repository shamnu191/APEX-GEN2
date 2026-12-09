"""Password-free local actor identities and separately granted Life permissions."""
from sqlalchemy import event, inspect, select
from sqlalchemy.orm import object_session
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.dialects.postgresql import insert
from SIERRA_HEALTHCARE.app.core.models import User, UserModulePermission
from .models import LifeIdentity


def local_actor(session, principal):
    mapping = session.scalar(select(LifeIdentity).where(LifeIdentity.healthcare_identity_id == principal.id))
    if not mapping:
        # Deterministic, reserved identity label; conflict-safe concurrent first use.
        row = session.execute(insert(User).values(username=f'identity:{principal.id}', email=None,
            password_hash='!external-identity-no-password', is_active=True, is_admin=False,
            staff_access=False, is_factory_account=False, navigation_mode='MODULE_LAUNCHER',
            access_status='ACTIVE').on_conflict_do_nothing(index_elements=['username']).returning(User.id)).scalar_one_or_none()
        if row is None:
            row = session.scalar(select(User.id).where(User.username == f'identity:{principal.id}'))
        session.execute(insert(LifeIdentity).values(healthcare_identity_id=principal.id, user_id=row)
            .on_conflict_do_nothing(index_elements=['healthcare_identity_id']))
        session.flush()
        mapping = session.scalar(select(LifeIdentity).where(LifeIdentity.healthcare_identity_id == principal.id))
    from sqlalchemy.orm import lazyload
    actor = session.get(User, mapping.user_id, options=[lazyload('*')])
    # Never synchronize Healthcare operational grants, password hashes or OAuth tokens.
    actor.is_active = bool(principal.is_active and principal.access_status == 'ACTIVE')
    actor.is_factory_account = bool(getattr(principal,'life_access',False))  # Derived compatibility metadata.
    # Appearance and table preferences are owned by this application.
    actor.auth_version = principal.auth_version
    actor.email = principal.email  # Shared login contact, never credentials or OAuth material.
    from apex_runtime.user_access import remember_life_legacy
    remember_life_legacy(session, actor, principal)
    return actor


def grant(session, actor, key, view, edit):
    session.execute(insert(UserModulePermission).values(user_id=actor.id, permission_key=key,
        can_view=bool(view or edit), can_edit=bool(edit)).on_conflict_do_update(
        constraint='uq_user_module_permissions_user_key', set_={'can_view': bool(view or edit), 'can_edit': bool(edit)}))


def identity_life_grants(principal):
    # Healthcare no longer renders a remote module list. Life owns its own registry.
    return {}


def canonical_access_state(actor):
    from SIERRA_HEALTHCARE.app.federation.identity import canonical_access_state as remote_state
    return remote_state(actor)


def project_shared_administrator(actor):
    """Expose the current shared Admin role to existing Life workflow checks.

    This is a request-only projection, not a saved Life role or copied grant.
    It survives ORM expiry within this request and disappears on the next
    request if the authoritative login was demoted or disabled.
    """
    from flask import g, has_request_context
    if not has_request_context() or getattr(g, 'business_database', None) != 'life':
        return
    session = object_session(actor)
    state = inspect(actor)
    actor_id = state.identity[0] if state.identity else None
    if (session is None or session.info.get('shared_administrator_id') != actor_id
            or getattr(g, 'life_actor_id', None) != actor_id
            or not getattr(g, 'shared_identity_access', {}).get('admin')):
        return
    set_committed_value(actor, 'is_admin', True)


def shared_administrator_identity_ids():
    from SIERRA_HEALTHCARE.app.federation.identity import administrator_ids
    return administrator_ids()


@event.listens_for(User, 'refresh')
def _refresh_shared_administrator(actor, context, attrs):
    project_shared_administrator(actor)
