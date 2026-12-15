"""Password-free local actor identities and separately granted Life permissions."""
from sqlalchemy import event, inspect, select
from sqlalchemy.orm import object_session
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.dialects.postgresql import insert
from SIERRA_LIFE.app.core.models import User, UserModulePermission
from .models import LifeIdentity


def checked_actor(session, principal):
    """Resolve only the existing verified mapping; never adopt by email/name."""
    from sqlalchemy.orm import lazyload
    from apex_runtime.identity_binding import require_binding, IdentityConflict
    mapping = session.scalar(select(LifeIdentity).where(LifeIdentity.healthcare_identity_id == principal.id).execution_options(populate_existing=True))
    actor = session.get(User, mapping.user_id, options=[lazyload('*')], populate_existing=True) if mapping else None
    if mapping:
        require_binding(mapping, actor, principal)
    if principal.email and (actor is None or actor.email != principal.email):
        owner = session.scalar(select(User.id).where(User.email == principal.email))
        if owner is not None and (actor is None or owner != actor.id):
            raise IdentityConflict('A different Life actor owns the shared email. Use the reviewed identity repair tool; no account was merged or overwritten.')
    if mapping is None and session.scalar(select(User.id).where(User.username == f'identity:{principal.id}')) is not None:
        raise IdentityConflict('A reserved Life actor name exists without a verified mapping. Review this identity before saving access.')
    return mapping, actor


def local_actor(session, principal, *, existing_id=None, remember_legacy=True):
    from apex_runtime.identity_binding import principal_stamp, IdentityConflict
    from apex_runtime.identity_repair import lock_identity
    # Existing browser sessions may never create a replacement actor. Stable
    # sessions require no advisory lock or email lookup on every business read.
    if existing_id is None:
        lock_identity(session, principal.id)
    mapping, actor = checked_actor(session, principal)
    if existing_id is not None and (not actor or str(actor.id) != str(existing_id)):
        raise IdentityConflict('The Life browser session belongs to an earlier actor. Sign in again.')
    birth = principal_stamp(principal)
    stable = bool(mapping and mapping.central_created_at and actor and
        actor.email == principal.email and actor.auth_version == principal.auth_version and
        actor.is_active == bool(principal.is_active and principal.access_status == 'ACTIVE') and
        actor.is_factory_account == bool(getattr(principal,'life_access',False)))
    if existing_id is not None and not stable:
        # Serialize binding mutations and retirement; refresh under the lock.
        lock_identity(session, principal.id)
        mapping, actor = checked_actor(session, principal)
        if existing_id is not None and (not actor or str(actor.id) != str(existing_id)):
            raise IdentityConflict('The Life browser session belongs to an earlier actor. Sign in again.')
    if not mapping:
        # A reserved name alone must never be adopted as proof of identity.
        row = session.execute(insert(User).values(username=f'identity:{principal.id}', email=principal.email,
            password_hash='!external-identity-no-password', is_active=True, is_admin=False,
            staff_access=False, is_factory_account=False, navigation_mode='MODULE_LAUNCHER',
            access_status='ACTIVE').on_conflict_do_nothing().returning(User.id)).scalar_one_or_none()
        if row is None:
            raise IdentityConflict('A Life email or reserved actor name already exists without the verified mapping. Review the identity; no account was adopted.')
        mapping = LifeIdentity(healthcare_identity_id=principal.id,user_id=row,central_created_at=birth)
        session.add(mapping); session.flush()
        from sqlalchemy.orm import lazyload
        actor = session.get(User,row,options=[lazyload('*')])
    elif not mapping.central_created_at:
        # Only a non-conflicting, chronologically compatible legacy binding can be anchored.
        mapping.central_created_at = birth
        session.info['access_legacy_changed'] = True
    # Never synchronize Healthcare operational grants, passwords or OAuth tokens.
    actor.is_active = bool(principal.is_active and principal.access_status == 'ACTIVE')
    actor.is_factory_account = bool(getattr(principal,'life_access',False))
    actor.auth_version = principal.auth_version
    actor.email = principal.email
    from SIERRA_LIFE.app.core.identity_presentation import remember_display_name
    remember_display_name(actor, principal)
    if remember_legacy:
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
    from SIERRA_LIFE.app.federation.identity import canonical_access_state as remote_state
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
            or not isinstance(getattr(g, 'shared_identity_access', None), dict)):
        return
    # A reviewed historical actor may retain an old local Admin flag for audit.
    # Only the currently authenticated central role is authoritative, including
    # after a demotion. Never write the request-only projection to PostgreSQL.
    set_committed_value(actor, 'is_admin', bool(g.shared_identity_access.get('admin')))


def shared_administrator_identity_ids():
    from SIERRA_LIFE.app.federation.identity import administrator_ids
    return administrator_ids()


@event.listens_for(User, 'refresh')
def _refresh_shared_administrator(actor, context, attrs):
    project_shared_administrator(actor)
