"""Private, restore-proven full Healthcare backup evidence.

Browser endpoints can read evidence, never manufacture it. The separate CLI
creates a full PostgreSQL dump and actually rehearses its restore before this
module registers evidence. No backup function executes an inventory reset.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
from uuid import UUID

from flask import current_app
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

METHOD = 'PG_DUMP_FULL_RESTORE_REHEARSAL_V1'
MODES = frozenset({'INVENTORY_ONLY', 'COMPLETE_OPERATIONS'})
MAX_BACKUP_AGE = timedelta(hours=1)
APP_ROOT = Path(__file__).resolve().parents[4]


class BackupVerificationError(ValueError):
    def __init__(self, message, code='backup_unverified'):
        super().__init__(message)
        self.code = code


def _utc(value):
    if not isinstance(value, datetime):
        raise BackupVerificationError('Backup timestamps are invalid.')
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _stamp(value):
    return _utc(value).isoformat(timespec='microseconds')


def canonical_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _setting(name):
    return current_app.config.get(name) or os.getenv(name, '')


def private_backup_root(*, create=False):
    raw = _setting('INVENTORY_RESET_BACKUP_DIR')
    if not raw:
        raise BackupVerificationError('Private backup storage is not configured. Follow the administrator backup verification guide.', 'backup_unavailable')
    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        raise BackupVerificationError('The backup directory must be an absolute private path outside the application.', 'backup_unavailable')
    # Resolve no symlinks, including an ancestor redirect into static/uploads.
    for component in (path, *path.parents):
        if component.is_symlink():
            raise BackupVerificationError('Backup storage cannot use a symlink.', 'backup_unavailable')
    path = path.resolve()
    if path == APP_ROOT or APP_ROOT in path.parents:
        raise BackupVerificationError('Backup storage must be outside the complete application/source directory.', 'backup_unavailable')
    if create:
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not path.is_dir():
        raise BackupVerificationError('The configured private backup directory is unavailable.', 'backup_unavailable')
    info = path.stat()
    if os.name != 'nt' and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
        raise BackupVerificationError('Backup storage must be owned by the application operator and private (0700).', 'backup_unavailable')
    if os.name == 'nt':
        # Windows ACLs cannot be inferred from the POSIX permission emulation.
        # A private service-account directory remains mandatory; the CLI checks
        # and applies the owner-only ACL when creating each generated run folder.
        if path.drive.startswith('\\\\'):
            raise BackupVerificationError('Backup verification requires a private local directory, not a network share.', 'backup_unavailable')
    return path


def _artifact_path(row):
    root = private_backup_root()
    path = Path(row.artifact_path)
    if not path.is_absolute() or path.is_symlink() or any(p.is_symlink() for p in path.parents):
        raise BackupVerificationError('The verified backup artifact is no longer a private regular file.', 'backup_artifact_changed')
    resolved = path.resolve()
    if root not in resolved.parents or resolved.suffix != '.dump':
        raise BackupVerificationError('The backup artifact is outside the authorized private storage.', 'backup_artifact_changed')
    try:
        info = resolved.stat()
    except OSError:
        raise BackupVerificationError('The verified backup artifact is missing or unreadable.', 'backup_artifact_missing') from None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != row.artifact_size or info.st_size < 32:
        raise BackupVerificationError('The verified backup artifact changed or is incomplete.', 'backup_artifact_changed')
    if os.name != 'nt' and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
        raise BackupVerificationError('The backup artifact permissions are not private.', 'backup_artifact_changed')
    return resolved


def file_digest(path):
    digest = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
    try:
        with os.fdopen(os.open(path, flags), 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise BackupVerificationError('The backup artifact is not a regular file.')
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise BackupVerificationError('The backup artifact changed during verification.', 'backup_artifact_changed')
    except OSError:
        raise BackupVerificationError('The verified backup artifact is missing or unreadable.', 'backup_artifact_missing') from None
    return digest.hexdigest()


def target_identity(session):
    """Read the actual configured Healthcare connection, never a Life fallback."""
    if current_app.config.get('APPLICATION_WORKSPACE') != 'healthcare':
        raise BackupVerificationError('Inventory reset backups belong only to Sierra Healthcare.', 'wrong_workspace')
    if session.get_bind().dialect.name != 'postgresql':
        raise BackupVerificationError('Verified Healthcare PostgreSQL is required.', 'wrong_database')
    row = session.execute(text('SELECT current_database() AS database, current_user AS username')).mappings().one()
    configured = make_url(current_app.config['SQLALCHEMY_DATABASE_URI'])
    if row['database'] != configured.database:
        raise BackupVerificationError('The active database differs from the configured Healthcare target.', 'wrong_database')
    if session.scalar(text("SELECT to_regclass('public.alembic_version_life')")) is not None:
        raise BackupVerificationError('The target contains Sierra Life migration identity.', 'wrong_database')
    if session.scalar(text("SELECT to_regclass('public.apex_database_identity')")) is None:
        raise BackupVerificationError('The Healthcare database identity is missing.', 'wrong_database')
    identity = session.execute(text('SELECT workspace, instance_id::text FROM public.apex_database_identity WHERE id=1')).mappings().one_or_none()
    if not identity or identity['workspace'] != 'healthcare':
        raise BackupVerificationError('The database workspace identity is not Healthcare.', 'wrong_database')
    try:
        UUID(identity['instance_id'])
    except (TypeError, ValueError):
        raise BackupVerificationError('The Healthcare database identity is invalid.', 'wrong_database') from None
    expected = _setting('HEALTHCARE_EXPECTED_DATABASE')
    if expected and row['database'] != expected:
        raise BackupVerificationError('The database differs from the configured expected Healthcare database.', 'wrong_database')
    return {'workspace': 'healthcare', 'database': row['database'], 'instance_id': identity['instance_id']}


def _proof_payload(row):
    return {key: getattr(row, key) for key in (
        'reference', 'workspace', 'mode', 'scope_version', 'database_name', 'database_instance_id',
        'preflight_digest', 'operator_id', 'operator_auth_version', 'artifact_path',
        'artifact_sha256', 'artifact_size', 'verification_method', 'schema_fingerprint', 'proof', 'status'
    )} | {'created_at': _stamp(row.created_at), 'verified_at': _stamp(row.verified_at), 'expires_at': _stamp(row.expires_at)}


def sign_evidence(row):
    key = str(current_app.config.get('SECRET_KEY') or '')
    if len(key) < 16:
        raise BackupVerificationError('Secure backup evidence signing is unavailable.', 'backup_unavailable')
    derived = hmac.new(key.encode(), b'apex-healthcare-reset-backup-evidence-v1', hashlib.sha256).digest()
    return hmac.new(derived, canonical_digest(_proof_payload(row)).encode(), hashlib.sha256).hexdigest()


def _validate_record(session, row, identity, preflight_digest, *, mode, scope_version=None, check_hash=True):
    if mode not in MODES or row is None:
        raise BackupVerificationError('Select a valid verified backup for the explicit reset mode.')
    if row.status != 'VERIFIED' or row.verification_method != METHOD:
        raise BackupVerificationError('A completed full-database restore verification is required.')
    actual = target_identity(session)
    if actual != identity or row.workspace != 'healthcare' or row.database_name != actual['database'] or row.database_instance_id != actual['instance_id']:
        raise BackupVerificationError('The backup belongs to a different Healthcare database identity.', 'backup_identity_mismatch')
    if row.mode != mode or (scope_version is not None and str(row.scope_version) != str(scope_version)):
        raise BackupVerificationError('The backup was verified for a different reset mode or scope version.', 'backup_scope_mismatch')
    if row.preflight_digest != preflight_digest or not re.fullmatch(r'[0-9a-f]{64}', str(preflight_digest)):
        raise BackupVerificationError('The inventory/operational snapshot changed. Run diagnostics and verify a new backup.', 'backup_snapshot_stale')
    now = datetime.now(timezone.utc)
    if (_utc(row.created_at) > now + timedelta(seconds=30) or _utc(row.verified_at) < _utc(row.created_at)
            or _utc(row.verified_at) > now + timedelta(seconds=30) or now >= _utc(row.expires_at)
            or now - _utc(row.created_at) >= MAX_BACKUP_AGE or _utc(row.expires_at) - _utc(row.created_at) > MAX_BACKUP_AGE):
        raise BackupVerificationError('Backup verification expired or has invalid timing. Verify a fresh full backup.', 'backup_expired')
    from SIERRA_HEALTHCARE.app.core.models import User
    operator = session.get(User, row.operator_id)
    if not operator or not operator.is_admin or not operator.is_active or operator.access_status != 'ACTIVE' or operator.must_change_password or operator.auth_version != row.operator_auth_version:
        raise BackupVerificationError('The backup operator authorization changed. Verify a fresh backup.', 'backup_operator_invalid')
    if not hmac.compare_digest(str(row.proof_hmac or ''), sign_evidence(row)):
        raise BackupVerificationError('Backup verification evidence is invalid or was modified.', 'backup_evidence_invalid')
    proof = row.proof or {}
    if proof.get('full_database') is not True or proof.get('restore_verified') is not True or proof.get('schema_match') is not True or proof.get('data_match') is not True or proof.get('sequences_match') is not True:
        raise BackupVerificationError('The backup has no complete restore-rehearsal proof.', 'backup_evidence_invalid')
    artifact = _artifact_path(row)
    if check_hash and not hmac.compare_digest(file_digest(artifact), row.artifact_sha256):
        raise BackupVerificationError('The verified backup artifact checksum changed. Execution is blocked.', 'backup_artifact_changed')
    return row


def validate_backup(session, backup_id, identity, preflight_digest, *, mode=None, scope_version=None):
    """Fail closed; called again under the reset transaction's maintenance lock."""
    from .models import InventoryResetBackup
    if isinstance(backup_id, bool) or not str(backup_id).isdigit() or not 0 < int(backup_id) < 2**63:
        raise BackupVerificationError('Select a verified full Healthcare database backup.')
    row = session.scalar(select(InventoryResetBackup).where(InventoryResetBackup.id == int(backup_id)))
    return _validate_record(session, row, identity, preflight_digest, mode=mode, scope_version=scope_version, check_hash=True)


