"""Durable, revocable central authentication using the existing credential table.

Business sessions are never committed by cookie validation. Sierra Life calls
the authenticated identity API; it does not connect to this database directly.
"""
from datetime import timedelta
import hashlib
import secrets

from flask import current_app, request, session
from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import joinedload, lazyload

from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.independent.database import new_session
from .models import FederationAuthCode, FederationLoginSession

SESSION_LIFETIME = timedelta(days=365)
RENEW_BELOW = timedelta(days=335)
LEGACY_COOKIE_MAX_AGE = timedelta(days=31)
MAX_ACTIVE_CREDENTIALS = 20
AUTH_KEYS = ('_user_id', '_fresh', '_id', 'auth_version', 'central_session_token',
             'federation_token', 'workspace_choice_pending', 'active_workspace',
             'auth_cookie_issued_at')


def token_digest(value):
    if not isinstance(value, str) or not 32 <= len(value) <= 256:
        return None
    return hashlib.sha256(value.encode()).hexdigest()


def account_entitled(user):
    # Authentication and self-service remain available without business grants.
    # Workspace/submodule guards derive business access independently.
    return bool(user and user.is_active and user.access_status == 'ACTIVE')


def credential_valid(record, user, now=None):
    now = now or utcnow()
    return bool(record and user and record.user_id == user.id
                and record.revoked_at is None and record.expires_at > now
                and record.auth_version == int(user.auth_version or 1)
                and account_entitled(user))


def lock_identity(store, user_id):
    return store.scalar(select(User).options(lazyload('*')).where(User.id == user_id).with_for_update()
                        .execution_options(populate_existing=True))


def issue_credential(store, user, *, reuse_token=None):
    """Caller holds the user row lock; all creation/cleanup is one transaction."""
    now = utcnow()
    if not account_entitled(user):
        raise ValueError('This account has no authorized ERP workspace.')
    digest = token_digest(reuse_token)
    existing = store.get(FederationLoginSession, digest) if digest else None
    if credential_valid(existing, user, now):
        if existing.expires_at < now + RENEW_BELOW:
            existing.expires_at = now + SESSION_LIFETIME
        return reuse_token

    # Bound persistent credentials per account, not per process or Gunicorn
    # worker. Removed hashes remain unusable; logout also advances auth_version.
    store.execute(delete(FederationLoginSession).where(
        FederationLoginSession.user_id == user.id,
        or_(FederationLoginSession.revoked_at.is_not(None),
            FederationLoginSession.expires_at <= now)))
    excess = list(store.scalars(select(FederationLoginSession.token_hash).where(
        FederationLoginSession.user_id == user.id,
        FederationLoginSession.revoked_at.is_(None),
        FederationLoginSession.expires_at > now).order_by(
            FederationLoginSession.expires_at.desc(), FederationLoginSession.token_hash)
        .offset(MAX_ACTIVE_CREDENTIALS - 1)))
    if excess:
        store.execute(delete(FederationLoginSession).where(
            FederationLoginSession.token_hash.in_(excess)))
    store.execute(delete(FederationAuthCode).where(
        FederationAuthCode.user_id == user.id, FederationAuthCode.expires_at <= now))
    token = secrets.token_urlsafe(48)
    store.add(FederationLoginSession(token_hash=token_digest(token), user_id=user.id,
        auth_version=int(user.auth_version or 1), expires_at=now + SESSION_LIFETIME))
    return token


def revoke_user_credentials(store, user, *, advance_version=True):
    """Global signout/password rotation invalidates durable and legacy cookies."""
    now = utcnow()
    if advance_version:
        user.auth_version = int(user.auth_version or 1) + 1
    store.execute(update(FederationLoginSession).where(
        FederationLoginSession.user_id == user.id,
        FederationLoginSession.revoked_at.is_(None)).values(revoked_at=now))
    store.execute(update(FederationAuthCode).where(
        FederationAuthCode.user_id == user.id,
        FederationAuthCode.consumed_at.is_(None)).values(consumed_at=now))


def forget_authentication():
    # Preserve a pending PKCE handshake or mailbox callback state. Removing the
    # authenticated credential cannot turn either state into an authorization.
    for key in AUTH_KEYS:
        session.pop(key, None)
    session['_remember'] = 'clear'
    session.permanent = False


def bind_central_credential(user, token):
    session['auth_version'] = int(user.auth_version or 1)
    session['central_session_token'] = token
    persist_browser_session()


def persist_browser_session():
    """Keep a rolling cookie without overwriting state from parallel responses.

    Flask's refresh-every-request mode also signs old sessions on static asset
    responses. A late asset could then undo an explicit workspace selection.
    Only authenticated requests renew, approximately monthly; normal reads and
    public assets never write an unchanged authentication cookie.
    """
    now = int(utcnow().timestamp())
    issued = session.get('auth_cookie_issued_at')
    interval = int((SESSION_LIFETIME - RENEW_BELOW).total_seconds())
    if not session.permanent:
        session.permanent = True
    if type(issued) is not int or issued > now or now - issued >= interval:
        session['auth_cookie_issued_at'] = now


