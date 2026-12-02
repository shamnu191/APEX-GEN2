"""Bounded revalidation plus set-based all-or-nothing canonical business writes.

Called under the authenticated owner's transaction gate and batch NOWAIT lock.
No COMMIT, new engine, worker or per-row SQL is issued here. All SQL identifiers
below are static source constants; workbook strings are bind data or staged JSON.
"""
from __future__ import annotations
import hmac
from sqlalchemy import select, text, func
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import reserve_reference_span
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from .models import OpeningImportRow as Stage
from .rules import OpeningValidationError
from .services import require_admin
from .importing import (_staged_chunks, _evaluate_chunk, _lock_target_lines,
    bulk_stage_update, validate_penalty_parents, LINE_FIELDS, RELATION_FIELDS, _policy)
from .request_imports import (RequestBudget, raw_input, expected_rows, digest_row,
    EMPTY_DIGEST, ensure_current, AUDIT_RETENTION, LOG)

NEW_FILTER = "s.batch_id=:batch AND s.status='VALID' AND s.action='NEW_LINE'"
OPEN_FILTER = "s.batch_id=:batch AND s.status='VALID' AND s.historical_invoiced_qty IS NOT NULL"


def _create_parents(batch_id, actor_id, budget):
    missing = """SELECT DISTINCT s.po_number FROM operations_opening_import_rows s
        WHERE """ + NEW_FILTER + """
        AND NOT EXISTS (SELECT 1 FROM operations_orders o WHERE o.external_po_number=s.po_number)"""
    # Reserve an upper bound from all candidate PO identities, not a mutable
    # count of missing parents. A concurrent parent insert/delete can leave
    # harmless unused references, never numbers beyond the reserved span.
    count = int(db.session.execute(text('SELECT count(*) FROM (SELECT DISTINCT s.po_number '
        'FROM operations_opening_import_rows s WHERE ' + NEW_FILTER + ') p'),
        {'batch': batch_id}).scalar_one())
    if not count:
        return
    prefix, first, pad = reserve_reference_span('OPS', count)
    budget.check(database=True)
    created_order_ids = list(db.session.execute(text("""WITH missing AS (""" + missing + """), numbered AS (
        SELECT po_number, (:first + row_number() OVER (ORDER BY po_number) - 1)::text n FROM missing
      )
      INSERT INTO operations_orders
        (operations_ref, external_po_number, created_by, updated_by, created_at, updated_at)
      SELECT :prefix || lpad(n, greatest(:pad, length(n)), '0'), po_number, :actor, :actor, now(), now()
      FROM numbered ORDER BY po_number
      ON CONFLICT (external_po_number) DO NOTHING
      RETURNING id
      """), {'batch': batch_id, 'actor': actor_id, 'prefix': prefix, 'first': first, 'pad': pad}).scalars())
    from SIERRA_HEALTHCARE.app.modules.notifications.new_pos import capture_bulk_created_po_ids
    capture_bulk_created_po_ids(db.session, created_order_ids)


def line_insert_sql():
    expressions = {
        'line_number': 's.line_number', 'quantity': 's.po_qty',
        **{field: f's.{field}' for field in RELATION_FIELDS},
        'schedule_date': "(s.payload->>'schedule_date')::date",
        'price_wo_vat': "(s.payload->>'price_wo_vat')::numeric(18,3)",
        'price_w_vat': "(s.payload->>'price_w_vat')::numeric(18,3)",
        'vat_rate': "(s.payload->>'vat_rate')::smallint",
        'facility_type_id': "(s.payload->>'facility_type_id')::bigint",
        'adjustment_value': "(s.payload->>'adjustment_value')::numeric(18,3)",
        'line_type': "coalesce(s.payload->>'line_type', 'NORMAL')",
    }
    fields = sorted(LINE_FIELDS)
    # Canonical FK values come from typed Stage columns, not JSON identifiers.
    values = [expressions.get(field, f"s.payload->>'{field}'") for field in fields]
    return """INSERT INTO operations_order_lines
       (operations_order_id, """ + ', '.join(fields) + """,
        on_hold, booked, opening_delivered_qty, delivered, remaining, historical_remaining_adjustment, is_cancelled, is_active, created_at, updated_at)
       SELECT o.id, """ + ', '.join(values) + """, 0, 0,
       coalesce((s.payload->>'opening_delivered_qty')::bigint,0),
       coalesce((s.payload->>'opening_delivered_qty')::bigint,0),
       s.po_qty - coalesce((s.payload->>'opening_delivered_qty')::bigint,0) + coalesce((s.payload->>'historical_remaining_adjustment')::bigint,0), coalesce((s.payload->>'historical_remaining_adjustment')::bigint,0), coalesce((s.payload->>'is_cancelled')::boolean,false), true, now(), now()
       FROM operations_opening_import_rows s
       JOIN operations_orders o ON o.external_po_number=s.po_number
       WHERE """ + NEW_FILTER + " ORDER BY o.id, s.line_number"


