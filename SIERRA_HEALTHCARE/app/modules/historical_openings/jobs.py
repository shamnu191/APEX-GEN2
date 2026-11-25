"""Durable imports on the existing PostgreSQL staging model.

Requests only accept bytes / enqueue commands. A standalone supervised process
executes this module; no Flask-request thread is spawned. A lease plus a locked
batch row fences each staging write. Final business changes and COMMITTED state
share ONE transaction. SKIP LOCKED never skips canonical business-line validation.
"""
from __future__ import annotations
import hashlib
import json
import logging
import os
import time
import uuid
from contextlib import contextmanager
from datetime import timedelta
from tempfile import SpooledTemporaryFile
from sqlalchemy import select, insert, update, delete, func, or_, and_, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import DBAPIError, IntegrityError
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from .models import (OpeningImportBatch as Batch, OpeningImportRow as Stage,
    OpeningImportFileChunk as FileChunk, OpeningImportWorker as Worker,
    OpeningImportInvoiceSelection as Selection)
from .rules import OpeningValidationError, MAX_IMPORT_BYTES, CHUNK_SIZE
from .importing import (iter_workbook, chunks_iter, _fingerprint, _evaluate_chunk,
    _duplicates, summary_for, _source, _staged_chunks, RELATION_FIELDS,
    _policy, commit_batch, validate_penalty_parents, bulk_stage_update)

LOG = logging.getLogger('apex.order_import')
CHUNK_BYTES = 256 * 1024
LEASE_SECONDS = 180
MAX_ATTEMPTS = 3
QUEUED_STATES = frozenset({'QUEUED', 'COMMIT_QUEUED'})
RUNNING_STATES = frozenset({'VALIDATING', 'REVALIDATING', 'COMMITTING'})
BUSY_STATES = QUEUED_STATES | RUNNING_STATES
from .attempts import (CODE_REVISION, require_slot, ensure_not_closed, recover_abandoned)


class LeaseLost(OpeningValidationError):
    pass


def safe_error(exc):
    """Never return DB SQL/credentials or full uploaded cells to a browser/log."""
    state = getattr(getattr(exc, 'orig', None), 'sqlstate', None)
    if state in {'55P03', '40P01', '40001'}:
        return 'DATABASE_CONFLICT', 'Database lock/conflict interrupted this import. Revalidate before confirming again.'
    if state == '57014':
        return 'DATABASE_TIMEOUT', 'Database operation timed out. The job did not finish; check its state before retrying.'
    if state in {'42P01', '42703'}:
        return 'SCHEMA_MISSING', 'Required import schema is missing. Admin must verify the migration chain through 20261026_0100.'
    if isinstance(exc, OpeningValidationError):
        return 'VALIDATION_ERROR', str(exc)[:1600]
    if isinstance(exc, IntegrityError):
        return 'CONCURRENT_CHANGE', 'A canonical constraint rejected the import. Revalidate changed PO lines; no partial business transaction was committed.'
    return 'IMPORT_ERROR', 'Import could not complete. Admin should review the job stage/error code in application logs; do not assume an uncertain commit failed.'


def transaction_limits(*, session=None, worker=False):
    session = session if session is not None else db.session
    if worker:
        query_ms = int(os.getenv('IMPORT_STATEMENT_TIMEOUT_MS', '60000'))
    else:
        from .request_imports import _import_statement_timeout_ms
        query_ms = _import_statement_timeout_ms()
    # Bounded waits, not an increased browser/proxy request timeout.
    session.execute(text("SELECT set_config('lock_timeout', :lock, true), set_config('statement_timeout', :query, true)"),
        {'lock': '5000ms', 'query': f'{max(1000, min(query_ms, 300000))}ms'})


def require_import_actor(actor_id):
    actor = db.session.get(User, int(actor_id), populate_existing=True)
    if actor is None or not actor.is_active or not module_permissions(actor, 'operations_order_tracking').edit:
        raise OpeningValidationError('Import authorization is no longer active. No business import is permitted.')
    if scope_for_user(actor).restricted:
        raise OpeningValidationError('Bulk Sales Orders import is not available to this Sales-scoped account.')
    return actor


