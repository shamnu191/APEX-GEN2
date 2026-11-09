#!/usr/bin/env python3
"""Read-only preflight for 0090 A/B -> 0091. Does not import/start the ERP."""
import importlib.util
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]


def main():
    load_dotenv(ROOT / '.env', override=False)
    engine = None
    try:
        url = make_url(os.environ.get('DATABASE_URL', ''))
        if url.drivername not in ('postgresql', 'postgresql+psycopg'):
            print('BLOCKED: DATABASE_URL must point to PostgreSQL. No credentials printed.')
            return 2
        url = url.set(drivername='postgresql+psycopg')
        print('READ-ONLY HOLDING COMPATIBILITY CHECK')
        print('Target: host=%s | port=%s | database=%s | credentials=HIDDEN' % (url.host, url.port or 5432, url.database))
        spec = importlib.util.spec_from_file_location('holding_compat_preflight', ROOT / 'migrations' / 'holding_0090_compat.py')
        compat = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(compat)
        engine = create_engine(url, connect_args={'connect_timeout': 8})
        with engine.connect() as conn:
            conn.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
            conn.execute(text("SET LOCAL statement_timeout='60s'"))
            revisions = list(conn.scalars(text('SELECT version_num FROM alembic_version')))
            print('Database revision: ' + ', '.join(revisions))
            variant = compat.inspect_variant(conn)
            print('Active schema: Version ' + variant)
            if revisions != ['20261022_0090']:
                print('This preflight targets revision 20261022_0090. No changes made. Review the actual revision before upgrading.')
                return 2
            if variant == 'B':
                counts = compat.validate_b_data(conn)
                for name, value in counts.items():
                    print('%s: %s' % (name, value))
            conn.rollback()
        print('PASS: compatible with the corrected ONLINE 0091 migration. This check made no changes.')
        print('Stop ERP processes and retain a current backup before normal flask db upgrade. Do not stamp/reset.')
        return 0
    except Exception as exc:
        if type(exc).__name__ == 'HoldingCompatibilityError':
            print(str(exc))
        else:
            print('BLOCKED: check failed (%s). No credentials or exception details printed.' % type(exc).__name__)
        return 2
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == '__main__':
    raise SystemExit(main())
