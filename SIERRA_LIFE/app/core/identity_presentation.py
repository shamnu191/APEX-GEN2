"""Request-bound display labels; never change business identities or access."""
from flask import g, has_request_context, current_app
from hmac import digest

from SIERRA_LIFE.app.federation import WORKSPACE


def _readable(value):
    """Technical local actor labels are not names for the application chrome."""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if not value or value.isdecimal() or value.casefold().startswith("identity:"):
        return ""
    return value


def _principal(actor):
    if WORKSPACE != "life":
        return actor
    if (has_request_context()
            and getattr(g, "business_database", None) == "life"
            and getattr(g, "life_actor_id", None) == getattr(actor, "id", None)):
        return getattr(g, "shared_identity", None)
    return None


def display_name(actor, *, preferred=None):
    """Resolve a name using this actor's already authenticated request context.

    A local Sales display name retains its established priority when supplied.
    Life's central principal is the one bound by authenticated session
    introspection, never a browser-provided ID or another local actor.
    This helper performs no database queries, writes or remote requests.
    """
    if not getattr(actor, "is_authenticated", False):
        return ""
    chosen = _readable(preferred)
    if chosen:
        return chosen
    principal = _principal(actor)
    if principal is not None:
        for field in ("display_name", "username"):
            chosen = _readable(getattr(principal, field, None))
            if chosen:
                return chosen
    return actor_label(actor)


def login_presentation(actor):
    """Keep account identifiers, exact login username and display name distinct."""
    if not getattr(actor, "is_authenticated", False):
        return {"shared_login_id": "", "shared_login_name": "",
                "shared_login_display_name": ""}
    principal = _principal(actor)
    identity = principal if principal is not None else actor
    username = str(getattr(identity, "username", "") or "").strip()
    if principal is None and WORKSPACE == "life":
        username = _readable(username)
    # Local presentation key only. Never authorize with this digest.
    subject = str(getattr(identity, "id", "") or "")
    namespace = ""
    if has_request_context() and subject:
        key = current_app.secret_key
        if key:
            namespace = digest(key.encode() if isinstance(key, str) else key,
                f"apex153:{WORKSPACE}:{subject}:display-mode".encode(), "sha256").hex()[:32]
    return {
        "display_subject": namespace,
        "shared_login_id": subject,
        "shared_login_name": username or "ERP User",
        "shared_login_display_name": display_name(actor),
    }


def actor_label(actor, *, snapshot=None):
    """Human-readable business attribution, with no SQL or remote calls.

    Technical usernames and permanent IDs remain unchanged. A saved name is a
    display snapshot only and never authorizes a user or grants workspace access.
    """
    if actor is None:
        return _readable(snapshot) or 'System / former user'
    principal = _principal(actor)
    values = [getattr(principal, 'display_name', None), getattr(principal, 'username', None)]
    if has_request_context():
        values.append(getattr(g, '_life_actor_labels', {}).get(getattr(actor, 'id', None)))
    values.extend((getattr(actor, 'display_name_snapshot', None), snapshot))
    profile = getattr(actor, '__dict__', {}).get('sales_profile')
    if profile is not None:
        values.append(getattr(profile, 'display_name', None))
    values.append(getattr(actor, 'username', None))
    for value in values:
        label = _readable(value)
        if label and not label.casefold().startswith(('retired:', 'retired-identity:')):
            return label
    return 'Former user' if not getattr(actor, 'is_active', True) else 'Shared account (name unavailable)'


def remember_display_name(actor, principal):
    """Called only after existing signed identity/birth mapping validation."""
    chosen = _readable(getattr(principal, 'display_name', None)) or _readable(getattr(principal, 'username', None))
    if chosen and actor.display_name_snapshot != chosen[:200]:
        actor.display_name_snapshot = chosen[:200]
        return True
    return False


def prime_actor_names(actors):
    """One bounded signed lookup for missing historical mirror names per page.

    Existing snapshots need no HTTP. The mapping and birth stamp are validated
    exactly as in shared login. Queue only the name for an independent LOCAL
    transaction after the request session is released; never commit the caller's
    business transaction or hold two connections to persist a display label.
    A transport failure leaves a meaningful safe historical label.
    """
    from sqlalchemy import select
    from SIERRA_LIFE.app.extensions import db
    from SIERRA_LIFE.app.core.models import User
    from SIERRA_LIFE.app.independent.models import LifeIdentity
    from SIERRA_LIFE.app.federation.identity import remote_identities
    from apex_runtime.identity_binding import binding_problem
    actors = {int(a.id): a for a in actors if a is not None and getattr(a, 'id', None) is not None}
    pending = {key:a for key,a in actors.items() if not _readable(a.display_name_snapshot) and not _readable(a.username)}
    if not pending or not has_request_context():
        return
    seen = getattr(g, '_life_actor_names_checked', set())
    pending = {key:a for key,a in pending.items() if key not in seen}
    if not pending:
        return
    if len(pending)>1000:
        raise ValueError('Actor display lookup must use bounded pages.')
    g._life_actor_names_checked = seen | set(pending)
    bindings = {m.healthcare_identity_id:m for m in db.session.scalars(select(LifeIdentity).where(LifeIdentity.user_id.in_(pending)))}
    if not bindings:
        return
    try:
        principals = remote_identities(list(bindings))
    except Exception:
        from flask import current_app
        current_app.logger.info('Historical actor names unavailable; retained local attribution snapshots.')
        return
    labels = getattr(g, '_life_actor_labels', {})
    updates = getattr(g, '_life_actor_name_updates', {})
    for identity, mapping in bindings.items():
        user, principal = pending[mapping.user_id], principals.get(identity)
        if principal is None or binding_problem(mapping, user, principal):
            continue
        name = _readable(getattr(principal, 'display_name', None)) or _readable(getattr(principal, 'username', None))
        if name:
            labels[user.id] = name[:200]
            updates[user.id] = {
                'actor_identity': user.id, 'actor_username': user.username,
                'actor_previous_name': user.display_name_snapshot,
                'actor_name': name[:200],
            }
    g._life_actor_labels = labels
    g._life_actor_name_updates = updates