def mutable_batch(batch):
    ensure_not_closed(batch)
    if batch.state in BUSY_STATES:
        raise OpeningValidationError('This job is processing. Reopen its status; do not edit or submit it twice.')
    if batch.state == 'COMMITTED':
        raise OpeningValidationError('Committed imports are immutable. Use the authorized correction workflow.')


def enqueue_upload(stream, *, filename, actor, request_key):
    raise OpeningValidationError('The worker import protocol is retired. Use the request-driven upload screen.')
    """Accept bounded source chunks and one idempotent job in caller transaction."""
    accepted_at = time.monotonic()
    try:
        key = str(uuid.UUID(str(request_key)))
    except (ValueError, TypeError, AttributeError):
        raise OpeningValidationError('A valid upload request key is required. Reload the import workspace.') from None
    transaction_limits()
    # A short, transaction-scoped key lock avoids concurrent same-key acceptance.
    digest = hashlib.sha256(f'{actor.id}:{key}'.encode()).digest()
    lock_key = int.from_bytes(digest[:8], 'big', signed=True)
    acquired = db.session.execute(text('SELECT pg_try_advisory_xact_lock(:key)'), {'key': lock_key}).scalar_one()
    if not acquired:
        raise OpeningValidationError('This upload request is already being accepted. Check the current import status before retrying with the same request.')
    previous = db.session.execute(select(Batch).where(Batch.created_by == actor.id, Batch.request_key == key)).scalar_one_or_none()
    batch = previous
    if batch is None:
        require_slot(actor.id)
        batch = Batch(single_attempt=True, reference=next_reference('OPI'), file_name=str(filename or 'upload.xlsx').replace('\\','/').rsplit('/',1)[-1][:240],
            file_sha256='0'*64, state='QUEUED', source_kind='XLSX', request_key=key,
            job_operation='VALIDATE', job_actor_id=actor.id, created_by=actor.id,
            queued_at=utcnow(), updated_at=utcnow(), summary={}, timings={})
        db.session.add(batch)
        db.session.flush()
    hasher = hashlib.sha256()
    total = ordinal = 0
    pending = []
    while True:
        content = stream.read(CHUNK_BYTES)
        if not content:
            break
        if ordinal == 0 and not content.startswith(b'PK'):
            raise OpeningValidationError('Upload file could not be read as an XLSX archive.')
        total += len(content)
        if total > MAX_IMPORT_BYTES:
            raise OpeningValidationError('Maximum Sales Orders workbook size is 50 MB.')
        hasher.update(content)
        if previous is None:
            pending.append({'batch_id':batch.id, 'ordinal':ordinal, 'content':content})
            if len(pending) >= 8:
                db.session.execute(insert(FileChunk), pending)
                pending.clear()
        ordinal += 1
    if total == 0:
        raise OpeningValidationError('Choose a non-empty XLSX workbook.')
    fingerprint = hasher.hexdigest()
    if previous is not None:
        ensure_not_closed(previous)
        if previous.file_sha256 != fingerprint:
            raise OpeningValidationError('This request key belongs to a different workbook. Select the changed file as a new upload.')
        return previous, True
    if pending:
        db.session.execute(insert(FileChunk), pending)
    batch.file_sha256 = fingerprint
    batch.input_bytes = total
    batch.timings = {'SOURCE_STORAGE':round((time.monotonic()-accepted_at)*1000,3)}
    LOG.info('order_import_received_file batch_id=%s bytes=%s source_storage_ms=%s',batch.id,total,batch.timings['SOURCE_STORAGE'])
    add_audit_event(module='operations', action='order_import_accepted', entity_type='OpeningImportBatch',
        entity_id=batch.id, reference=batch.reference, actor_id=actor.id,
        summary='Sales Orders upload durably accepted; awaiting worker validation.',
        metadata={'bytes':total, 'sha256':fingerprint, 'request_key':key})
    return batch, False


