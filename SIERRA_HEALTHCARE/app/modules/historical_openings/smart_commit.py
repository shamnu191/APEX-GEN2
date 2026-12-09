"""Confirm a saved Sales PO comparison in one bounded PostgreSQL transaction."""
from __future__ import annotations

import hmac
from collections import defaultdict
from types import SimpleNamespace

from sqlalchemy import select, text, func
from flask import g, has_request_context

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User, UserModulePermission
from SIERRA_HEALTHCARE.app.core.references import reserve_reference_span
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from .models import OpeningImportRow as Stage, SalesPOImportChange as Change
from .rules import OpeningValidationError
from .importing import _staged_chunks, _lock_target_lines, validate_penalty_parents
from .request_imports import (RequestBudget, raw_input, digest_row, EMPTY_DIGEST,
                              ensure_current, AUDIT_RETENTION)
from .request_commit import line_insert_sql
from .smart_comparison import (evaluate_smart_chunk, require_import_actor, StaleComparison,
                               EDITABLE_FIELDS, REFERENCE_FIELDS, DERIVED_FIELDS)
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder
from SIERRA_HEALTHCARE.app.modules.operations.po_status import (status_intents, apply_po_status, POStatusError)
from SIERRA_HEALTHCARE.app.modules.operations.doe_import import DOE_FIELDS


def _change_snapshot(row):
    return {key: getattr(row, key) for key in ('field_name', 'column_label', 'value_type',
                                              'change_type', 'old_value', 'new_value')}


def _create_smart_parents(batch_id, actor_id, budget):
    """A newly appeared parent is a conflict, never silently adopted."""
    candidates = '''SELECT DISTINCT s.po_number FROM operations_opening_import_rows s
      WHERE s.batch_id=:batch AND s.status='VALID' AND s.action='NEW_LINE'
        AND s.operations_order_id IS NULL'''
    count = int(db.session.execute(text('SELECT count(*) FROM (' + candidates + ') p'), {'batch': batch_id}).scalar_one())
    if not count:
        return
    prefix, first, pad = reserve_reference_span('OPS', count)
    budget.check(database=True)
    # Deliberately no ON CONFLICT DO NOTHING: a parent created after the fresh
    # comparison is protected by its real unique constraint and rolls us back.
    created_order_ids = list(db.session.execute(text('''WITH candidates AS (''' + candidates + '''), numbered AS (
      SELECT po_number,(:first+row_number() OVER (ORDER BY po_number)-1)::text n FROM candidates)
      INSERT INTO operations_orders (operations_ref,external_po_number,created_by,updated_by,created_at,updated_at)
      SELECT :prefix || lpad(n,greatest(:pad,length(n)),'0'),po_number,:actor,:actor,now(),now()
      FROM numbered ORDER BY po_number RETURNING id'''), {'batch': batch_id, 'actor': actor_id, 'prefix': prefix, 'first': first, 'pad': pad}).scalars())
    if len(created_order_ids) != count:
        raise StaleComparison('The new PO parent set changed during confirmation. Compare the workbook again.')
    from SIERRA_HEALTHCARE.app.modules.notifications.new_pos import capture_bulk_created_po_ids
    capture_bulk_created_po_ids(db.session, created_order_ids)


