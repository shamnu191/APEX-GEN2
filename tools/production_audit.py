"""Read-only PostgreSQL identity/revision audit; no Flask startup or migrations.

Run with the existing secret environment. Missing Life configuration is reported
independently so Healthcare can still be inspected before the first two-DB
deployment. No database URL, password, user record or transaction is printed.
"""
from pathlib import Path
import json
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool
from apex_runtime.configuration import normalize_postgres_url


def main():
    load_dotenv(ROOT / '.env', override=False)
    results = {}
    failed = False
    for workspace, key in (('healthcare', 'DATABASE_URL'), ('life', 'SIERRA_LIFE_DATABASE_URL')):
        engine = None
        if not os.getenv(key, '').strip():
            results[workspace] = {'status': 'not_configured', 'variable': key}
            failed = True
            continue
        try:
            url = normalize_postgres_url(key, os.environ[key])
            engine = create_engine(url, poolclass=NullPool,
                connect_args={'connect_timeout': 5, 'application_name': 'apex_readonly_production_audit'})
            with engine.connect() as connection:
                connection.execute(text('SET TRANSACTION READ ONLY'))
                connection.execute(text("SET LOCAL statement_timeout = '10s'"))
                entry = dict(connection.execute(text(
                    "SELECT current_database() AS database, inet_server_addr()::text AS server_address, "
                    "inet_server_port() AS server_port, current_setting('server_version') AS postgres_version, "
                    "current_setting('transaction_read_only') AS transaction_read_only"
                )).mappings().one())
                for table in ('alembic_version', 'alembic_version_life'):
                    present = connection.scalar(text('SELECT to_regclass(:name)'), {'name': 'public.' + table})
                    entry[table] = list(connection.scalars(text('SELECT version_num FROM public.' + table))) if present else None
                present = connection.scalar(text("SELECT to_regclass('public.apex_database_identity')"))
                entry['identity'] = dict(connection.execute(text(
                    'SELECT workspace, instance_id::text FROM public.apex_database_identity WHERE id=1'
                )).mappings().one()) if present else None
                results[workspace] = {'status': 'read_only_audit_complete', **entry}
        except Exception as exc:
            # Exceptions from SQLAlchemy/libpq can contain authentication data.
            results[workspace] = {'status': 'failed', 'error_type': type(exc).__name__,
                                  'action': 'Check the existing connection and network access; credentials were not printed.'}
            failed = True
        finally:
            if engine is not None:
                engine.dispose()
    print(json.dumps({'read_only': True, 'databases': results}, indent=2))
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
