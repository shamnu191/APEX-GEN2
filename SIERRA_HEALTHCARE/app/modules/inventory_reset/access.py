"""Central administrator and short-lived, session-bound reset authorization.

Only password verification issues a grant. A signed diagnostic or a client
checkbox never authorizes either reset mode. No password is stored or logged.
"""
from __future__ import annotations

from datetime import timedelta
import hashlib
import hmac
import json
import re
import secrets
from uuid import UUID

from flask import current_app, has_request_context, session
from flask_login import current_user
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import func, select, text
from sqlalchemy.orm import lazyload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import AuditEvent, User
from SIERRA_HEALTHCARE.app.core.security import verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.independent.database import database_identity, target
from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key

GRANT_MAX_AGE = 300
REAUTH_FAILURE_LIMIT = 5
REAUTH_WINDOW_MINUTES = 15
MODE_LABELS = {
    'INVENTORY_ONLY': 'Inventory Only Reset (Historical)',
    'COMPLETE_OPERATIONS': 'Complete Healthcare Data Reset',
}
CONFIRMATIONS = {'COMPLETE_OPERATIONS': 'RESET ALL HEALTHCARE DATA'}



class ResetAccessError(ValueError):
    def __init__(self, message, status=403, code='reset_access_denied'):
        super().__init__(message)
        self.status = status
        self.status_code = status
        self.code = code


def reset_mode(value):
    if value != 'COMPLETE_OPERATIONS':
        raise ResetAccessError('Only the reviewed Complete Healthcare Data Reset is available.', 400, 'invalid_reset_mode')
    return value


def _positive_id(value, label):
    raw = str(value) if not isinstance(value, bool) else ''
    if not re.fullmatch(r'[1-9][0-9]{0,18}', raw) or int(raw) > 9223372036854775807:
        raise ResetAccessError(f'A valid {label} identity is required.', 400, 'invalid_identity')
    return int(raw)


def session_auth_version():
    raw = session.get('auth_version') if has_request_context() else None
    if isinstance(raw, bool) or not re.fullmatch(r'[1-9][0-9]{0,9}', str(raw or '')):
        raise ResetAccessError('Your authentication has expired. Sign in again.', 401, 'authentication_expired')
    return int(raw)


def require_inventory_reset_admin(actor_id=None, auth_version=None, *, lock=False):
    """Requery central Healthcare identity; never trust a role sent by the client."""
    if not has_request_context() or not current_user.is_authenticated:
        raise ResetAccessError('Sign in as an authorized central administrator.', 401, 'authentication_required')
    if target() != 'healthcare':
        raise ResetAccessError('This maintenance operation is available only in Sierra Healthcare.', 403, 'wrong_workspace')
    supplied_actor = _positive_id(actor_id if actor_id is not None else current_user.id, 'administrator')
    if supplied_actor != _positive_id(current_user.id, 'signed-in administrator'):
        raise ResetAccessError('The reset authorization belongs to another administrator.')
    version = session_auth_version()
    if auth_version is not None and version != _positive_id(auth_version, 'authentication version'):
        raise ResetAccessError('Your authentication has changed. Sign in again.', 401, 'authentication_expired')
    statement = select(User).options(lazyload('*')).where(User.id == supplied_actor).execution_options(populate_existing=True)
    if lock:
        statement = statement.with_for_update(read=True, of=User)
    actor = db.session.scalar(statement)
    if not actor or not actor.is_active or not actor.is_admin or actor.access_status != 'ACTIVE':
        raise ResetAccessError('Only an active central ERP administrator may use Inventory & Operational Reset.')
    if actor.must_change_password or int(actor.auth_version or 0) != version:
        raise ResetAccessError('Your authentication has changed. Sign in again and complete any required password change.', 401, 'authentication_expired')
    return actor


def _identity():
    if target() != 'healthcare' or db.engine.dialect.name != 'postgresql':
        raise ResetAccessError('A verified Sierra Healthcare PostgreSQL database is required.', 503, 'database_identity_unavailable')
    try:
        instance = database_identity(db.session.connection(), 'healthcare')
    except Exception:
        raise ResetAccessError('Healthcare database identity could not be verified. Execution is blocked.', 503, 'database_identity_unavailable') from None
    return str(instance)


def _serializer():
    secret = business_signing_key()
    if not secret or len(secret) < 16:
        raise ResetAccessError('Secure reset authorization is not configured.', 503, 'authorization_unavailable')
    return URLSafeTimedSerializer(secret, salt='apex-healthcare-reset-0197-v1')


def _scope(*, snapshot_digest, backup_id, request_key, mode):
    if not isinstance(snapshot_digest, str) or not re.fullmatch(r'[a-f0-9]{64}', snapshot_digest):
        raise ResetAccessError('Run and review a current reset diagnostic first.', 400, 'invalid_preflight')
    if not isinstance(request_key, str) or len(request_key) > 64:
        raise ResetAccessError('A valid reset operation identity is required.', 400, 'invalid_request_key')
    try:
        parsed = UUID(request_key)
    except (TypeError, ValueError, AttributeError):
        raise ResetAccessError('A valid reset operation identity is required.', 400, 'invalid_request_key') from None
    if str(parsed) != request_key:
        raise ResetAccessError('A canonical reset operation identity is required.', 400, 'invalid_request_key')
    if backup_id is None:
        raise ResetAccessError('A restore-verified full Healthcare database backup is required.', 409, 'verified_backup_required')
    return {
        'mode': reset_mode(mode), 'snapshot_digest': snapshot_digest,
        'backup_id': str(_positive_id(backup_id, 'backup')),
        'request_key': request_key,
    }