def _update_existing(batch_id, actor_id, budget):
    """One UPDATE per changed column across all its lines, never a row loop."""
    fields = list(db.session.execute(select(Change.field_name).where(Change.batch_id == batch_id)
                                    .distinct().order_by(Change.field_name)).scalars())
    if any(field not in EDITABLE_FIELDS | DERIVED_FIELDS | DOE_FIELDS | {'po_status'} for field in fields):
        raise OpeningValidationError('The saved comparison contains an unsupported update column.')
    # Calculated effects and requested targets are normalized audit evidence.
    # They never become a direct UPDATE of Remaining, totals or stock values.
    fields = [field for field in fields if field in EDITABLE_FIELDS and field not in {'quantity','invoiced_qty','historical_remaining_adjustment','opening_invoiced_overlap_qty'}]
    base = ''' FROM operations_opening_import_rows s
      WHERE s.batch_id=:batch AND s.status='VALID' AND s.action='UPDATE_LINE'
        AND s.operations_line_id=l.id
        AND EXISTS (SELECT 1 FROM operations_po_import_changes c
                    WHERE c.stage_row_id=s.id AND c.field_name=:field)'''
    for field in fields:
        budget.check(database=True)
        # Identifiers come only from this source allowlist. Uploaded values are
        # bind data or validated snapshot values, never SQL fragments.
        if field in {'delivered', 'historical_remaining_adjustment'}:
            expression = "(s.payload->>'" + field + "')::bigint"
        elif field == 'is_cancelled':
            expression = "(s.payload->>'is_cancelled')::boolean"
        elif field == 'quantity':
            expression = 's.po_qty'
        elif field == 'facility_type_id':
            # Canonical Facility Type FK is re-resolved into the validated JSON
            # snapshot; Stage has no duplicated facility_type_id column.
            expression = "(s.payload->>'facility_type_id')::bigint"
        elif field in REFERENCE_FIELDS:
            expression = 's.' + field
        elif field in {'price_wo_vat', 'adjustment_value'}:
            expression = "(s.payload->>'" + field + "')::numeric(18,3)"
        elif field == 'vat_rate':
            expression = "(s.payload->>'vat_rate')::smallint"
        elif field == 'schedule_date':
            expression = "(s.payload->>'schedule_date')::date"
        else:
            expression = "s.payload->>'" + field + "'"
        db.session.execute(text('UPDATE operations_order_lines l SET ' + field + '=' + expression + base),
                           {'batch': batch_id, 'field': field})
        if field == 'po_type_id':
            db.session.execute(text('UPDATE operations_order_lines l SET type=' +
                "s.payload->>'po_type'" + base), {'batch': batch_id, 'field': field})
        if field in {'supervisor_user_id', 'salesman_user_id'}:
            display_field = 'supervisor' if field == 'supervisor_user_id' else 'med_rep'
            db.session.execute(text('UPDATE operations_order_lines l SET ' + display_field +
                "=s.payload->>'" + display_field + "'" + base), {'batch': batch_id, 'field': field})
    if 'price_wo_vat' in fields or 'vat_rate' in fields:
        budget.check(database=True)
        db.session.execute(text('''UPDATE operations_order_lines l
          SET price_w_vat=(s.payload->>'price_w_vat')::numeric(18,3)
          FROM operations_opening_import_rows s WHERE s.batch_id=:batch AND s.operations_line_id=l.id
          AND EXISTS (SELECT 1 FROM operations_po_import_changes c WHERE c.stage_row_id=s.id
                      AND c.field_name IN ('price_wo_vat','vat_rate'))'''), {'batch': batch_id})
    if 'adjustment_description' in fields:
        db.session.execute(text('''UPDATE operations_order_lines l SET product_description=l.adjustment_description
          WHERE l.line_type='PENALTY' AND l.item_id IS NULL AND EXISTS (
            SELECT 1 FROM operations_po_import_changes c WHERE c.batch_id=:batch
              AND c.operations_line_id=l.id AND c.field_name='adjustment_description')'''), {'batch': batch_id})
    if {'quantity', 'historical_remaining_adjustment'} & set(fields):
        # Same legacy workflow cache as sync_operations_quantities. The public
        # Remaining calculation continues to use canonical invoice/booking/hold
        # aggregates; historical openings and stock transactions are untouched.
        db.session.execute(text('''UPDATE operations_order_lines l
          SET remaining=greatest(0,l.quantity-coalesce(l.on_hold,0)-coalesce(l.booked,0)+l.historical_remaining_adjustment)
          WHERE EXISTS (SELECT 1 FROM operations_po_import_changes c WHERE c.batch_id=:batch
            AND c.operations_line_id=l.id AND c.field_name IN ('quantity','historical_remaining_adjustment'))'''), {'batch': batch_id})
    budget.check(database=True)
    actual_fields = ','.join("'" + field + "'" for field in sorted(EDITABLE_FIELDS | DOE_FIELDS | {'po_status'}))
    changed = db.session.execute(text('''UPDATE operations_order_lines l SET updated_at=now()
      WHERE EXISTS (SELECT 1 FROM operations_po_import_changes c
                    WHERE c.batch_id=:batch AND c.operations_line_id=l.id
                      AND c.field_name IN (''' + actual_fields + '))'), {'batch': batch_id}).rowcount
    return int(changed or 0)