def _persist_actor_names_after_session_release(error=None):
    """Best-effort display projection after Flask-SQLAlchemy session teardown.

    Teardown rolls back any unfinished business work first. The name-only batch
    can then reuse that connection, including on a single-connection deployment.
    Compare the previous value so a concurrent verified rename is not lost.
    """
    updates = getattr(g, '_life_actor_name_updates', None)
    if not updates:
        return
    g._life_actor_name_updates = {}
    from sqlalchemy import bindparam, text, update
    from SIERRA_LIFE.app.extensions import db
    from SIERRA_LIFE.app.core.models import User
    try:
        with db.engine.begin() as connection:
            if connection.dialect.name == 'postgresql':
                connection.execute(text("SET LOCAL lock_timeout = '500ms'"))
                connection.execute(text("SET LOCAL statement_timeout = '1500ms'"))
            connection.execute(update(User.__table__).where(
                User.id == bindparam('actor_identity'),
                User.username == bindparam('actor_username'),
                User.display_name_snapshot.is_not_distinct_from(bindparam('actor_previous_name')),
            ).values(display_name_snapshot=bindparam('actor_name')), list(updates.values()))
    except Exception:
        from flask import current_app
        current_app.logger.info('Historical actor label display succeeded; local snapshot persistence deferred.')


def actor_labels_by_id(identities):
    """Resolve one bounded report page without an actor query per exported row."""
    from sqlalchemy import select
    from sqlalchemy.orm import load_only
    from SIERRA_LIFE.app.extensions import db
    from SIERRA_LIFE.app.core.models import User
    ids = {int(value) for value in identities if value is not None}
    if len(ids) > 1000:
        raise ValueError('Actor display lookup must use bounded pages.')
    if not ids:
        return {}
    labels = dict(getattr(g, '_life_actor_labels', {})) if has_request_context() else {}
    missing = ids - labels.keys()
    if missing:
        actors = list(db.session.scalars(select(User).options(load_only(
            User.id, User.username, User.display_name_snapshot, User.created_at,
            User.email, User.is_active,
        )).where(User.id.in_(missing))))
        prime_actor_names(actors)
        labels.update({actor.id: actor_label(actor) for actor in actors})
        labels.update({identity: 'System / former user' for identity in missing - labels.keys()})
        if has_request_context():
            g._life_actor_labels = labels
    return {identity: labels[identity] for identity in ids}


def install(app):
    """Register safe template helpers and snapshots on newly created history."""
    from sqlalchemy import event, select
    from sqlalchemy.orm import Session
    from SIERRA_LIFE.app.core.models import User, AuditEvent
    from SIERRA_LIFE.app.modules.inventory.models import InventoryReceipt, StockActivity
    from SIERRA_LIFE.app.modules.inventory.sfda import sfda_status_label
    app.jinja_env.filters['actor_name'] = actor_label
    app.jinja_env.globals['actor_name'] = actor_label
    app.jinja_env.globals['sfda_status_label'] = sfda_status_label
    from flask import before_render_template
    def prime_template_actors(sender, template, context, **extra):
        from SIERRA_LIFE.app.extensions import db
        prime_actor_names([row for row in tuple(db.session.identity_map.values()) if isinstance(row, User)])
    before_render_template.connect(prime_template_actors, sender=app, weak=False)
    # Flask executes app-context teardown functions in reverse registration
    # order. Run after the extension's session removal, not inside rendering.
    app.teardown_appcontext_funcs.insert(0, _persist_actor_names_after_session_release)
    if getattr(Session, '_life_actor_snapshot_0321', False):
        return
    Session._life_actor_snapshot_0321 = True

    @event.listens_for(Session, 'before_flush')
    def record_actor_snapshots(session, context, instances):
        targets=[]
        for row in tuple(session.new):
            if isinstance(row, InventoryReceipt):
                targets.append((row, row.created_by, 'creator_name_snapshot'))
            elif isinstance(row, StockActivity):
                targets.append((row, row.performed_by, 'activity_metadata'))
            elif isinstance(row, AuditEvent):
                targets.append((row, row.actor_id, 'event_metadata'))
        if not targets:
            return
        labels={}
        current_id = getattr(g, 'life_actor_id', None) if has_request_context() else None
        principal = getattr(g, 'shared_identity', None) if has_request_context() else None
        if current_id and principal:
            name=_readable(getattr(principal,'display_name',None)) or _readable(getattr(principal,'username',None))
            if name:labels[int(current_id)]=name[:200]
        ids={identity for _,identity,_ in targets if identity and identity not in labels}
        if ids:
            for identity,saved,username in session.execute(select(User.id,User.display_name_snapshot,User.username).where(User.id.in_(ids))):
                name=_readable(saved) or _readable(username)
                if name:labels[identity]=name[:200]
        for row,identity,field in targets:
            label=labels.get(identity)
            if not label:continue
            if field=='creator_name_snapshot':
                if not row.creator_name_snapshot:row.creator_name_snapshot=label
            else:
                value=dict(getattr(row,field) or {})
                value.setdefault('actor_name',label)
                setattr(row,field,value)