def commit_request(batch, *, actor, expected_version):
    if batch.state == 'COMMITTED':
        return dict(batch.summary or {}, replayed=True, batch_id=batch.id, reference=batch.reference)
    ensure_current(batch)
    if type(expected_version) is not int or expected_version != batch.version:
        raise OpeningValidationError('Validation changed. Revalidate and confirm the current workbook version.')
    if batch.state != 'VALID' or batch.processed_rows != batch.total_rows:
        raise OpeningValidationError('Validate every workbook row and resolve all blocking errors before confirmation.')
    if not batch.source_digest or not hmac.compare_digest(batch.source_digest, batch.validated_digest or ''):
        raise OpeningValidationError('The validated workbook fingerprint does not match its source.')
    _policy(actor=actor, existing_mode=batch.existing_invoice_mode,
        acknowledge=batch.acknowledge_commitments, reason=batch.reconciliation_reason)
    budget = RequestBudget('confirm', 55)
    budget.check(database=True)
    locked_ids = _lock_target_lines(batch.id)
    seen = 0
    chain = EMPTY_DIGEST
    # Only bounded scalar/ORM batches are retained. Master/identity/invoice reads
    # are batched; there is never a query or reference reservation per row.
    for staged in _staged_chunks(batch.id):
        budget.check(database=True)
        active = []
        for row in staged:
            source = raw_input(row)
            chain = digest_row(chain, row.excel_row, row.fingerprint)
            seen += 1
            if row.status == 'DUPLICATE':
                continue
            if row.status not in {'VALID', 'UNCHANGED'}:
                raise OpeningValidationError(f'Excel row {row.excel_row} has a blocking validation error.')
            if row.existing_invoice_mode or row.acknowledge_commitments:
                _policy(actor=actor, existing_mode=row.existing_invoice_mode or batch.existing_invoice_mode,
                    acknowledge=bool(row.acknowledge_commitments),
                    reason=row.reconciliation_reason or batch.reconciliation_reason)
            active.append((row, source))
        if not active:
            continue
        rows = [row for row, _ in active]
        records = _evaluate_chunk([(source, row.input_snapshot.get('_parse_errors', [])) for row, source in active],
            batch, lock=True, expected=expected_rows(rows), locked_line_ids=locked_ids)
        for record, original in zip(records, rows):
            if record['status'] not in {'VALID', 'UNCHANGED'}:
                detail = record['errors'][0]['reason'] if record['errors'] else 'The canonical line changed.'
                raise OpeningValidationError(f"Excel row {record['excel_row']}: {detail} Revalidate the current workbook.")
            record['id'] = original.id
        budget.check(database=True)
        bulk_stage_update(records)
    if seen != batch.total_rows or not hmac.compare_digest(chain, batch.source_digest):
        raise OpeningValidationError('The workbook source changed after validation. Nothing can be partially imported.')
    budget.check(database=True)
    validate_penalty_parents(batch.id, mark_errors=False)
    counts = db.session.execute(text("""SELECT
      count(*) FILTER (WHERE status='VALID' AND action='NEW_LINE') imported,
      count(*) FILTER (WHERE status='VALID' AND historical_invoiced_qty IS NOT NULL) openings,
      coalesce(sum(historical_invoiced_qty) FILTER (WHERE status='VALID' AND historical_invoiced_qty IS NOT NULL),0) historical,
      count(*) FILTER (WHERE status IN ('UNCHANGED','DUPLICATE')) unchanged
      FROM operations_opening_import_rows WHERE batch_id=:batch"""), {'batch': batch.id}).mappings().one()
    _create_parents(batch.id, actor.id, budget)
    budget.check(database=True)
    inserted = db.session.execute(text(line_insert_sql()), {'batch': batch.id})
    if inserted.rowcount != int(counts['imported']):
        raise OpeningValidationError('The canonical PO parent set changed. Revalidate; the entire transaction is rolled back.')
    db.session.execute(text("""UPDATE operations_opening_import_rows s SET operations_line_id=l.id
      FROM operations_orders o JOIN operations_order_lines l ON l.operations_order_id=o.id
      WHERE """ + NEW_FILTER + " AND o.external_po_number=s.po_number AND l.line_number=s.line_number"), {'batch': batch.id})
    budget.check(database=True)
    created = db.session.execute(text("""INSERT INTO operations_historical_openings
      (operations_line_id, original_po_qty, imported_remaining_qty, historical_invoiced_qty,
       import_batch_id, import_row_id, created_by, created_at, version)
      SELECT s.operations_line_id, s.po_qty, s.imported_remaining_qty, s.historical_invoiced_qty,
             :batch, s.id, :actor, now(), 1
      FROM operations_opening_import_rows s WHERE """ + OPEN_FILTER + " ORDER BY s.operations_line_id"),
      {'batch': batch.id, 'actor': actor.id})
    if created.rowcount != int(counts['openings']):
        raise OpeningValidationError('Historical opening rows changed during confirmation. Revalidate the workbook.')
    # Both explicit matching modes reference real invoice-line BIGINTs. No invoice
    # is fabricated, edited or removed. Existing uniqueness constraints fence races.
    budget.check(database=True)
    params = {'batch': batch.id, 'actor': actor.id, 'mode': batch.existing_invoice_mode,
              'reason': batch.reconciliation_reason}
    db.session.execute(text("""INSERT INTO operations_opening_invoice_matches
      (opening_id, invoice_line_id, matched_qty, created_by, created_at, reason, import_batch_id)
      SELECT h.id, il.id, il.invoice_qty, :actor, now(),
             coalesce(s.reconciliation_reason,:reason), :batch
      FROM operations_historical_openings h
      JOIN operations_opening_import_rows s ON s.id=h.import_row_id
      JOIN invoice_lines il ON il.operations_order_line_id=h.operations_line_id
      JOIN invoices i ON i.id=il.invoice_id
      WHERE h.import_batch_id=:batch AND i.status='ACTIVE'
        AND coalesce(s.existing_invoice_mode,:mode)='ALL_INCLUDED'
      ORDER BY il.id"""), params)
    db.session.execute(text("""INSERT INTO operations_opening_invoice_matches
      (opening_id, invoice_line_id, matched_qty, created_by, created_at, reason, import_batch_id)
      SELECT h.id, c.invoice_line_id, c.matched_qty, :actor, now(), c.reason, :batch
      FROM operations_historical_openings h
      JOIN operations_opening_import_rows s ON s.id=h.import_row_id
      JOIN operations_opening_import_invoice_selections c ON c.stage_row_id=s.id
      WHERE h.import_batch_id=:batch AND s.existing_invoice_mode='SELECTED'
      ORDER BY c.invoice_line_id"""), params)
    budget.check()
    now = utcnow()
    result = dict(batch.summary or {}, imported_lines=int(counts['imported']),
        openings_created=int(counts['openings']), historical_qty_added=int(counts['historical']),
        unchanged_lines=int(counts['unchanged']))
    batch.state = 'COMMITTED'
    batch.summary = result
    batch.committed_by = actor.id
    batch.committed_at = batch.completed_at = batch.updated_at = now
    batch.expires_at = now + AUDIT_RETENTION
    batch.timings = {**(batch.timings or {}), 'confirm_before_commit_seconds': budget.elapsed}
    add_audit_event(module='operations', action='order_historical_opening_imported', entity_type='OpeningImportBatch',
        entity_id=batch.id, reference=batch.reference, actor_id=actor.id,
        summary=f'Imported {result["imported_lines"]} Order lines and {result["openings_created"]} historical openings atomically.',
        metadata={**result, 'sha256': batch.file_sha256, 'protocol': 'REQUEST_XLSX',
                  'existing_invoice_mode': batch.existing_invoice_mode, 'reason': batch.reconciliation_reason})
    budget.check()
    LOG.info('confirm_prepared rows=%s imported=%s openings=%s seconds=%s',
        seen, result['imported_lines'], result['openings_created'], budget.elapsed)
    from apex_runtime.notification_changes import touch_sources
    changed_source_ids = db.session.scalars(select(Stage.operations_line_id).where(
        Stage.batch_id == batch.id, Stage.status == 'VALID',
        Stage.action.in_(('NEW_LINE', 'UPDATE_LINE')), Stage.operations_line_id.is_not(None)))
    touch_sources(db.session(), sales_change=changed_source_ids)
    return dict(result, replayed=False, batch_id=batch.id, reference=batch.reference)