def commit_smart_comparison(batch, *, actor, expected_version, correction_reason=None):
    require_import_actor(actor)
    if batch.state == 'COMMITTED':
        return dict(batch.summary or {}, replayed=True, batch_id=str(batch.id), reference=batch.reference)
    ensure_current(batch)
    if type(expected_version) is not int or expected_version != batch.version:
        raise StaleComparison('The comparison version changed. Review a fresh comparison before confirming.')
    if batch.comparison_version != 1 or batch.state != 'VALID' or batch.processed_rows != batch.total_rows or not batch.compared_at:
        raise OpeningValidationError('Every row must finish comparison without invalid or conflicting records before confirmation.')
    if (batch.summary or {}).get('header_errors'):
        raise OpeningValidationError('Correct the workbook heading errors and upload a fresh comparison before confirming.')
    if not batch.source_digest or not hmac.compare_digest(batch.source_digest, batch.validated_digest or ''):
        raise OpeningValidationError('The validated source does not match its saved workbook fingerprint.')
    budget = RequestBudget('confirm', 55)
    budget.check(database=True)
    # A current user row remains protected through the final transaction.
    db.session.execute(select(User).where(User.id == actor.id).with_for_update(key_share=True)
        .execution_options(populate_existing=True)).scalar_one()
    from SIERRA_HEALTHCARE.app.core.access_models import UserSubmoduleGrant
    from apex_runtime.user_access import invalidate_user
    db.session.execute(select(UserSubmoduleGrant).where(UserSubmoduleGrant.user_id == actor.id)
        .order_by(UserSubmoduleGrant.id).with_for_update(of=UserSubmoduleGrant, read=True)
        .execution_options(populate_existing=True)).scalars().all()
    invalidate_user(actor.id)
    require_import_actor(actor)
    # Lock target Sales PO headers in deterministic order before revalidating
    # the uploaded line snapshot. PO Status belongs to a parent, not a line.
    status_inputs = [raw_input(row) for chunk in _staged_chunks(batch.id) for row in chunk]
    try:
        intents = status_intents(status_inputs)
    except POStatusError as exc:
        raise OpeningValidationError(str(exc)) from None
    # DOE touches its parent timestamp. Lock every targeted parent exclusively
    # before any line in a DOE/status batch; a later SHARE-to-UPDATE upgrade
    # could deadlock with another user's import waiting on the same line.
    locked_ids = _lock_target_lines(batch.id,
        exclusive_parents=bool(intents or (batch.summary or {}).get('doe_changed_lines')
            or (batch.summary or {}).get('classification_changed_lines')))
    quantity_plans=[]
    quantity_stages=[]
    seen = 0
    chain = EMPTY_DIGEST
    for rows in _staged_chunks(batch.id):
        budget.check(database=True)
        if any(row.status not in {'VALID', 'UNCHANGED'} for row in rows):
            raise OpeningValidationError('The comparison contains an invalid/conflicting row. No partial apply is permitted.')
        parsed = []
        for row in rows:
            source = raw_input(row)
            chain = digest_row(chain, row.excel_row, row.fingerprint)
            parsed.append((source, row.input_snapshot.get('_parse_errors', [])))
            seen += 1
        records = evaluate_smart_chunk(parsed, batch, actor=actor,
            expected={row.excel_row: row for row in rows}, lock=True, locked_line_ids=locked_ids)
        stored = defaultdict(list)
        for change in db.session.execute(select(Change).where(Change.stage_row_id.in_([r.id for r in rows]))
                                         .order_by(Change.field_name)).scalars():
            stored[change.stage_row_id].append(_change_snapshot(change))
        for record, original in zip(records, rows):
            if record['status'] not in {'VALID', 'UNCHANGED'}:
                reason = record['errors'][0]['reason'] if record['errors'] else 'Current validation failed.'
                raise StaleComparison(f"Excel row {record['excel_row']}: {reason} Compare again before confirming.")
            plan=record['payload'].get('_quantity_correction')
            if plan:
                from SIERRA_HEALTHCARE.app.modules.operations.quantity_corrections import CorrectionPlan
                quantity_plans.append(CorrectionPlan(**plan))
                quantity_stages.append(SimpleNamespace(id=original.id,operations_line_id=original.operations_line_id,po_number=original.po_number,line_number=original.line_number))
            if record['action'] != original.action or record['status'] != original.status:
                raise StaleComparison(f'Excel row {original.excel_row}: the proposed action changed after comparison.')
            if sorted(record['_changes'], key=lambda c: c['field_name']) != stored[original.id]:
                raise StaleComparison(f'Excel row {original.excel_row}: the saved field differences changed. Compare again.')
    if seen != batch.total_rows or not hmac.compare_digest(chain, batch.source_digest):
        raise OpeningValidationError('The saved workbook source changed. The entire transaction was cancelled.')
    budget.check(database=True)
    validate_penalty_parents(batch.id, mark_errors=False)
    counts = db.session.execute(text('''SELECT
      count(*) FILTER (WHERE status='VALID' AND action='NEW_LINE') new_lines,
      count(*) FILTER (WHERE status='VALID' AND action='UPDATE_LINE') changed_lines,
      count(*) FILTER (WHERE status='UNCHANGED') unchanged,
      count(*) FILTER (WHERE status='VALID' AND action='NEW_LINE' AND historical_invoiced_qty IS NOT NULL) openings
      FROM operations_opening_import_rows WHERE batch_id=:batch'''), {'batch': batch.id}).mappings().one()
    from .routing_changes import apply_import_routing
    routing_impact = apply_import_routing(batch, actor=actor, reason=correction_reason)
    budget.check(database=True)
    _create_smart_parents(batch.id, actor.id, budget)
    budget.check(database=True)
    inserted = db.session.execute(text(line_insert_sql()), {'batch': batch.id}).rowcount
    if int(inserted or 0) != int(counts['new_lines']):
        raise StaleComparison('The canonical parent/line set changed. Compare again; no partial apply was committed.')
    db.session.execute(text('''UPDATE operations_opening_import_rows s
      SET operations_line_id=l.id,operations_order_id=o.id FROM operations_orders o
      JOIN operations_order_lines l ON l.operations_order_id=o.id
      WHERE s.batch_id=:batch AND s.status='VALID' AND s.action='NEW_LINE'
        AND o.external_po_number=s.po_number AND l.line_number=s.line_number'''), {'batch': batch.id})
    budget.check(database=True)
    created_openings = db.session.execute(text('''INSERT INTO operations_historical_openings
      (operations_line_id,original_po_qty,imported_remaining_qty,historical_invoiced_qty,
       import_batch_id,import_row_id,created_by,created_at,version)
      SELECT s.operations_line_id,s.po_qty,s.imported_remaining_qty,s.historical_invoiced_qty,
             :batch,s.id,:actor,now(),1 FROM operations_opening_import_rows s
      WHERE s.batch_id=:batch AND s.status='VALID' AND s.action='NEW_LINE'
        AND s.historical_invoiced_qty IS NOT NULL ORDER BY s.operations_line_id'''),
      {'batch': batch.id, 'actor': actor.id}).rowcount
    if int(created_openings or 0) != int(counts['openings']):
        raise OpeningValidationError('Historical opening count changed; the entire import was rolled back.')
    if any(p.changed for p in quantity_plans):
        from SIERRA_HEALTHCARE.app.modules.operations.quantity_corrections import apply_correction_batch
        from .services import require_reason
        reason=require_reason(correction_reason or batch.reconciliation_reason)
        batch.reconciliation_reason=reason
        for offset in range(0,len(quantity_plans),500):
            budget.check(database=True)
            created_openings += apply_correction_batch(quantity_plans[offset:offset+500],actor=actor,reason=reason,source='Excel',batch=batch,stages=quantity_stages[offset:offset+500])
    changed = _update_existing(batch.id, actor.id, budget)
    from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_services import apply_import_doe_plans
    doe_changed = 0
    doe_reason = correction_reason or batch.reconciliation_reason
    if (batch.summary or {}).get('doe_correction_requires_reason'):
        from .services import require_reason
        doe_reason = require_reason(doe_reason)
        batch.reconciliation_reason = doe_reason
    if (batch.summary or {}).get('doe_changed_lines'):
        for stages in _staged_chunks(batch.id):
            if any((stage.payload or {}).get('_doe_plan', {}).get('changed') for stage in stages):
                budget.check(database=True)
                try:
                    doe_changed += apply_import_doe_plans(stages, actor=actor, batch=batch, reason=doe_reason)
                except (ValueError, PermissionError) as exc:
                    raise OpeningValidationError(str(exc)) from None
    # Re-read and lock each parent after the line upserts. Enforce the
    # authoritative PO-wide transition once even if 100 line rows supplied it.
    if intents:
        parents = list(db.session.scalars(select(OperationsOrder).where(
            OperationsOrder.external_po_number.in_(sorted(intents)))
            .order_by(OperationsOrder.id).with_for_update()
            .execution_options(populate_existing=True)))
        parents_by_number = {po.external_po_number: po for po in parents}
        if set(parents_by_number) != set(intents):
            raise StaleComparison('A Sales PO parent changed during import. Preview again.')
        for number, status in sorted(intents.items()):
            budget.check(database=True)
            try:
                apply_po_status(parents_by_number[number], status, actor_id=actor.id,
                                source='Excel Upload', import_reference=batch.reference)
            except POStatusError as exc:
                raise StaleComparison(f'PO {number}: {exc} Recheck the workbook preview.') from None
    if changed != int(counts['changed_lines']):
        raise OpeningValidationError('Changed-line count differs from the confirmed comparison; the entire import was rolled back.')
    budget.check(database=True)
    applied = db.session.execute(text('''UPDATE operations_po_import_changes
      SET applied_by=:actor,applied_at=now() WHERE batch_id=:batch AND applied_at IS NULL'''),
      {'batch': batch.id, 'actor': actor.id}).rowcount
    # One central Audit record for every accepted field, written set-wise in the
    # same transaction. There are no row-level events for unchanged lines.
    db.session.execute(text('''INSERT INTO audit_events
      (created_at,actor_id,module,entity_type,entity_id,reference,action,summary,metadata)
      SELECT now(),:actor,'operations','operations_order_line',c.operations_line_id,CAST(:reference AS text),
             CASE WHEN c.change_type IN ('REQUESTED_TARGET','DERIVED_EFFECT')
                  THEN 'operations_excel_effect_confirmed' ELSE 'operations_excel_field_updated' END,
             c.column_label || CASE WHEN c.change_type IN ('REQUESTED_TARGET','DERIVED_EFFECT')
                  THEN ' calculated effect confirmed with Sales PO import.' ELSE ' updated by confirmed Sales PO import.' END,
             jsonb_build_object('import_batch_id',c.batch_id,'import_reference',CAST(:reference AS text),
               'operations_order_id',c.operations_order_id,'operations_line_id',c.operations_line_id,
               'source_row',s.excel_row,'po_number',s.po_number,'line_number',s.line_number,
               'field',c.field_name,'column',c.column_label,'old',c.old_value,'new',c.new_value,
               'change_type',c.change_type,'comparison_version',CAST(:version AS integer))
      FROM operations_po_import_changes c JOIN operations_opening_import_rows s ON s.id=c.stage_row_id
      WHERE c.batch_id=:batch ORDER BY c.id'''),
      {'batch': batch.id, 'actor': actor.id, 'reference': batch.reference, 'version': batch.version})
    now = utcnow()
    result = dict(batch.summary or {}, updated_lines=changed, imported_lines=int(inserted or 0),
        unchanged_lines=int(counts['unchanged']), applied_changes=int(applied or 0), openings_created=int(created_openings or 0), doe_changed_lines=doe_changed, failed_lines=0)
    result.pop('classification_preview', None)
    if routing_impact is not None:
        result['classification_impact'] = {key: value for key, value in routing_impact.items()
            if key != 'confirmation_token'}
    batch.state = 'COMMITTED'
    batch.summary = result
    batch.committed_by = actor.id
    batch.committed_at = batch.completed_at = batch.updated_at = now
    batch.expires_at = now + AUDIT_RETENTION
    batch.timings = {**(batch.timings or {}), 'confirm_before_commit_seconds': budget.elapsed}
    add_audit_event(module='operations', action='order_smart_import_applied', entity_type='OpeningImportBatch',
        entity_id=batch.id, reference=batch.reference, actor_id=actor.id,
        summary=f'Confirmed Sales PO import: {changed} existing lines updated, {int(inserted or 0)} new lines, {int(counts["unchanged"])} unchanged.',
        metadata={**result, 'sha256': batch.file_sha256, 'comparison_version': batch.version,
                  'file_name': batch.file_name, 'protocol': 'REQUEST_XLSX'})
    budget.check()
    from apex_runtime.notification_changes import touch_sources
    changed_source_ids = db.session.scalars(select(Stage.operations_line_id).where(
        Stage.batch_id == batch.id, Stage.status == 'VALID',
        Stage.action.in_(('NEW_LINE', 'UPDATE_LINE')), Stage.operations_line_id.is_not(None)))
    touch_sources(db.session(), sales_change=changed_source_ids)
    return dict(result, replayed=False, batch_id=str(batch.id), reference=batch.reference)