def enqueue_command(batch, *, actor, operation, expected_version=None):
    raise OpeningValidationError('The worker import protocol is retired. Use the request-driven upload screen.')
    """Caller locks batch NOWAIT and commits only job metadata, not business rows."""
    ensure_not_closed(batch)
    if operation == 'COMMIT':
        if batch.state == 'COMMITTED':
            return batch
        if type(expected_version) is not int or expected_version != batch.version:
            raise OpeningValidationError('Preview changed. Reload and confirm the current version.')
        if batch.state == 'COMMITTED' or (batch.state in {'COMMIT_QUEUED','COMMITTING'} and batch.job_operation == 'COMMIT'):
            return batch
        if batch.state != 'VALID':
            raise OpeningValidationError('Every blocking validation issue must be resolved before confirmation.')
        _policy(actor=actor, existing_mode=batch.existing_invoice_mode,
                acknowledge=batch.acknowledge_commitments, reason=batch.reconciliation_reason)
        require_slot(batch.created_by, batch=batch)
        batch.state = 'COMMIT_QUEUED'
    else:
        mutable_batch(batch)
        require_slot(batch.created_by, batch=batch)
        operation = 'VALIDATE' if batch.job_operation == 'VALIDATE' and batch.state == 'FAILED' else 'REVALIDATE'
        # Initial validation failures may have only a partial/nonexistent preview.
        batch.state = 'QUEUED'
        batch.version += 1
    batch.job_operation = operation
    batch.job_actor_id = actor.id
    batch.queued_at = utcnow()
    batch.updated_at = utcnow()
    batch.completed_at = None
    batch.error_code = None
    batch.error_summary = None
    batch.lease_token = None
    batch.lease_until = None
    batch.attempt = 0
    batch.processed_rows = 0
    return batch


def _lock_owned(batch_id, token):
    batch = db.session.execute(select(Batch).where(Batch.id == batch_id).with_for_update()
        .execution_options(populate_existing=True)).scalar_one()
    if batch.lease_token != token or batch.state not in RUNNING_STATES:
        raise LeaseLost('Another worker owns this job attempt; the stale attempt was stopped.')
    batch.lease_until = utcnow() + timedelta(seconds=LEASE_SECONDS)
    batch.updated_at = utcnow()
    return batch


def claim_job():
    raise OpeningValidationError('The worker import protocol is retired. Use the request-driven upload screen.')
    transaction_limits(worker=True)
    now = utcnow()
    # Retire only provably abandoned work. Never auto-replay an expired COMMIT
    # or accept legacy queued work just because a new worker was deployed.
    recovered = recover_abandoned()
    if recovered:
        db.session.commit()
        transaction_limits(worker=True)
    row = db.session.execute(select(Batch).where(Batch.state.in_(QUEUED_STATES),
        Batch.single_attempt.is_(True), Batch.dismissed_at.is_(None))
        .order_by(Batch.id).with_for_update(skip_locked=True).limit(1)
        .execution_options(populate_existing=True)).scalar_one_or_none()
    if row is None:
        db.session.rollback()
        return None
    if row.attempt >= MAX_ATTEMPTS:
        row.state = 'FAILED'; row.error_code = 'WORKER_RESTART_LIMIT'
        row.error_summary = 'Worker restarted repeatedly. Admin must review memory/process logs before retrying.'
        row.completed_at = now; row.updated_at = now
        db.session.commit()
        return None
    row.attempt += 1
    row.lease_token = uuid.uuid4().hex
    row.lease_until = now + timedelta(seconds=LEASE_SECONDS)
    row.started_at = now
    row.updated_at = now
    row.state = {'VALIDATE':'VALIDATING','REVALIDATE':'REVALIDATING','COMMIT':'COMMITTING'}[row.job_operation]
    result = {'id':row.id, 'token':row.lease_token, 'operation':row.job_operation,
              'actor_id':row.job_actor_id, 'version':row.version, 'attempt':row.attempt}
    db.session.commit()
    return result