def legacy_cookie_valid(user):
    """Accept only the original signed-cookie lifetime during a 0156 upgrade."""
    raw = request.cookies.get(current_app.config['SESSION_COOKIE_NAME'])
    if not raw:
        return False
    signer = current_app.session_interface.get_signing_serializer(current_app)
    try:
        value = signer.loads(raw, max_age=int(LEGACY_COOKIE_MAX_AGE.total_seconds()))
        return (not value.get('central_session_token')
                and str(value.get('_user_id')) == str(user.id)
                and int(value.get('auth_version', 0)) == int(user.auth_version or 1))
    except Exception:
        return False


def renew_credential(token, user, *, store):
    """Renew within the caller's isolated authentication transaction only."""
    digest = token_digest(token)
    now = utcnow()
    if not digest:
        return
    users = User.__table__.c
    active_identity = select(users.id).where(users.id == user.id,
        users.auth_version == int(user.auth_version or 1), users.is_active.is_(True),
        users.access_status == 'ACTIVE').exists()
    store.execute(update(FederationLoginSession).where(
        FederationLoginSession.token_hash == digest,
        FederationLoginSession.user_id == user.id,
        FederationLoginSession.auth_version == int(user.auth_version or 1),
        FederationLoginSession.revoked_at.is_(None),
        FederationLoginSession.expires_at > now,
        FederationLoginSession.expires_at < now + RENEW_BELOW,
        active_identity).values(expires_at=now + SESSION_LIFETIME))
    store.commit()


def validate_healthcare_cookie(user, *, store):
    """Use one auth-owned connection for validation, migration and renewal."""
    if not account_entitled(user):
        forget_authentication()
        return False
    token = session.get('central_session_token')
    if token is None:
        if not legacy_cookie_valid(user):
            forget_authentication()
            return False
        expected_version = int(user.auth_version or 1)
        locked = lock_identity(store, user.id)
        if (not account_entitled(locked)
                or int(locked.auth_version or 1) != expected_version):
            forget_authentication()
            return False
        token = issue_credential(store, locked)
        store.commit()
        bind_central_credential(user, token)
        return True

    digest = token_digest(token)
    with store.no_autoflush:
        record = store.get(FederationLoginSession, digest) if digest else None
    if not credential_valid(record, user):
        forget_authentication()
        return False
    if record.expires_at < utcnow() + RENEW_BELOW:
        renew_credential(token, user, store=store)
    persist_browser_session()
    return True


def load_healthcare_user(user_id):
    """Authenticate before acquiring a business connection.

    Renewal used to borrow a second connection while the request held its User
    read transaction. Concurrent renewals could exhaust a bounded worker pool.
    This short auth transaction owns its reads and any credential write, closes,
    then returns a User attached to the ordinary request business session.
    """
    try:
        identity = int(user_id)
        expected_version = int(session.get('auth_version', 0))
    except (TypeError, ValueError):
        forget_authentication()
        return None
    with new_session('healthcare') as store:
        user = store.get(User, identity,
            options=[lazyload('*'), joinedload(User.sales_profile)])
        if (not account_entitled(user)
                or expected_version != int(user.auth_version or 1)):
            forget_authentication()
            return None
        if not validate_healthcare_cookie(user, store=store):
            return None
    after_validation = current_app.extensions.get('apex_after_auth_validation')
    if after_validation:
        after_validation()
    # Avoid eager-loading the shortcut collection and legacy permissions
    # for handoff requests. Keep other business views' loading policy.
    options = [lazyload(User.module_permissions)]
    if (request.blueprint in {"home", "workspaces", "federation"}
            or request.endpoint in {"auth.choose_workspace", "auth.enter_workspace"}):
        options = [lazyload('*'), joinedload(User.sales_profile)]
    user = db.session.get(User, identity, options=options)
    if (not account_entitled(user)
            or expected_version != int(user.auth_version or 1)):
        forget_authentication()
        return None
    return user


def clear_cookie_response(response):
    cookies = {('apex_healthcare_session', '/'), ('apex_healthcare_remember', '/'),
               ('apex_life_session', '/life'), ('apex_life_remember', '/life')}
    own_path = current_app.config.get('SESSION_COOKIE_PATH') or current_app.config.get('APPLICATION_ROOT') or '/'
    cookies.add((current_app.config['SESSION_COOKIE_NAME'], own_path))
    cookies.add((current_app.config.get('REMEMBER_COOKIE_NAME', 'remember_token'),
                 current_app.config.get('REMEMBER_COOKIE_PATH') or own_path))
    for name, path in sorted(cookies):
        response.delete_cookie(name, path=path,
            secure=bool(current_app.config.get('SESSION_COOKIE_SECURE')),
            httponly=True, samesite='Lax')
    response.headers['Clear-Site-Data'] = '"cache", "cookies", "storage"'
    response.headers['Cache-Control'] = 'no-store, private'
    return response
