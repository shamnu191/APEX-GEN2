"""Request-driven Sales Orders uploads on the existing PostgreSQL session.

Upload: parse the workbook once, storing immutable input rows in bounded inserts.
Validate: one authenticated POST advances at most 500 staged rows atomically.
Confirm: revalidate and apply ALL business changes in ONE database transaction.
No queue, worker heartbeat, process-local continuation or background thread.

Helpers never commit. Routes own transaction boundaries and ambiguous outcomes.
"""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key
import hashlib
import hmac
import logging
import os
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal
from flask import current_app
from sqlalchemy import select, insert, update, delete, text, func, exists
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from .models import (OpeningImportBatch as Batch, OpeningImportRow as Stage,
    HistoricalOpening, OpeningImportInvoiceSelection as Selection,
    OpeningImportFileChunk as FileChunk)
from .rules import OpeningValidationError, MAX_IMPORT_BYTES, CHUNK_SIZE
from .importing import (iter_workbook, chunks_iter, _fingerprint, _clean_json,
    _evaluate_chunk, _duplicates, summary_for, _policy, RELATION_FIELDS,
    bulk_stage_update, validate_penalty_parents)

LOG = logging.getLogger('apex.order_import.request')
SOURCE_KIND = 'REQUEST_XLSX'
EMPTY_DIGEST = '0' * 64
TTL = timedelta(hours=24)
AUDIT_RETENTION = timedelta(days=7)
BUSY_STATES = frozenset({'DRAFT', 'VALIDATING'})


class RequestConflict(OpeningValidationError):
    """A bounded request owns an actual lock, not a stale queue entry."""


class RequestBudgetExceeded(OpeningValidationError):
    pass


def _import_statement_timeout_ms():
    """Bound a request's SQL statement lifetime independently of the HTTP budget."""
    raw = os.getenv('APEX_IMPORT_DB_STATEMENT_MS', '20000')
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise OpeningValidationError('APEX_IMPORT_DB_STATEMENT_MS must be an integer.') from None
    if not 1000 <= value <= 25000:
        raise OpeningValidationError('APEX_IMPORT_DB_STATEMENT_MS must be between 1000 and 25000.')
    return value


def transaction_limits(*, statement_ms=None):
    if statement_ms is None:
        statement_ms = _import_statement_timeout_ms()
    db.session.execute(text("SELECT set_config('lock_timeout', '2000ms', true), "
                            "set_config('statement_timeout', :timeout, true)"),
                       {'timeout': f'{max(1, min(int(statement_ms), 55000))}ms'})


class RequestBudget:
    """An application deadline, with a decreasing PostgreSQL statement budget.

    This is not a proxy timeout increase. Exceeding it aborts the transaction;
    final business writes never fall back to partial commits or a queue.
    """
    def __init__(self, phase, default_seconds):
        self.phase = phase
        raw = os.getenv(f'APEX_IMPORT_{phase.upper()}_SECONDS', str(default_seconds))
        try:
            seconds = float(raw)
        except (TypeError, ValueError):
            raise OpeningValidationError('Invalid import request budget configuration.') from None
        if not 1 <= seconds <= 55:
            raise OpeningValidationError('Import request budgets must be between 1 and 55 seconds.')
        self.started = time.monotonic()
        self.deadline = self.started + seconds

    def check(self, *, database=False):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise RequestBudgetExceeded(
                f'The {self.phase} request exceeded its configured processing budget. '
                'No partial business import is allowed. This workload requires measured database/resource '
                'optimization before retrying; no background work was queued.')
        if database:
            transaction_limits(statement_ms=min(_import_statement_timeout_ms(), max(1, int(remaining * 1000))))
        return remaining

    @property
    def elapsed(self):
        return round(time.monotonic() - self.started, 4)


def _owner_key(owner_id):
    return int.from_bytes(hashlib.sha256(f'APEX:request-import:{int(owner_id)}'.encode()).digest()[:8],
                          'big', signed=True)


