"""Forward-only cloud migration runner with source, schema and data checks.

Same database and same supplied transaction for Alembic and post-verification.
No stamp, reset, downgrade, restore, database recreation, or partial commit.
The four new Factory revisions retain original-table fingerprints, including
0121's pre-upgrade permission snapshot when catching up through 0122.
"""
from __future__ import annotations
import os
import re
import sys
import time
from deploy.source_check import check_source, ROOT
from deploy.predeploy_gate import check_database, database_engine, inspect_connection

# Keep the same lock namespace as the previous cloud runner.
LOCK_KEY = 431000118
PREVIOUS_HEAD = "20261101_0118_delivery_location"
FACTORY_STEPS = (
    "20261101_0119_factory", "20261102_0120_sierra",
    "20261102_0121_factory", "20261102_0122_requester",
)


def pending_targets(manifest, current):
    chain = manifest["chain"]
    if current not in chain:
        raise RuntimeError("Unknown migration history; no automatic conversion/stamping permitted.")
    required_tail = list(FACTORY_STEPS)
    if chain[chain.index(PREVIOUS_HEAD) + 1:] != required_tail:
        raise RuntimeError("The packaged cloud continuation is not the reviewed four-revision path.")
    if chain[-1] != manifest["head"]:
        raise RuntimeError("Migration target differs from the source manifest.")
    result = []
    if chain.index(current) < chain.index(PREVIOUS_HEAD):
        result.append(PREVIOUS_HEAD)
    result.extend(revision for revision in FACTORY_STEPS if chain.index(revision) > chain.index(current))
    return result


def redact_error(exc):
    message = str(exc)
    message = re.sub(r"postgres(?:ql)?(?:\+\w+)?://[^\s'\"<>]+", "postgresql://[REDACTED]", message, flags=re.I)
    raw = os.environ.get("DATABASE_URL", "")
    if raw:
        message = message.replace(raw, "[DATABASE_URL hidden]")
        try:
            from sqlalchemy.engine import make_url
            password = make_url(raw).password
            if password:
                message = message.replace(password, "[REDACTED]")
        except Exception:
            pass
    return type(exc).__name__ + ": " + message


def apply_forward(connection, manifest, current, upgrade, inspect=inspect_connection):
    """Transaction owned by main(); injectable upgrade is used by offline tests."""
    from deploy.preservation import lock_public_tables, capture_before, verify_after
    targets = pending_targets(manifest, current)
    factory_locked = False
    for target in targets:
        snapshot = None
        if target in FACTORY_STEPS:
            if not factory_locked:
                lock_public_tables(connection)
                factory_locked = True
            # Original snapshot is captured BEFORE this exact revision, never
            # synthesized from an already-upgraded permission table.
            snapshot = capture_before(connection, target)
        print(f"APEX MIGRATION STEP: {current} -> {target}", flush=True)
        upgrade(target)
        if snapshot is not None:
            verify_after(connection, snapshot)
        current = inspect(connection, manifest)
        if current != target:
            raise RuntimeError("Revision after upgrade does not match the intended step: " + target)
    return current


def main():
    engine = None
    try:
        manifest = check_source()
        revision = check_database(manifest)
        if revision == manifest["head"]:
            print("APEX DATABASE ALREADY CURRENT: read-only verification passed; no upgrade executed.", flush=True)
            return 0
        timeout = int(os.getenv("APEX_MIGRATION_TIMEOUT_SECONDS", "900"))
        if not 60 <= timeout <= 3600:
            raise RuntimeError("APEX_MIGRATION_TIMEOUT_SECONDS must be between 60 and 3600.")
        from sqlalchemy import text
        from alembic.config import Config as AlembicConfig
        from alembic import command
        from app import create_app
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
                revision = inspect_connection(connection, manifest)
                if revision != manifest["head"]:
                    cfg = AlembicConfig(str(ROOT / "migrations/alembic.ini"))
                    cfg.set_main_option("script_location", str(ROOT / "migrations"))
                    cfg.attributes["connection"] = connection
                    # Original migration validators remain enabled. No guided
                    # local-only bypass flag is enabled on the cloud runner.
                    with app.app_context():
                        revision = apply_forward(connection, manifest, revision,
                            lambda target: command.upgrade(cfg, target))
                if inspect_connection(connection, manifest) != manifest["head"]:
                    raise RuntimeError("Final revision/schema does not match the packaged migration head.")
                print("APEX POSTCHECK PASSED; committing the migration transaction.", flush=True)
        print("APEX MIGRATION COMPLETE: " + manifest["head"], flush=True)
        return 0
    except Exception as exc:
        print("APEX MIGRATION STOPPED: " + redact_error(exc), file=sys.stderr, flush=True)
        print("No reset or stamp was attempted. Failed transaction changes roll back; sequence gaps can remain. "
              "Keep your backup and review the error; do not force an upgrade.", file=sys.stderr, flush=True)
        return 2
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
