"""Guarded forward-only migration runner for the existing cloud lineage.

Default: source validation + read-only DB preflight + transaction/advisory lock,
then upgrade and schema post-check on ONE supplied SQLAlchemy connection.
Never stamps, drops a database, or commits partial migrations itself.

Use in a DigitalOcean PRE_DEPLOY job, or the existing single-container startup hook.
"""
from __future__ import annotations
import os
from pathlib import Path
import sys
import time

from deploy.source_check import check_source, ROOT
from deploy.predeploy_gate import check_database, database_engine, inspect_connection

# Stable shared advisory key for all replicas/jobs of this deployment runner.
LOCK_KEY = 431000118


def main():
    engine = None
    try:
        manifest = check_source()
        revision = check_database(manifest)
        if revision == manifest["head"]:
            print("APEX DATABASE ALREADY CURRENT: no migration operations needed.", flush=True)
            return 0
        timeout = int(os.getenv("APEX_MIGRATION_TIMEOUT_SECONDS", "900"))
        if not 60 <= timeout <= 3600:
            raise RuntimeError("APEX_MIGRATION_TIMEOUT_SECONDS must be between 60 and 3600.")
        from sqlalchemy import text
        from alembic.config import Config as AlembicConfig
        from alembic import command
        from app import create_app
        # Creating the application registers models/CLI; it does not run migrations.
        app = create_app()
        engine = database_engine()
        with engine.connect() as connection:
            with connection.begin():
                connection.execute(text("SET LOCAL lock_timeout = '15s'"))
                connection.execute(text("SELECT set_config('statement_timeout', :value, true)"), {"value": str(timeout * 1000)})
                deadline = time.monotonic() + 90
                while not connection.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": LOCK_KEY}).scalar_one():
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Another APEX migration is active; no concurrent upgrade was started.")
                    time.sleep(2)
                # Check again after locking; another cooperating runner may have completed.
                revision = inspect_connection(connection, manifest)
                if revision != manifest["head"]:
                    cfg = AlembicConfig(str(ROOT / "migrations/alembic.ini"))
                    cfg.set_main_option("script_location", str(ROOT / "migrations"))
                    cfg.attributes["connection"] = connection
                    # The frozen historical validators remain enabled; no bypass flags are set.
                    print(f"APEX MIGRATION: {revision} -> {manifest['head']}", flush=True)
                    with app.app_context():
                        command.upgrade(cfg, manifest["head"])
                current = inspect_connection(connection, manifest)
                if current != manifest["head"]:
                    raise RuntimeError("Post-migration revision does not match the packaged head.")
                print("APEX POSTCHECK PASSED; committing the migration transaction.", flush=True)
        print("APEX MIGRATION COMPLETE: " + manifest["head"], flush=True)
        return 0
    except Exception as exc:
        message = str(exc)
        raw = os.environ.get("DATABASE_URL", "")
        if raw: message = message.replace(raw, "[DATABASE_URL hidden]")
        print("APEX MIGRATION STOPPED: " + type(exc).__name__ + ": " + message, file=sys.stderr, flush=True)
        print("The runner does not stamp, reset, or ignore failed validations. Review the error and retain the backup.", file=sys.stderr, flush=True)
        return 2
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