class JobTrace:
    """Counts/timings only. Never records PO/NUPCO names, SQL text or workbook rows."""
    def __init__(self, job_id):
        self.job_id = int(job_id)
        self.start = self.last = time.monotonic()
        self.timings = {}
        self.query_count = 0
        self.query_seconds = 0.0

    def mark(self, stage, **metrics):
        now = time.monotonic()
        elapsed = round((now - self.last) * 1000, 3)
        self.last = now
        self.timings[stage] = round(self.timings.get(stage, 0) + elapsed, 3)
        LOG.info(json.dumps({'event':'order_import_stage', 'batch_id':self.job_id,
            'stage':stage, 'elapsed_ms':elapsed, 'query_count':self.query_count, 'query_ms':round(self.query_seconds*1000,3), 'total_ms':round((now-self.start)*1000,3), **metrics}, sort_keys=True))

    @contextmanager
    def stage(self, stage, **metrics):
        start = time.monotonic()
        try:
            yield
        finally:
            elapsed = round((time.monotonic() - start) * 1000, 3)
            self.timings[stage] = round(self.timings.get(stage, 0) + elapsed, 3)
            LOG.info(json.dumps({'event':'order_import_stage','batch_id':self.job_id,
                'stage':stage,'elapsed_ms':elapsed,**metrics}, sort_keys=True))


class WorkerHeartbeat:
    """A second SESSION from the shared pool, never a second engine/database."""
    def __init__(self):
        self.instance = uuid.uuid4().hex
        self.worker_id = None

    def touch(self, *, batch_id=None, token=None, phase='IDLE', processed=0, total=None):
        from SIERRA_HEALTHCARE.app.independent.database import engine, target
        with Session(engine(target())) as session:
            transaction_limits(session=session)
            if self.worker_id is None:
                row = Worker(instance=self.instance, last_seen_at=utcnow(), current_batch_id=batch_id,
                    lease_token=token, phase=phase, processed_rows=processed, total_rows=total, code_revision=CODE_REVISION)
                session.add(row); session.flush(); self.worker_id=row.id
            else:
                session.execute(update(Worker).where(Worker.id == self.worker_id).values(last_seen_at=utcnow(),
                    current_batch_id=batch_id, lease_token=token, phase=phase,
                    processed_rows=processed, total_rows=total))
            session.commit()

    def progress(self, job, phase, processed=0, total=None):
        try:
            self.touch(batch_id=job['id'], token=job['token'], phase=phase, processed=processed, total=total)
        except Exception as exc:
            # A telemetry failure cannot change/claim the business commit outcome.
            LOG.warning('order_import_telemetry_unavailable batch_id=%s error_type=%s', job['id'], type(exc).__name__)


@contextmanager
def source_spool(batch_id, token):
    with SpooledTemporaryFile(max_size=1024*1024, mode='w+b') as spool:
        after = -1; digest = hashlib.sha256(); size = 0
        while True:
            transaction_limits(worker=True)
            batch = _lock_owned(batch_id, token)
            rows = db.session.execute(select(FileChunk.ordinal, FileChunk.content).where(
                FileChunk.batch_id == batch_id, FileChunk.ordinal > after).order_by(FileChunk.ordinal).limit(8)).all()
            if not rows:
                expected_size, expected_hash = batch.input_bytes, batch.file_sha256
                db.session.commit()
                break
            for ordinal, content in rows:
                if ordinal != after + 1:
                    raise OpeningValidationError('Durable upload chunks are incomplete. No business data was imported.')
                spool.write(content); digest.update(content); size += len(content); after = ordinal
                if size > MAX_IMPORT_BYTES:
                    raise OpeningValidationError('Durable upload exceeds the configured file size limit.')
            db.session.commit()
        if not size or size != expected_size or digest.hexdigest() != expected_hash:
            raise OpeningValidationError('Durable upload fingerprint failed verification. Upload the original workbook again.')
        spool.seek(0)
        yield spool


def _summary_increment(summary, records):
    summary = dict(summary or {})
    for r in records:
        summary['total_rows'] = summary.get('total_rows',0) + 1
        key = 'valid_rows' if r['status'] in ('VALID','UNCHANGED','DUPLICATE') else 'reconciliation_rows' if r['status'] == 'RECONCILIATION' else 'invalid_rows'
        summary[key] = summary.get(key,0) + 1
    return summary