def list_verified_backups(session, identity, preflight_digest, mode, scope_version=None):
    """Public projection contains no local path, credential, signing key or proof body."""
    from .models import InventoryResetBackup
    from SIERRA_HEALTHCARE.app.core.models import User
    if mode not in MODES:
        raise BackupVerificationError('Select a reset mode before reviewing backup verification.', 'mode_required')
    try:
        private_backup_root()
        target_identity(session)
    except BackupVerificationError as exc:
        return {'available': False, 'reason': str(exc), 'records': []}
    rows = list(session.scalars(select(InventoryResetBackup).where(
        InventoryResetBackup.workspace == 'healthcare', InventoryResetBackup.mode == mode,
        InventoryResetBackup.database_instance_id == identity['instance_id']).order_by(InventoryResetBackup.id.desc()).limit(20)))
    operator_ids = {row.operator_id for row in rows}
    operators = {user.id: user.username for user in session.scalars(select(User).where(User.id.in_(operator_ids)))} if operator_ids else {}
    records = []
    for row in rows:
        eligible, reason = True, ''
        try:
            _validate_record(session, row, identity, preflight_digest, mode=mode, scope_version=scope_version, check_hash=False)
        except BackupVerificationError as exc:
            eligible, reason = False, str(exc)
        records.append({'id': str(row.id), 'reference': row.reference, 'status': row.status,
            'workspace': row.workspace, 'mode': row.mode, 'scope_version': row.scope_version,
            'database_name': row.database_name, 'database_instance_id': row.database_instance_id,
            'operator_id': str(row.operator_id), 'operator_name': operators.get(row.operator_id, 'Administrator'),
            'created_at': _stamp(row.created_at), 'verified_at': _stamp(row.verified_at), 'expires_at': _stamp(row.expires_at),
            'verification_method': row.verification_method, 'artifact_size': row.artifact_size,
            'eligible': eligible, 'reason': reason,
            'integrity_note': 'Private artifact checksum is rechecked before execution.'})
    return {'available': True, 'reason': '' if records else 'No restore-verified backup is registered for this reset mode. Run the secured administrator backup verification command.', 'records': records}
