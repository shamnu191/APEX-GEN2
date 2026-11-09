"""One current XLSX attempt per user; no growing processing backlog.

Admission is serialized by a short PostgreSQL transaction advisory lock. A
partial unique index is a second guard for new managed attempts. Legacy batches
are inspected too, but are never deleted, stamped, or automatically committed.
All helpers use the caller's shared session/transaction (no engine or thread).
"""
from __future__ import annotations
import hashlib
import uuid
from datetime import timedelta
from sqlalchemy import select, text, case, or_, and_, exists
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from .models import OpeningImportBatch as Batch, OpeningImportWorker as Worker
from .rules import OpeningValidationError

CODE_REVISION = '20261026_0100'
PROCESSING_STATES = frozenset({'QUEUED', 'VALIDATING', 'REVALIDATING', 'COMMIT_QUEUED', 'COMMITTING'})
RUNNING_STATES = frozenset({'VALIDATING', 'REVALIDATING', 'COMMITTING'})
ACTIVE_STATES = PROCESSING_STATES | {'VALID'}
TERMINAL_STATES = frozenset({'INVALID', 'FAILED', 'COMMITTED'})
WORKER_FRESH_SECONDS = 60
ABANDONED_SECONDS = 180
# A namespace-specific signed BIGINT, not a business reference/record identifier.
ADMISSION_LOCK = 0x415045584F504931


class AttemptConflict(OpeningValidationError):
    def __init__(self, batch_id=None):
        super().__init__('An Sales Orders import is already in progress. Finish or dismiss its validated preview before uploading another workbook.')
        self.batch_id = batch_id


class ImportBusy(OpeningValidationError):
    pass


def admission_gate():
    """Non-waiting, transaction-scoped: never create a second waiting upload."""
    acquired = db.session.execute(text('SELECT pg_try_advisory_xact_lock(:key)'),
                                  {'key': ADMISSION_LOCK}).scalar_one()
    if not acquired:
        raise ImportBusy('Import acceptance is temporarily busy. No new attempt was accepted. Check current status and try again.')


def acceptance_pending(user_id, request_key):
    """Resolve a lost HTTP response without mistaking an uncommitted accept for absence."""
    try:
        key = str(uuid.UUID(str(request_key)))
    except (ValueError, TypeError, AttributeError):
        raise OpeningValidationError('Invalid upload request identity.') from None
    digest = hashlib.sha256(f'{user_id}:{key}'.encode()).digest()
    acquired = db.session.execute(text('SELECT pg_try_advisory_xact_lock(:key)'),
        {'key': int.from_bytes(digest[:8], 'big', signed=True)}).scalar_one()
    return not acquired


def active_statement(user_id, *, exclude_id=None):
    stmt = select(Batch).where(Batch.created_by == int(user_id), Batch.source_kind == 'XLSX',
        Batch.dismissed_at.is_(None), Batch.state.in_(ACTIVE_STATES))
    if exclude_id is not None:
        stmt = stmt.where(Batch.id != int(exclude_id))
    # A running transaction is more important than a legacy ready preview.
    return stmt.order_by(case((Batch.state.in_(PROCESSING_STATES), 0), else_=1), Batch.id.desc()).limit(1)


def current_attempt(user_id):
    return db.session.execute(active_statement(user_id)).scalar_one_or_none()


def require_slot(owner_id, *, batch=None):
    """Called before changing a batch into a worker-executable state.

    This deployment has one supervised import executor. A different user's
    ready preview does not occupy processing capacity; any actual in-flight
    workbook does. Admission returns busy instead of appending to a backlog.
    """
    admission_gate()
    if batch is not None and batch.dismissed_at is not None:
        raise OpeningValidationError('This upload attempt was closed. Select the workbook again for a fresh attempt.')
    other = db.session.execute(active_statement(owner_id, exclude_id=batch.id if batch else None)).scalar_one_or_none()
    if other is not None:
        raise AttemptConflict(other.id)
    stmt = select(Batch.id).where(Batch.source_kind == 'XLSX', Batch.state.in_(PROCESSING_STATES))
    if batch is not None:
        stmt = stmt.where(Batch.id != batch.id)
    if db.session.execute(stmt.limit(1)).scalar_one_or_none() is not None:
        raise ImportBusy('Import processing is temporarily busy. No new work was added. Try again when the current processing finishes.')
    alive = db.session.execute(select(Worker.id).where(
        Worker.code_revision == CODE_REVISION,
        Worker.last_seen_at >= utcnow() - timedelta(seconds=WORKER_FRESH_SECONDS))
        .order_by(Worker.last_seen_at.desc()).limit(1)).scalar_one_or_none()
    if alive is None:
        raise ImportBusy('Import worker is unavailable. No new work was accepted. Admin must start the matching supervised import worker and check its heartbeat.')
    if batch is not None:
        batch.single_attempt = True