def _validate_job(job, heartbeat, trace):
    transaction_limits(worker=True)
    batch = _lock_owned(job['id'], job['token'])
    actor = require_import_actor(job['actor_id'])
    _policy(actor=actor, existing_mode=batch.existing_invoice_mode,
            acknowledge=batch.acknowledge_commitments, reason=batch.reconciliation_reason)
    # A crashed INITIAL validation restarts from immutable source, never duplicates
    # business data. Revalidation preserves row IDs and Admin reconciliation choices.
    row_ids = select(Stage.id).where(Stage.batch_id == batch.id)
    db.session.execute(delete(Selection).where(Selection.stage_row_id.in_(row_ids)))
    db.session.execute(delete(Stage).where(Stage.batch_id == batch.id))
    batch.summary = {}; batch.processed_rows = 0; batch.total_rows = None
    db.session.commit()
    processed = 0
    with source_spool(job['id'], job['token']) as source:
        parser = iter_workbook(source, trace=trace.mark)
        while True:
            with trace.stage('PARSE_CHUNK'):
                chunk = next(chunks_iter(parser), None)
            if not chunk:
                break
            transaction_limits(worker=True)
            batch = _lock_owned(job['id'], job['token'])
            for row, _ in chunk:
                row['_fingerprint'] = _fingerprint(row)
            with trace.stage('LOOKUPS_AND_VALIDATION', rows=len(chunk)):
                records = _evaluate_chunk(chunk, batch)
            with trace.stage('STAGING_WRITE', rows=len(records)):
                db.session.execute(insert(Stage).execution_options(render_nulls=True), records)
                processed += len(records)
                batch.processed_rows = processed
                batch.summary = _summary_increment(batch.summary, records)
                batch.timings = dict(trace.timings)
                db.session.commit()  # staging ONLY, no Operations/Invoice/opening writes
            heartbeat.progress(job, 'VALIDATING_RECORDS', processed)
    _finish_validation(job, processed, trace)


def _revalidate_job(job, heartbeat, trace):
    after = 0; processed = 0
    while True:
        transaction_limits(worker=True)
        batch = _lock_owned(job['id'], job['token'])
        actor = require_import_actor(job['actor_id'])
        _policy(actor=actor, existing_mode=batch.existing_invoice_mode,
                acknowledge=batch.acknowledge_commitments, reason=batch.reconciliation_reason)
        staged = list(db.session.execute(select(Stage).where(Stage.batch_id == batch.id, Stage.excel_row > after)
            .order_by(Stage.excel_row).limit(CHUNK_SIZE)).scalars())
        if not staged:
            db.session.commit()
            break
        after = staged[-1].excel_row
        expected = {r.excel_row: {'id':r.id,'operations_line_id':r.operations_line_id,
            **{field:getattr(r,field) for field in RELATION_FIELDS},
            'existing_invoice_mode':r.existing_invoice_mode,'acknowledge_commitments':r.acknowledge_commitments} for r in staged}
        with trace.stage('REVALIDATE_CHUNK', rows=len(staged)):
            records = _evaluate_chunk([(_source(r),r.payload.get('_parse_errors',[])) for r in staged], batch, expected=expected)
            for record, old in zip(records, staged):
                record['id'] = old.id
            bulk_stage_update(records)
            processed += len(records)
            batch.processed_rows = processed
            batch.timings = dict(trace.timings)
            total_rows = batch.total_rows
            db.session.commit()
        heartbeat.progress(job, 'REVALIDATING_RECORDS', processed, total_rows)
    _finish_validation(job, processed, trace)


def _finish_validation(job, processed, trace):
    transaction_limits(worker=True)
    batch = _lock_owned(job['id'],job['token'])
    with trace.stage('DUPLICATES_AND_PARENT_VALIDATION'):
        _duplicates(batch.id)
        validate_penalty_parents(batch.id, mark_errors=True)
    batch.summary = summary_for(batch.id)
    batch.total_rows = processed
    batch.processed_rows = processed
    batch.state = 'VALID' if processed and not (batch.summary['invalid_rows'] or batch.summary['reconciliation_rows']) else 'INVALID'
    batch.error_code = None
    batch.error_summary = None if batch.state == 'VALID' else 'Validation failed — review the saved row errors. No business import was performed.'
    batch.lease_until = None; batch.completed_at=utcnow(); batch.updated_at=utcnow()
    batch.timings = dict(trace.timings)
    add_audit_event(module='operations',action='order_import_validation_completed',entity_type='OpeningImportBatch',
        entity_id=batch.id,reference=batch.reference,actor_id=job['actor_id'],
        summary='Sales Orders durable validation completed; awaiting explicit confirmation.', metadata=dict(batch.summary))
    db.session.commit()
    trace.mark('DATA_VALIDATED', rows=processed)