def owner_gate(owner_id, *, probe=False):
    acquired = bool(db.session.execute(text('SELECT pg_try_advisory_xact_lock(:key)'),
                                      {'key': _owner_key(owner_id)}).scalar_one())
    if not acquired and not probe:
        raise RequestConflict('Another upload acceptance or confirmation request is still executing for this login. '
                              'Resolve its transaction outcome before submitting a conflicting request.')
    return acquired


def _request_key(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise OpeningValidationError('A fresh upload identity is required. Select the workbook again.') from None


def token_for(batch):
    secret = business_signing_key()
    if not secret:
        raise OpeningValidationError('The application session signing key is not configured.')
    secret = secret if isinstance(secret, bytes) else str(secret).encode()
    body = f'OPI-request-v1:{batch.id}:{batch.created_by}:{batch.request_key}:{batch.file_sha256}'.encode()
    return hmac.new(secret, body, hashlib.sha256).hexdigest()


def authorize_token(batch, *, actor, token, outcome_only=False):
    if batch.source_kind != SOURCE_KIND:
        raise OpeningValidationError('This earlier upload protocol is retired. Select the workbook for a fresh validation.')
    if int(batch.created_by) != int(actor.id):
        raise OpeningValidationError('This temporary upload does not belong to the authenticated user.')
    if not isinstance(token, str) or not hmac.compare_digest(token_for(batch), token):
        raise OpeningValidationError('The temporary upload token is invalid. Select the workbook again.')
    if not outcome_only:
        if batch.dismissed_at is not None or batch.cleaned_at is not None:
            raise OpeningValidationError('This upload was closed. Select the workbook again for a fresh validation.')
        if batch.expires_at is None or batch.expires_at <= utcnow():
            raise OpeningValidationError('This temporary validation expired. Select the workbook again.')


def ensure_current(batch):
    """A newer accepted file fences older tabs without waiting on old validation."""
    newer = db.session.execute(select(Batch.id).where(Batch.created_by == batch.created_by,
        Batch.source_kind == SOURCE_KIND, Batch.id > batch.id).order_by(Batch.id.desc()).limit(1)).scalar_one_or_none()
    if newer is not None:
        raise OpeningValidationError('A newer workbook was selected for this login. This previous validation cannot be confirmed.')


def mutable_batch(batch):
    ensure_current(batch)
    if batch.state == 'COMMITTED':
        raise OpeningValidationError('Committed imports are immutable. Use the authorized opening correction workflow.')
    if batch.dismissed_at is not None:
        raise OpeningValidationError('This upload has been closed. Select a fresh workbook.')
    if batch.state not in {'DRAFT', 'VALIDATING', 'VALID', 'INVALID', 'FAILED'}:
        raise OpeningValidationError('This upload is not editable in its current state.')


def digest_row(previous, excel_row, fingerprint):
    return hashlib.sha256(f'{previous}\0{int(excel_row)}\0{fingerprint}'.encode()).hexdigest()


def raw_input(row):
    """Restore immutable parsed input, not a browser-submitted preview total."""
    if not isinstance(row.input_snapshot, dict):
        raise OpeningValidationError('The current upload input snapshot is missing. Upload the workbook again.')
    source = dict(row.input_snapshot)
    if not hmac.compare_digest(_fingerprint(source), row.fingerprint):
        raise OpeningValidationError(f'Excel row {row.excel_row}: the staged workbook snapshot changed. Upload it again.')
    for key in ('price_wo_vat', 'price_w_vat', 'adjustment_value', 'entry_value', 'vat_amount',
                'doe_unit_price_difference', 'doe_value',
                'total_price', 'total_price_on_hold', 'total_price_booked', 'total_price_delivered', 'total_price_remaining'):
        if source.get(key) is not None:
            source[key] = Decimal(str(source[key]))
    if source.get('schedule_date'):
        source['schedule_date'] = date.fromisoformat(str(source['schedule_date']))
    if source.get('update_date'):
        source['update_date'] = date.fromisoformat(str(source['update_date']))
    source['_fingerprint'] = row.fingerprint
    return source


def expected_rows(rows):
    return {r.excel_row: {'id': r.id, 'operations_line_id': r.operations_line_id,
        **{field: getattr(r, field) for field in RELATION_FIELDS},
        'existing_invoice_mode': r.existing_invoice_mode,
        'acknowledge_commitments': r.acknowledge_commitments,
        'check_identity': r.status != 'PENDING'} for r in rows}


def accept_workbook(stream, *, filename, actor, request_key, comparison_version=0):
    """Single streaming parse; only durable staging/audit writes, never business."""
    budget = RequestBudget('upload', 55)
    if comparison_version == 1:
        from .smart_comparison import require_import_actor
        require_import_actor(actor)
    budget.check(database=True)
    key = _request_key(request_key)
    owner_gate(actor.id)
    # Hash the bounded compressed upload. Later validation reads PostgreSQL
    # checkpoints only; the XLSX is never reopened for every validation batch.
    stream.seek(0)
    digest = hashlib.sha256()
    size = 0
    while content := stream.read(262144):
        budget.check()
        size += len(content)
        if size > MAX_IMPORT_BYTES:
            raise OpeningValidationError('Maximum Sales Orders workbook size is 50 MB.')
        digest.update(content)
    if not size:
        raise OpeningValidationError('Choose a non-empty XLSX workbook.')
    fingerprint = digest.hexdigest()
    previous = db.session.execute(select(Batch).where(Batch.created_by == actor.id,
        Batch.request_key == key).with_for_update(nowait=True)).scalar_one_or_none()
    if previous is not None:
        if previous.source_kind != SOURCE_KIND or previous.file_sha256 != fingerprint:
            raise OpeningValidationError('This request identity belongs to a different upload. Select the file again.')
        ensure_current(previous)
        if (previous.dismissed_at is not None or previous.cleaned_at is not None
                or previous.expires_at is None or previous.expires_at <= utcnow()):
            raise OpeningValidationError('This attempt was closed. Select the workbook again for a new identity.')
        return previous, token_for(previous), True
    stream.seek(0)
    batch = Batch(reference=next_reference('OPI'),
        file_name=str(filename or 'upload.xlsx').replace('\\', '/').rsplit('/', 1)[-1][:240],
        file_sha256=fingerprint, request_key=key, created_by=int(actor.id), source_kind=SOURCE_KIND,
        state='DRAFT', single_attempt=False, job_operation=None, comparison_version=comparison_version,
        existing_invoice_mode='UNCLASSIFIED', acknowledge_commitments=False,
        created_at=utcnow(), updated_at=utcnow(), expires_at=utcnow() + TTL,
        validation_cursor=0, validated_digest=EMPTY_DIGEST, source_digest=EMPTY_DIGEST,
        version=1, processed_rows=0, total_rows=0, input_bytes=size, summary={}, timings={})
    db.session.add(batch)
    db.session.flush()
    count = 0
    chain = EMPTY_DIGEST
    detected_columns = {}
    if comparison_version == 1:
        from .smart_comparison import iter_smart_workbook
        workbook_rows = iter_smart_workbook(stream, metadata=detected_columns)
    else:
        workbook_rows = iter_workbook(stream)
    for chunk in chunks_iter(workbook_rows):
        budget.check(database=True)
        rows = []
        for source, errors in chunk:
            fingerprint_row = _fingerprint(source)
            snapshot = _clean_json({**source, '_parse_errors': errors})
            rows.append(dict(batch_id=batch.id, excel_row=source['excel_row'],
                po_number=source.get('po_number'), line_number=source.get('line_number'),
                nupco_code=source.get('nupco_code'), po_qty=source.get('quantity'),
                imported_remaining_qty=source.get('imported_remaining_qty'),
                historical_invoiced_qty=source.get('historical_invoiced_qty'),
                status='PENDING', action='PENDING', fingerprint=fingerprint_row,
                payload={}, input_snapshot=snapshot, errors=errors))
            chain = digest_row(chain, source['excel_row'], fingerprint_row)
        db.session.execute(insert(Stage).execution_options(render_nulls=True), rows)
        count += len(rows)
    budget.check()
    batch.total_rows = count
    batch.source_digest = chain
    batch.summary = {'total_rows': count, 'valid_rows': 0, 'invalid_rows': 0, 'reconciliation_rows': 0, **detected_columns}
    batch.timings = {'upload_parse_stage_seconds': budget.elapsed}
    # This supersedes, but does not delete, old temporary previews. Even if an
    # old validation request is locked, ensure_current fences its next write.
    old_ids = select(Batch.id).where(Batch.created_by == actor.id,
        Batch.source_kind == SOURCE_KIND, Batch.id < batch.id,
        Batch.dismissed_at.is_(None), Batch.state != 'COMMITTED').order_by(Batch.id).limit(5).with_for_update(skip_locked=True)
    db.session.execute(update(Batch).where(Batch.id.in_(old_ids)).values(state='FAILED',
        dismissed_at=utcnow(), dismissed_by=actor.id, expires_at=utcnow(),
        updated_at=utcnow(), error_code='SUPERSEDED', error_summary='A new workbook was selected.',
        version=Batch.version + 1).execution_options(synchronize_session=False))
    add_audit_event(module='operations', action='order_import_uploaded', entity_type='OpeningImportBatch',
        entity_id=batch.id, reference=batch.reference, actor_id=actor.id,
        summary='Workbook parsed once into temporary staging; no Sales Orders business data imported.',
        metadata={'rows': count, 'bytes': size, 'sha256': batch.file_sha256, 'protocol': SOURCE_KIND})
    LOG.info('upload_staged rows=%s bytes=%s seconds=%s', count, size, budget.elapsed)
    return batch, token_for(batch), False


def validation_step(batch, *, actor, version, cursor):
    """Idempotent checkpoint: one locked request, at most CHUNK_SIZE rows."""
    mutable_batch(batch)
    if type(version) is not int or version != batch.version:
        raise OpeningValidationError('Validation version changed. Reload the current workbook preview.')
    if type(cursor) is not int or cursor < 0:
        raise OpeningValidationError('Invalid validation checkpoint.')
    if cursor < batch.validation_cursor:
        return batch  # lost response retry; never validate the next chunk twice
    if cursor != batch.validation_cursor:
        raise OpeningValidationError('Validation checkpoint is ahead of the saved source.')
    if batch.state in {'VALID', 'INVALID'}:
        return batch
    if batch.state not in {'DRAFT', 'VALIDATING'}:
        raise OpeningValidationError('This validation is not active. Revalidate the current workbook.')
    _policy(actor=actor, existing_mode=batch.existing_invoice_mode,
        acknowledge=batch.acknowledge_commitments, reason=batch.reconciliation_reason)
    budget = RequestBudget('validate', 55)
    budget.check(database=True)
    rows = list(db.session.execute(select(Stage).where(Stage.batch_id == batch.id,
        Stage.excel_row > batch.validation_cursor).order_by(Stage.excel_row).limit(CHUNK_SIZE)
        .execution_options(populate_existing=True)).scalars())
    chain = batch.validated_digest or EMPTY_DIGEST
    if rows:
        parsed = [(raw_input(row), row.input_snapshot.get('_parse_errors', [])) for row in rows]
        if batch.comparison_version == 1:
            from .smart_comparison import evaluate_smart_chunk, save_changes
            result = evaluate_smart_chunk(parsed, batch, actor=actor)
            save_changes(result, rows, batch=batch)
        else:
            result = _evaluate_chunk(parsed, batch, expected=expected_rows(rows))
        budget.check(database=True)
        for record, row in zip(result, rows):
            record['id'] = row.id
            chain = digest_row(chain, row.excel_row, row.fingerprint)
        bulk_stage_update(result)
        batch.validation_cursor = rows[-1].excel_row
        batch.processed_rows = int(batch.processed_rows or 0) + len(rows)
        summary = dict(batch.summary or {})
        for field, statuses in [('valid_rows', {'VALID', 'UNCHANGED'}), ('invalid_rows', {'INVALID'}),
                                ('reconciliation_rows', {'RECONCILIATION'})]:
            summary[field] = int(summary.get(field, 0)) + sum(r['status'] in statuses for r in result)
        batch.summary = summary
    batch.validated_digest = chain
    batch.state = 'VALIDATING'
    batch.updated_at = utcnow()
    batch.expires_at = utcnow() + TTL
    if batch.processed_rows == batch.total_rows:
        if not hmac.compare_digest(chain, batch.source_digest or ''):
            raise OpeningValidationError('The staged workbook fingerprint changed. Upload a fresh workbook.')
        budget.check(database=True)
        if batch.comparison_version == 1:
            from .smart_comparison import mark_duplicates, mark_po_status_conflicts, smart_summary
            mark_duplicates(batch.id)
            mark_po_status_conflicts(batch.id)
        else:
            _duplicates(batch.id)
        validate_penalty_parents(batch.id, mark_errors=True)
        if batch.comparison_version == 1:
            from .smart_columns import comparison_metadata
            batch.summary = {**smart_summary(batch.id), **comparison_metadata(batch.summary)}
        else:
            batch.summary = summary_for(batch.id)
        batch.state = 'INVALID' if batch.summary['invalid_rows'] or batch.summary.get('reconciliation_rows') or batch.summary.get('conflict_rows') or batch.summary.get('header_errors') else 'VALID'
        if batch.comparison_version == 1:
            batch.compared_at = utcnow()
        add_audit_event(module='operations', action='order_opening_preview_created', entity_type='OpeningImportBatch',
            entity_id=batch.id, reference=batch.reference, actor_id=actor.id,
            summary='All workbook rows validated before confirmation; no business import performed.',
            metadata={**batch.summary, 'version': batch.version, 'protocol': SOURCE_KIND})
    elif not rows or batch.processed_rows > batch.total_rows:
        raise OpeningValidationError('The saved validation row count changed. Select the workbook again.')
    batch.timings = {**(batch.timings or {}), 'last_validation_seconds': budget.elapsed,
        'validation_seconds': round(float((batch.timings or {}).get('validation_seconds', 0)) + budget.elapsed, 4)}
    budget.check()
    LOG.info('validation_step rows=%s processed=%s total=%s seconds=%s',
             len(rows), batch.processed_rows, batch.total_rows, budget.elapsed)
    return batch


def restart_validation(batch, *, actor):
    mutable_batch(batch)
    _policy(actor=actor, existing_mode=batch.existing_invoice_mode,
        acknowledge=batch.acknowledge_commitments, reason=batch.reconciliation_reason)
    batch.state = 'DRAFT'
    batch.version += 1
    batch.validation_cursor = 0
    batch.processed_rows = 0
    batch.validated_digest = EMPTY_DIGEST
    batch.updated_at = utcnow()
    batch.expires_at = utcnow() + TTL
    batch.error_code = batch.error_summary = None
    if batch.comparison_version == 1:
        from .models import SalesPOImportChange
        db.session.execute(delete(SalesPOImportChange).where(SalesPOImportChange.batch_id == batch.id,
                                                           SalesPOImportChange.applied_at.is_(None)))
        batch.compared_at = None
    from .smart_columns import comparison_metadata
    batch.summary = {'total_rows': batch.total_rows, 'valid_rows': 0, 'invalid_rows': 0,
                     'reconciliation_rows': 0, **comparison_metadata(batch.summary)}
    batch.timings = {**(batch.timings or {}), 'validation_seconds': 0}
    return batch


def dismiss_attempt(batch, *, actor):
    # The route holds the batch row NOWAIT. A confirmation owns that same row;
    # it cannot be cancelled blindly while its outcome remains in flight.
    if batch.dismissed_at is not None:
        return batch
    if batch.state != 'COMMITTED':
        batch.state = 'FAILED'
        batch.error_code = 'CANCELLED'
        batch.error_summary = 'This temporary upload was closed without a business import.'
        batch.expires_at = utcnow()
    else:
        batch.expires_at = utcnow() + AUDIT_RETENTION
    batch.dismissed_at = utcnow()
    batch.dismissed_by = actor.id
    batch.version += 1
    batch.updated_at = utcnow()
    add_audit_event(module='operations', action='order_import_dismissed', entity_type='OpeningImportBatch',
        entity_id=batch.id, reference=batch.reference, actor_id=actor.id,
        summary='Current upload closed; committed business data and audit lineage retained.',
        metadata={'state': batch.state})
    return batch


def cleanup_temporary(*, limit=2, row_limit=500):
    """Bounded opportunistic cleanup; row locks skip active request transactions.

    Committed opening source rows / linked canonical rows are retained. Only
    duplicate input snapshots and unlinked validation artifacts are temporary.
    Requires migration 0101's protocol fence before legacy cleanup is eligible.
    """
    # Confirmed smart comparisons are permanent import/audit evidence. Expired,
    # unconfirmed comparisons can discard their temporary rows in bounded work.
    from .models import SalesPOImportChange
    smart_batches = list(db.session.execute(select(Batch).where(Batch.comparison_version == 1,
        Batch.state != 'COMMITTED', Batch.expires_at < utcnow(), Batch.cleaned_at.is_(None))
        .order_by(Batch.expires_at, Batch.id).limit(limit).with_for_update(skip_locked=True)).scalars())
    for batch in smart_batches:
        ids = list(db.session.execute(select(Stage.id).where(Stage.batch_id == batch.id)
            .order_by(Stage.id).limit(row_limit)).scalars())
        if ids:
            db.session.execute(delete(SalesPOImportChange).where(SalesPOImportChange.stage_row_id.in_(ids), SalesPOImportChange.applied_at.is_(None)))
            db.session.execute(delete(Selection).where(Selection.stage_row_id.in_(ids)))
            db.session.execute(delete(Stage).where(Stage.id.in_(ids)))
        batch.state = 'FAILED'
        batch.error_code = batch.error_code or 'EXPIRED'
        batch.error_summary = batch.error_summary or 'Unconfirmed comparison expired without changing Sales Orders.'
        if not db.session.execute(select(exists(select(Stage.id).where(Stage.batch_id == batch.id)))).scalar_one():
            batch.cleaned_at = utcnow()
    batches = list(db.session.execute(select(Batch).where(Batch.comparison_version == 0, Batch.expires_at < utcnow(),
        Batch.cleaned_at.is_(None), Batch.source_kind.in_([SOURCE_KIND, 'XLSX']))
        .order_by(Batch.expires_at, Batch.id).limit(limit).with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)).scalars())
    for batch in batches:
        if batch.source_kind == 'XLSX' and batch.state not in {'COMMITTED', 'FAILED', 'INVALID'}:
            continue
        if batch.state not in {'COMMITTED', 'FAILED', 'INVALID'}:
            batch.state = 'FAILED'
            batch.error_code = 'EXPIRED'
            batch.error_summary = 'Temporary validation expired without confirmation.'
            batch.version += 1
        chunk_ids = select(FileChunk.id).where(FileChunk.batch_id == batch.id).order_by(FileChunk.id).limit(16)
        db.session.execute(delete(FileChunk).where(FileChunk.id.in_(chunk_ids)))
        # Preserve exactly the stage rows referenced by openings or real lines.
        protected = exists(select(HistoricalOpening.id).where(HistoricalOpening.import_row_id == Stage.id))
        candidates = list(db.session.execute(select(Stage.id).where(Stage.batch_id == batch.id,
            Stage.operations_line_id.is_(None), ~protected).order_by(Stage.id).limit(row_limit)).scalars())
        if candidates:
            db.session.execute(delete(Selection).where(Selection.stage_row_id.in_(candidates)))
            db.session.execute(delete(Stage).where(Stage.id.in_(candidates)))
        kept_ids = select(Stage.id).where(Stage.batch_id == batch.id,
            Stage.input_snapshot.is_not(None)).order_by(Stage.id).limit(row_limit)
        db.session.execute(update(Stage).where(Stage.id.in_(kept_ids)).values(input_snapshot=None)
                           .execution_options(synchronize_session=False))
        remaining = db.session.execute(select(exists(select(Stage.id).where(Stage.batch_id == batch.id,
            (Stage.input_snapshot.is_not(None)) | ((Stage.operations_line_id.is_(None)) & ~protected))))).scalar_one()
        chunks_left = db.session.execute(select(exists(select(FileChunk.id).where(FileChunk.batch_id == batch.id)))).scalar_one()
        if not remaining and not chunks_left:
            batch.cleaned_at = utcnow()
    return len(batches)
