#!/usr/bin/env python3
"""Read-only import diagnostics (updated for 0100; filename retained for compatibility). No file contents, SQL text or credentials printed.

Run from the application root in the SAME environment as the web/worker:
  python tools/diagnose_imports_0099.py
  python tools/diagnose_imports_0099.py --job-id 123
Reads only; no migrations, stamp, repairs, retries or business writes.
"""
from __future__ import annotations
import argparse
from importlib.metadata import version, PackageNotFoundError
import json
from pathlib import Path
try:
    import resource
except ImportError:
    resource=None
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
ROOT=Path(__file__).resolve().parents[1]
EXPECTED_HEAD='20261026_0100'


def dependencies():
    result={}
    for name in ('Flask','Flask-SQLAlchemy','SQLAlchemy','alembic','psycopg','openpyxl','gunicorn'):
        try:result[name]=version(name)
        except PackageNotFoundError:result[name]='NOT_INSTALLED'
    return result


def collect(job_id=None):
    from SIERRA_HEALTHCARE.app import create_app
    from SIERRA_HEALTHCARE.app.extensions import db
    from sqlalchemy import inspect,text
    from alembic.script import ScriptDirectory
    from alembic.config import Config
    app=create_app()
    out={'code_expected_head':EXPECTED_HEAD,'dependencies':dependencies(),'read_only':True,
         'live_cloud_tested':False,'notes':['Output identifies schema/waits; it does not by itself establish the reported production timeout root cause.']}
    cfg=Config(str(ROOT/'migrations/alembic.ini'))
    cfg.set_main_option('script_location',str(ROOT/'migrations'))
    out['code_heads']=ScriptDirectory.from_config(cfg).get_heads()
    with app.app_context(), db.engine.connect() as conn:
        if conn.dialect.name!='postgresql':raise RuntimeError('Canonical PostgreSQL connection required.')
        with conn.begin():
            conn.execute(text('SET TRANSACTION READ ONLY'))
            conn.execute(text("SET LOCAL statement_timeout='5s'"))
            conn.execute(text("SET LOCAL lock_timeout='2s'"))
            # No server host, database name, user name or connection URL exposed.
            out['postgres_version']=conn.execute(text('SHOW server_version')).scalar_one()
            out['pool']={'status':db.engine.pool.status(),'configured_size':app.config['SQLALCHEMY_ENGINE_OPTIONS'].get('pool_size'),
                         'configured_overflow':app.config['SQLALCHEMY_ENGINE_OPTIONS'].get('max_overflow'),
                         'timeout_seconds':app.config['SQLALCHEMY_ENGINE_OPTIONS'].get('pool_timeout')}
            inspector=inspect(conn)
            tables=set(inspector.get_table_names())
            out['database_revisions']=list(conn.execute(text('SELECT version_num FROM alembic_version')).scalars()) if 'alembic_version' in tables else []
            out['revision_matches_code']=set(out['database_revisions'])==set(out['code_heads'])
            required={'operations_order_lines':['line_type','adjustment_value','adjustment_description'],
                      'operations_opening_import_batches':['request_key','job_operation','lease_token','lease_until','processed_rows','error_code','timings','single_attempt','dismissed_at','dismissed_by'],
                      'operations_opening_import_rows':['batch_id','excel_row','operations_line_id'],
                      'operations_import_file_chunks':['batch_id','ordinal','content'],
                      'operations_import_workers':['last_seen_at','current_batch_id','phase','code_revision'],
                      'operations_historical_openings':['operations_line_id','historical_invoiced_qty'],
                      'operations_opening_invoice_matches':['opening_id','invoice_line_id'],
                      'invoice_lines':['operations_order_line_id'], 'items':['nupco_code']}
            out['schema']={}
            for name,columns in required.items():
                if name not in tables:
                    out['schema'][name]={'missing_table':True};continue
                actual={c['name'] for c in inspector.get_columns(name)}
                out['schema'][name]={'missing_columns':sorted(set(columns)-actual),
                    'indexes':[{'name':i['name'],'columns':i.get('column_names'),'unique':i.get('unique',False)} for i in inspector.get_indexes(name)],
                    'unique_constraints':[{'name':i.get('name'),'columns':i.get('column_names')} for i in inspector.get_unique_constraints(name)]}
            # Do not select pg_stat_activity.query: it can contain uploaded/private data.
            out['connection_states']=[dict(r) for r in conn.execute(text("SELECT state,wait_event_type,wait_event,count(*) AS connections FROM pg_stat_activity WHERE datname=current_database() GROUP BY state,wait_event_type,wait_event ORDER BY connections DESC")).mappings()]
            out['waits']=[dict(r) for r in conn.execute(text("SELECT pid,state,wait_event_type,wait_event,pg_blocking_pids(pid) AS blocking_pids,extract(epoch FROM (clock_timestamp()-xact_start))::bigint AS transaction_age_seconds,extract(epoch FROM (clock_timestamp()-query_start))::bigint AS query_age_seconds FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND (wait_event_type='Lock' OR state='idle in transaction') ORDER BY xact_start NULLS LAST LIMIT 30")).mappings()]
            if 'operations_opening_import_batches' in tables and not out['schema']['operations_opening_import_batches']['missing_columns']:
                out['job_states']=[dict(r) for r in conn.execute(text('SELECT state,count(*) AS jobs FROM operations_opening_import_batches GROUP BY state')).mappings()]
                # Metadata only: no workbook rows, file names, raw SQL or user names.
                out['active_attempt_groups']=[dict(r) for r in conn.execute(text("SELECT state,single_attempt,count(*) AS attempts,min(created_at) AS oldest_created_at FROM operations_opening_import_batches WHERE source_kind='XLSX' AND dismissed_at IS NULL AND state IN ('QUEUED','VALIDATING','REVALIDATING','VALID','COMMIT_QUEUED','COMMITTING') GROUP BY state,single_attempt ORDER BY state,single_attempt")).mappings()]
                if job_id:
                    out['job']=dict(conn.execute(text('SELECT id,state,version,job_operation,processed_rows,total_rows,attempt,error_code,created_at,started_at,completed_at,lease_until,timings,single_attempt,dismissed_at,dismissed_by FROM operations_opening_import_batches WHERE id=:id'),{'id':job_id}).mappings().one_or_none() or {})
            if 'operations_import_workers' in tables:
                out['workers']=[dict(r) for r in conn.execute(text("SELECT id,last_seen_at,current_batch_id,phase,processed_rows,total_rows,code_revision FROM operations_import_workers ORDER BY last_seen_at DESC LIMIT 10")).mappings()]
    return out


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job-id',type=int)
    args=parser.parse_args(argv)
    started=time.monotonic()
    try:
        out=collect(args.job_id);code=0
    except Exception as exc:
        # Printing str(exc) or traceback may disclose credentials/raw SQL.
        out={'read_only':True,'status':'DIAGNOSTIC_NOT_COMPLETED','error_type':type(exc).__name__,
             'dependencies':dependencies(),'message':'Initialization/query failed. Check installed dependencies, configured canonical PostgreSQL, permissions and migration provenance. No repairs were attempted.'};code=2
    out['elapsed_seconds']=round(time.monotonic()-started,3)
    out['process_peak_rss_kib']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss if resource else None
    print(json.dumps(out,indent=2,default=str))
    return code


if __name__=='__main__':raise SystemExit(main())