def _commit_job(job, heartbeat, trace):
    transaction_limits(worker=True)
    batch = _lock_owned(job['id'],job['token'])
    actor = require_import_actor(job['actor_id'])
    # The COMMITTING state was durably recorded in claim_job. The service sees
    # VALID in memory; if any statement fails the previous COMMITTING state and
    # all unchanged business data are recovered by transaction rollback.
    batch.state='VALID'
    heartbeat.progress(job, 'DATABASE_WRITE_STARTED', 0, batch.total_rows)
    def progress(processed):
        heartbeat.progress(job, 'APPLYING_UNCOMMITTED_CHANGES', processed, batch.total_rows)
    with trace.stage('ATOMIC_BUSINESS_APPLY'):
        commit_batch(batch, actor=actor, expected_version=job['version'], progress=progress)
    batch.completed_at=utcnow(); batch.updated_at=utcnow(); batch.lease_until=None
    batch.processed_rows=batch.total_rows or batch.processed_rows
    batch.timings=dict(trace.timings)
    with trace.stage('DATABASE_COMMIT'):
        db.session.commit()  # ONLY business commit; COMMITTED state in same txn
    trace.mark('COMMITTED')
    heartbeat.progress(job, 'COMMITTED', batch.processed_rows, batch.total_rows)


def execute_job(job, heartbeat):
    raise OpeningValidationError('The worker import protocol is retired. Use the request-driven upload screen.')
    trace = JobTrace(job['id'])
    heartbeat.progress(job, 'STARTED')
    try:
        from .observability import bind_trace
        with bind_trace(trace):
            {'VALIDATE':_validate_job,'REVALIDATE':_revalidate_job,'COMMIT':_commit_job}[job['operation']](job,heartbeat,trace)
    except LeaseLost:
        db.session.rollback()
        LOG.warning('order_import_stale_attempt_stopped batch_id=%s',job['id'])
    except Exception as exc:
        db.session.rollback()
        code, message = safe_error(exc)
        LOG.error('order_import_failed batch_id=%s operation=%s error_code=%s error_type=%s',job['id'],job['operation'],code,type(exc).__name__)
        # Re-read authoritative state after rollback/reconnect. If COMMIT returned
        # ambiguously but actually succeeded, DO NOT replace COMMITTED with FAILED.
        try:
            transaction_limits(worker=True)
            row = db.session.execute(select(Batch).where(Batch.id==job['id']).with_for_update(nowait=True)
                .execution_options(populate_existing=True)).scalar_one()
            if row.state != 'COMMITTED' and row.lease_token == job['token']:
                row.state='FAILED';row.error_code=code;row.error_summary=message
                row.completed_at=utcnow();row.updated_at=utcnow();row.lease_until=None;row.timings=dict(trace.timings)
                db.session.commit()
            else:
                db.session.rollback()
        except Exception:
            db.session.rollback()
            LOG.error('order_import_outcome_unconfirmed batch_id=%s; durable lease recovery required',job['id'])
    finally:
        db.session.remove()
        trace.mark('ATTEMPT_FINISHED')
        try:
            heartbeat.touch()
        except Exception:
            LOG.warning('order_import_idle_heartbeat_unavailable')


def worker_snapshot(batch=None):
    cutoff=utcnow()-timedelta(seconds=LEASE_SECONDS)
    stmt=select(Worker).where(Worker.last_seen_at>=cutoff,Worker.code_revision==CODE_REVISION)
    if batch is not None and batch.state in RUNNING_STATES:
        stmt=stmt.where(Worker.current_batch_id==batch.id,Worker.lease_token==batch.lease_token)
    worker=db.session.execute(stmt.order_by(Worker.last_seen_at.desc()).limit(1)).scalar_one_or_none()
    active = worker is not None and batch is not None and batch.state in RUNNING_STATES and worker.current_batch_id == batch.id
    return {'available':worker is not None,'phase':worker.phase if active else None,
        'processed_rows':worker.processed_rows if active else None,'total_rows':worker.total_rows if active else None,
        'last_seen_at':worker.last_seen_at.isoformat() if worker else None}