def ensure_not_closed(batch):
    if batch.dismissed_at is not None:
        raise OpeningValidationError('This upload attempt was closed. Start a new upload; its saved audit record cannot be reused.')


def dismiss_attempt(batch, *, actor):
    """Requires the caller's NOWAIT row lock. No staging/business deletion."""
    if batch.dismissed_at is not None:
        return batch
    if batch.state in PROCESSING_STATES:
        raise OpeningValidationError('This import is still processing. Closing the page is safe, but its outcome must be resolved before a new attempt.')
    if batch.state == 'VALID':
        batch.state = 'FAILED'
        batch.error_code = 'PREVIEW_DISMISSED'
        batch.error_summary = 'The validated preview was explicitly dismissed without importing business records.'
        batch.completed_at = utcnow()
    elif batch.state not in TERMINAL_STATES:
        raise OpeningValidationError('This attempt cannot be dismissed until its state is resolved.')
    batch.dismissed_at = utcnow()
    batch.dismissed_by = actor.id
    batch.updated_at = utcnow()
    batch.version += 1  # fence an earlier confirmation tab/token
    add_audit_event(module='operations', action='order_import_dismissed', entity_type='OpeningImportBatch',
        entity_id=batch.id, reference=batch.reference, actor_id=actor.id,
        summary='Upload display closed; canonical business data and import evidence retained.',
        metadata={'state': batch.state})
    return batch


def _live_owner_exists(batch, now):
    # Do not ignore an older-code worker during a rolling deployment. Match the
    # exact attempt token, not another worker's global heartbeat.
    stmt = select(Worker.id).where(Worker.current_batch_id == batch.id,
        Worker.last_seen_at >= now - timedelta(seconds=ABANDONED_SECONDS))
    if batch.lease_token:
        stmt = stmt.where(Worker.lease_token == batch.lease_token)
    return db.session.execute(stmt.limit(1)).scalar_one_or_none() is not None


def recovery_allowed(batch):
    if batch.state not in PROCESSING_STATES:
        return False
    now = utcnow()
    since = batch.updated_at or batch.queued_at or batch.created_at
    if since is None or since > now - timedelta(seconds=ABANDONED_SECONDS):
        return False
    if batch.lease_until is not None and batch.lease_until >= now:
        return False
    return not _live_owner_exists(batch, now)


def recover_attempt(batch, *, actor_id=None):
    """Only under a held batch row lock, after lease AND heartbeat checks.

    A worker inside final commit holds this same row lock. A stale chunk worker
    must acquire it and recheck its token before writing again. Thus a recovered
    attempt cannot later change business data. No queued COMMIT is replayed.
    """
    if not recovery_allowed(batch):
        return False
    batch.state = 'FAILED'
    batch.lease_token = None
    batch.lease_until = None
    batch.error_code = 'INTERRUPTED_ATTEMPT'
    batch.error_summary = ('This interrupted attempt was closed after its lease expired, no live owner heartbeat was found, '
                           'and its transaction lock was acquired. Review the workbook and start a new attempt. No automatic commit was run.')
    batch.completed_at = utcnow()
    batch.updated_at = utcnow()
    batch.version += 1
    add_audit_event(module='operations', action='order_import_abandoned', entity_type='OpeningImportBatch',
        entity_id=batch.id, reference=batch.reference, actor_id=actor_id or batch.created_by,
        summary='Abandoned import fenced after locked lease/heartbeat verification; audit and staging retained.',
        metadata={'previous_operation': batch.job_operation})
    return True


def recover_abandoned(limit=10):
    """Bounded worker housekeeping, never a bulk status rewrite or auto-commit."""
    now = utcnow()
    heartbeat = exists(select(Worker.id).where(Worker.current_batch_id == Batch.id,
        Worker.last_seen_at >= now - timedelta(seconds=ABANDONED_SECONDS),
        or_(Batch.lease_token.is_(None), Worker.lease_token == Batch.lease_token)))
    rows = db.session.execute(select(Batch).where(Batch.source_kind == 'XLSX',
        Batch.state.in_(PROCESSING_STATES),
        or_(Batch.lease_until.is_(None), Batch.lease_until < now),
        or_(Batch.updated_at <= now - timedelta(seconds=ABANDONED_SECONDS),
            and_(Batch.updated_at.is_(None), Batch.created_at <= now - timedelta(seconds=ABANDONED_SECONDS))),
        ~heartbeat).order_by(Batch.id).limit(limit).with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)).scalars()
    recovered = 0
    for row in rows:
        recovered += int(recover_attempt(row))
    return recovered
