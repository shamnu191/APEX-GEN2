#!/usr/bin/env python3
"""Read-only 0101 schema/protocol checks on the application's existing connection.

No migrations, retries, cleanup or business writes. No credentials, workbook
contents, SQL text from running sessions, filenames or personal names printed.
Run only after reviewing the configured target; this does not certify deployment.
"""
from __future__ import annotations
import json
from pathlib import Path
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnose_imports_0099 import dependencies
EXPECTED = '20261026_0101'


def collect():
    from SIERRA_HEALTHCARE.app import create_app
    from SIERRA_HEALTHCARE.app.extensions import db
    from sqlalchemy import inspect, text
    app = create_app()
    result = {'read_only': True, 'expected_head': EXPECTED, 'dependencies': dependencies(),
              'normal_import_execution': 'request-driven; no separate worker required',
              'production_acceptance': 'NOT_ESTABLISHED_BY_THIS_DIAGNOSTIC'}
    with app.app_context(), db.engine.connect() as conn:
        if conn.dialect.name != 'postgresql':
            raise RuntimeError('The canonical PostgreSQL connection is required.')
        with conn.begin():
            conn.execute(text('SET TRANSACTION READ ONLY'))
            conn.execute(text("SET LOCAL statement_timeout='5s'"))
            conn.execute(text("SET LOCAL lock_timeout='2s'"))
            inspector = inspect(conn)
            tables = set(inspector.get_table_names())
            result['database_revisions'] = list(conn.execute(text('SELECT version_num FROM alembic_version')).scalars()) if 'alembic_version' in tables else []
            result['revision_matches'] = result['database_revisions'] == [EXPECTED]
            required = {
                'operations_opening_import_batches': ['expires_at', 'cleaned_at', 'validation_cursor', 'source_digest', 'validated_digest'],
                'operations_opening_import_rows': ['input_snapshot', 'operations_line_id', 'batch_id'],
                'operations_historical_openings': ['operations_line_id', 'import_row_id'],
                'operations_opening_invoice_matches': ['opening_id', 'invoice_line_id'],
            }
            result['schema'] = {}
            for table, needed in required.items():
                if table not in tables:
                    result['schema'][table] = {'missing_table': True}
                    continue
                cols = inspector.get_columns(table)
                result['schema'][table] = {
                    'missing_columns': sorted(set(needed) - {c['name'] for c in cols}),
                    'identity_type': next((str(c['type']) for c in cols if c['name'] == 'id'), None),
                    'indexes': [i['name'] for i in inspector.get_indexes(table)],
                }
            result['legacy_protocol_fence_enabled'] = bool(conn.execute(text("""SELECT EXISTS (
                SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
                JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname=current_schema() AND c.relname='operations_opening_import_batches'
                AND t.tgname='trg_ops_import_protocol_0101' AND t.tgenabled IN ('O','A'))""")).scalar_one())
            if 'operations_order_lines' in tables:
                result['signed_price_checks'] = sorted(c['name'] for c in inspector.get_check_constraints('operations_order_lines') if c['name'] in {'ck_operations_lines_price_wo_finite','ck_operations_lines_price_w_finite'})
            if 'operations_opening_import_batches' in tables:
                result['protocol_state_counts'] = [dict(r) for r in conn.execute(text('SELECT source_kind,state,count(*) AS attempts FROM operations_opening_import_batches GROUP BY source_kind,state ORDER BY source_kind,state')).mappings()]
            result['lock_wait_counts'] = [dict(r) for r in conn.execute(text("SELECT state,wait_event_type,count(*) AS connections FROM pg_stat_activity WHERE datname=current_database() GROUP BY state,wait_event_type")).mappings()]
    return result


def main():
    start = time.monotonic()
    try:
        result = collect()
        code = 0
    except Exception as exc:
        result = {'read_only': True, 'status': 'DIAGNOSTIC_NOT_COMPLETED',
                  'error_type': type(exc).__name__, 'dependencies': dependencies(),
                  'message': 'Initialization/query failed. No repairs were attempted. Check dependencies, target configuration and migration provenance without resetting or stamping.'}
        code = 2
    result['elapsed_seconds'] = round(time.monotonic() - start, 3)
    print(json.dumps(result, indent=2, default=str))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