def _session_binding():
    nonce = session.get('_inventory_reset_nonce')
    if not isinstance(nonce, str) or len(nonce) < 32:
        raise ResetAccessError('Fresh administrator authentication is required.', 403, 'reauthentication_required')
    # Raw central credentials never appear in a browser-readable grant or audit.
    value = [str(session.get('_user_id', '')), str(session.get('_id', '')),
             str(session.get('central_session_token', '')), nonce]
    return hashlib.sha256(json.dumps(value, separators=(',', ':')).encode()).hexdigest()


def issue_execution_grant(*, actor_id, auth_version, snapshot_digest, backup_id,
                          request_key, mode, password):
    scope = _scope(snapshot_digest=snapshot_digest, backup_id=backup_id,
                   request_key=request_key, mode=mode)
    serializer = _serializer()
    # Backup proof has already been validated against the current snapshot.
    # The execution transaction validates the full artifact again.
    # Do not accidentally commit an unrelated caller's pending business changes.
    if db.session.new or db.session.dirty or db.session.deleted:
        raise ResetAccessError('Finish the current database operation before reauthenticating.', 409, 'transaction_pending')
    db.session.rollback()
    actor = require_inventory_reset_admin(actor_id, auth_version)
    if db.engine.dialect.name != 'postgresql':
        raise ResetAccessError('PostgreSQL reset authorization is unavailable.', 503, 'authorization_unavailable')
    lock_key = int.from_bytes(hashlib.sha256(f'apex-reset-reauth:{actor.id}'.encode()).digest()[:8], 'big') & 0x7fffffffffffffff
    db.session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': lock_key})
    actor = require_inventory_reset_admin(actor_id, auth_version, lock=True)
    since = utcnow() - timedelta(minutes=REAUTH_WINDOW_MINUTES)
    failures = int(db.session.scalar(select(func.count(AuditEvent.id)).where(
        AuditEvent.actor_id == actor.id, AuditEvent.module == 'inventory_reset',
        AuditEvent.action == 'reset_reauthentication_failed', AuditEvent.created_at >= since)) or 0)
    if failures >= REAUTH_FAILURE_LIMIT:
        db.session.rollback()
        raise ResetAccessError('Too many unsuccessful password checks. Try again after 15 minutes.', 429, 'reauthentication_rate_limit')
    if not isinstance(password, str) or not 1 <= len(password) <= 256 or not verify_current_password(actor, password):
        add_audit_event(module='inventory_reset', action='reset_reauthentication_failed', actor_id=actor.id,
            entity_type='user', entity_id=actor.id,
            summary='Administrator password verification for Healthcare reset was unsuccessful.',
            metadata={'mode': scope['mode']})
        db.session.commit()  # security attempt only; no reset has been performed
        raise ResetAccessError('Current administrator password verification failed. No reset was executed.', 403, 'reauthentication_failed')
    instance_id = _identity()
    actor_value, version = str(actor.id), int(actor.auth_version)
    add_audit_event(module='inventory_reset', action='reset_reauthenticated', actor_id=actor.id,
        entity_type='user', entity_id=actor.id,
        summary='Administrator reauthenticated for a reviewed Healthcare reset.',
        metadata={'mode': scope['mode'], 'snapshot_digest': snapshot_digest,
                  'backup_id': scope['backup_id'], 'request_key': request_key})
    db.session.commit()
    session['_inventory_reset_nonce'] = secrets.token_urlsafe(32)
    claims = {**scope, 'v': 1, 'workspace': 'healthcare', 'instance_id': instance_id,
              'actor_id': actor_value, 'auth_version': version, 'session_binding': _session_binding()}
    return {'authorization_grant': serializer.dumps(claims), 'expires_in': GRANT_MAX_AGE,
            'mode': scope['mode'], 'request_key': request_key}


def verify_execution_grant(grant, *, actor_id, auth_version, snapshot_digest,
                           backup_id, request_key, mode):
    """Called by the authoritative executor, not just by its HTTP route."""
    actor = require_inventory_reset_admin(actor_id, auth_version)
    scope = _scope(snapshot_digest=snapshot_digest, backup_id=backup_id,
                   request_key=request_key, mode=mode)
    if not isinstance(grant, str) or not 1 <= len(grant) <= 4096:
        raise ResetAccessError('Fresh administrator authentication is required.', 403, 'reauthentication_required')
    try:
        claims = _serializer().loads(grant, max_age=GRANT_MAX_AGE)
    except SignatureExpired:
        raise ResetAccessError('Administrator authentication expired. Verify your password again.', 409, 'reauthentication_expired') from None
    except BadSignature:
        raise ResetAccessError('Reset authorization is invalid. Verify your password again.', 403, 'invalid_authorization') from None
    expected = {**scope, 'v': 1, 'workspace': 'healthcare', 'instance_id': _identity(),
                'actor_id': str(actor.id), 'auth_version': int(actor.auth_version),
                'session_binding': _session_binding()}
    if not isinstance(claims, dict) or not hmac.compare_digest(
            json.dumps(claims, sort_keys=True, separators=(',', ':')),
            json.dumps(expected, sort_keys=True, separators=(',', ':'))):
        raise ResetAccessError('The authorization does not match this administrator session, reset mode, optional backup or reviewed snapshot.', 403, 'authorization_scope_mismatch')
    return claims


validate_execute_authorization = verify_execution_grant
