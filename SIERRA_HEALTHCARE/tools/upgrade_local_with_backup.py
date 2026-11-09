#!/usr/bin/env python3
"""Local controlled-flow upgrade: precheck, full custom-format backup, upgrade.

Without --apply this only checks source/schema. RUN_ERP.bat may separately offer
the guided, explicitly confirmed local updater. Direct --apply requires
--test-copy or --ack-tested-copy acknowledgement before DDL.
Only loopback PostgreSQL targets are supported. Secrets never enter CLI arguments.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import local_upgrade_contracts as contracts

ROOT = Path(__file__).resolve().parents[1]
TARGET = contracts.TARGET
PARENT = contracts.DRQ_APPROVAL
SUPPORTED_PARENTS = contracts.REVIEWED_CHAIN[:-1]
AUTHENTIC_0102 = "626e6131773a6bfb6d9dc06f9bb86b69d682db65f7d5e1ba8900ec239a7a69b6"


def source_history():
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    contracts.verify_source_files(ROOT)
    path = ROOT / "migrations/versions/20261026_0102_local_workflows_and_experience.py"
    if not path.is_file() or hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != AUTHENTIC_0102:
        raise ValueError("The authentic 0102 migration is missing or modified. Extract a fresh complete compatibility ZIP.")
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    history = ScriptDirectory.from_config(config)
    if history.get_heads() != [TARGET]:
        raise ValueError("The application folder has mixed migration branches. Extract this ZIP into a NEW folder and copy only your .env/runtime data. Do not copy old migration files.")
    return history


def migration_plan(history, current):
    """Return exactly the supported pending revisions, never inferred repairs."""
    if current == TARGET:
        return ()
    if current not in SUPPORTED_PARENTS:
        raise ValueError(f"Unsupported starting revision {current!r}; do not stamp or reset.")
    stop = contracts.REVIEWED_CHAIN.index(TARGET)
    start = contracts.REVIEWED_CHAIN.index(current)
    if start >= stop:
        raise ValueError("The database is ahead of this reviewed source target; no downgrade is permitted.")
    pending = contracts.REVIEWED_CHAIN[start + 1:stop + 1]
    result, parent = [], current
    for expected in pending:
        revision = history.get_revision(expected)
        if revision is None or getattr(revision, "revision", None) != expected or getattr(revision, "down_revision", None) != parent:
            raise ValueError("The authentic reviewed migration path is incomplete or non-linear.")
        result.append(revision)
        parent = expected
    return tuple(result)


def declared_new_tables(history, current):
    """Exact new physical tables, including 0103's reused canonical names."""
    tables = set()
    for revision in migration_plan(history, current):
        if revision.revision == contracts.COMPAT:
            additions = set(revision.module.NEW_TABLES) | set(revision.module.RENAMED_TABLES)
            if additions != set(contracts.COMPAT_TABLES) or revision.module.RENAMED_TABLES != contracts.RENAMES:
                raise ValueError("The authentic 0103 table-retention contract does not match.")
        elif revision.revision in (contracts.FLOW, contracts.RESPONSE, contracts.DELIVERY_LOCATION, contracts.SIERRA_RESTORATION):
            if not isinstance(getattr(revision.module, 'ADDITIONS', None), dict):
                raise ValueError("The reviewed additive-column contract is missing.")
            additions = set()  # These revisions add/revise columns/constraints, not tables.
        elif revision.revision == contracts.TABLE_DESIGNER:
            module = revision.module
            if (module.NEW_TABLES or module.APPROVED_CHANGED_COLUMNS
                    or module.ADDITIONS != {"user_table_layouts": {"formatting": ("JSONB", True, None)},
                                            "user_table_layout_columns": {"formatting": ("JSONB", True, None)}}):
                raise ValueError("The131 reviewed personal-formatting contract does not match.")
            additions = set()
        elif revision.revision == contracts.DISPATCH_BATCHES:
            module = revision.module
            if (module.NEW_TABLES != frozenset({"factory_dispatch_line_batches"}) or module.APPROVED_CHANGED_COLUMNS
                    or module.ADDITIONS != {"shipment_line_batches": {"ready_dispatch_allocation_id": ("BIGINT", True, None)}}):
                raise ValueError("The129 reviewed normalized Batch/Ready relationship contract does not match.")
            additions = set(module.NEW_TABLES)
        elif revision.revision == contracts.WORKSPACES:
            module = revision.module
            if module.NEW_TABLES or module.APPROVED_CHANGED_COLUMNS or module.ADDITIONS != {"users": {"is_factory_account": ("BOOLEAN", False, "false")}}:
                raise ValueError("The128 reviewed Factory Account column-only contract does not match.")
            additions = set()
        elif revision.revision == contracts.READY_ITEMS:
            module = revision.module
            if module.NEW_TABLES or module.APPROVED_CHANGED_COLUMNS or set(module.ADDITIONS) != {"ready_to_ship_lines"} or set(module.ADDITIONS["ready_to_ship_lines"]) != {"ready_date"}:
                raise ValueError("The127 reviewed Ready Date column-only contract does not match.")
            additions = set()
        elif revision.revision == contracts.CELIAC:
            # Hash-verified 0113 creates this connected master and adds nullable
            # relationships to existing business tables; no old columns change.
            additions = set(contracts.CELIAC_NEW_TABLES)
        elif revision.revision == contracts.SMART_IMPORT:
            additions = set(contracts.SMART_IMPORT_NEW_TABLES)
        elif revision.revision == contracts.FACTORY_PROCUREMENT:
            additions = set(revision.module.NEW_TABLES)
            if additions != set(revision.module.NEW_COLUMNS):
                raise ValueError("The119 normalized new-table contract does not match.")
        elif revision.revision in (contracts.FACTORY_REQUESTER, contracts.PERSONAL_TABLES, contracts.READY_TO_SHIP, contracts.DRQ_APPROVAL):
            additions = set(revision.module.NEW_TABLES)
            if additions != set(revision.module.NEW_TABLE_CONTRACT) or revision.module.APPROVED_CHANGED_COLUMNS:
                raise ValueError("The additive normalized-table contract does not match.")
        elif revision.revision in (contracts.INTERCOMPANY, contracts.INTERCOMPANY_PEER, contracts.INTERCOMPANY_QUEUE):
            additions = set(revision.module.NEW_TABLES)
        elif revision.revision == contracts.LINE_CANCELLATION:
            module = revision.module
            additions = set()
            if module.NEW_TABLES or module.APPROVED_CHANGED_COLUMNS or module.ADDITIONS != {"operations_order_lines": {"is_cancelled": ("BOOLEAN", False, "false")}}:
                raise ValueError("0138 additive line eligibility contract does not match.")
        elif revision.revision == contracts.PO_CONTROLS:
            module = revision.module
            additions = set()
            if module.NEW_TABLES or module.APPROVED_CHANGED_COLUMNS or module.ADDITIONS != {'operations_orders': {'is_closed': ('BOOLEAN', False, 'false'), 'closed_version': ('BIGINT', False, '1')}}:
                raise ValueError('0137 additive PO eligibility contract does not match.')
        elif revision.revision == contracts.WORKFLOW:
            module = revision.module
            additions = set(module.NEW_TABLES)
            if additions != {'sales_order_line_changes'} or module.ADDITIONS or module.APPROVED_CHANGED_COLUMNS:
                raise ValueError('0134 additive proposal-table contract does not match.')
        elif revision.revision == contracts.STOCK_PLANNING:
            module=revision.module
            additions=set(module.NEW_TABLES)
            if additions != {'minimum_stock_levels','minimum_stock_imports','minimum_stock_import_rows','purchase_order_updates'} or module.ADDITIONS or module.APPROVED_CHANGED_COLUMNS:
                raise ValueError('0133 additive planning-table contract does not match.')
        elif revision.revision == contracts.FACTORY_INTERNAL:
            additions = set(revision.module.NEW_TABLES)
            if additions != set(revision.module.NEW_TABLE_CONTRACT) or revision.module.PERMISSION_EXTENSION != "factory_confirmed_orders":
                raise ValueError("The121 normalized table/permission contract does not match.")
        elif revision.revision == contracts.TASK_ASSIGNMENTS:
            additions = set(contracts.TASK_ASSIGNMENT_NEW_TABLES)
        else:
            contract = getattr(revision.module, 'NEW_COLUMNS', None)
            if not isinstance(contract, dict) or not contract or any(
                not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9_]*', name)
                or not isinstance(fields, dict) or not fields for name, fields in contract.items()):
                raise ValueError("A pending migration has no valid explicit new-table contract.")
            additions = set(contract)
        if tables.intersection(additions):
            raise ValueError("Pending migrations declare overlapping new tables.")
        tables.update(additions)
    return frozenset(tables)


def declared_renamed_tables(history, current):
    plan = migration_plan(history, current)
    if any(revision.revision == contracts.COMPAT for revision in plan):
        module = history.get_revision(contracts.COMPAT).module
        if module.RENAMED_TABLES != contracts.RENAMES:
            raise ValueError("Unreviewed legacy table renames are not permitted.")
        return dict(contracts.RENAMES)
    return {}


def current_revision(connection):
    from sqlalchemy import text
    values=list(connection.execute(text('SELECT version_num FROM public.alembic_version ORDER BY version_num')).scalars())
    if len(values)!=1:
        raise ValueError('The database must have one authentic Alembic revision; do not stamp.')
    return values[0]


def connect_url():
    from dotenv import load_dotenv
    from sqlalchemy.engine import make_url
    load_dotenv(ROOT / ".env", override=False)
    raw = (os.environ.get("HEALTHCARE_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).strip()
    if not raw:
        raise ValueError("DATABASE_URL is not configured in .env.")
    if raw.startswith("postgres://"):
        raw = "postgresql+psycopg://" + raw[len("postgres://"):]
    elif raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
    url = make_url(raw)
    if url.get_backend_name() != "postgresql" or (url.host or "").lower() not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("This local repair runner supports localhost PostgreSQL only. It will not migrate a cloud database.")
    if url.query.get("host") or url.query.get("hostaddr") or url.query.get("service"):
        raise ValueError("A connection host/service override requires a separate reviewed configuration.")
    return url


def check_database(engine, history):
    from sqlalchemy import inspect, text
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION READ ONLY"))
        connection.execute(text("SET LOCAL statement_timeout='15s'"))
        inspector = inspect(connection)
        tables = set(inspector.get_table_names())
        revisions = list(connection.execute(text("SELECT version_num FROM alembic_version ORDER BY version_num")).scalars()) if "alembic_version" in tables else []
        if len(revisions) != 1 or revisions[0] not in (*SUPPORTED_PARENTS,TARGET):
            raise ValueError(f"Supported starting revisions: {', '.join(SUPPORTED_PARENTS)}; target {TARGET}; found {revisions or 'no version'}. No stamp, downgrade or repair was attempted.")
        # Stage-aware: a 0102 database has not yet acquired 0103/0104 fields.
        migration_plan(history, revisions[0])
        problems = contracts.check_current_schema(connection, history, revisions[0])
        if problems:
            raise ValueError("Schema precheck stopped at " + revisions[0] + ": " + " ".join(problems))
        return ("current" if revisions == [TARGET] else "pending"), int(connection.execute(text("SHOW server_version_num")).scalar_one())


def postgres_tools(server_major):
    candidates = []
    if os.environ.get("PG_BIN"):
        candidates.append(Path(os.environ["PG_BIN"]) / ("pg_dump.exe" if os.name == "nt" else "pg_dump"))
    found = shutil.which("pg_dump")
    if found:
        candidates.append(Path(found))
    if os.name == "nt":
        directory = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "PostgreSQL"
        if directory.is_dir():
            candidates.extend(sorted(directory.glob("*/bin/pg_dump.exe"), reverse=True))
    for dump in candidates:
        restore = dump.with_name("pg_restore.exe" if os.name == "nt" else "pg_restore")
        if not dump.is_file() or not restore.is_file():
            continue
        try:
            version = subprocess.run([str(dump), "--version"], capture_output=True, text=True, timeout=10, check=True)
            match = re.search(r"PostgreSQL\)\s+(\d+)", version.stdout)
            if match and int(match.group(1)) >= server_major:
                return dump, restore
        except (OSError, subprocess.SubprocessError):
            continue
    raise ValueError(f"PostgreSQL {server_major} or newer pg_dump/pg_restore tools were not found. Add the PostgreSQL bin folder to PATH, or set PG_BIN. Database unchanged.")


def backup_database(url, server_major):
    dump, restore = postgres_tools(server_major)
    directory = ROOT.parent / "APEX_DB_BACKUPS"
    directory.mkdir(exist_ok=True)
    # Backups are beside the app and may sit inside a parent Git worktree.
    # A local ignore file protects newly created backup/evidence files there.
    ignore = directory / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n!.gitignore\n", encoding="utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    path = directory / f"APEX_before_0134_stock_planning_{stamp}.dump"
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    environment.update(PGHOST=url.host, PGPORT=str(url.port or 5432), PGDATABASE=url.database or "postgres",
                       PGUSER=url.username or "postgres", PGPASSWORD=url.password or "", PGCONNECT_TIMEOUT="15")
    options = {"sslmode":"PGSSLMODE", "sslrootcert":"PGSSLROOTCERT", "sslcert":"PGSSLCERT", "sslkey":"PGSSLKEY", "connect_timeout":"PGCONNECT_TIMEOUT", "options":"PGOPTIONS"}
    for key, value in url.query.items():
        if key in options:
            environment[options[key]] = str(value)
        elif key not in {"application_name"}:
            raise ValueError(f"Backup connection option {key!r} needs explicit support before migration. Database unchanged.")
    print("Creating full database backup before migration...", flush=True)
    completed = subprocess.run([str(dump), "--format=custom", "--no-password", "--file", str(path)], env=environment, capture_output=True, text=True)
    if completed.returncode or not path.is_file() or path.stat().st_size == 0:
        if path.exists():
            path.rename(path.with_suffix(".failed-backup"))
        raise ValueError("pg_dump failed; the migration was not started. Check the PostgreSQL tools and the existing .env credentials.")
    checked = subprocess.run([str(restore), "--list", str(path)], capture_output=True, text=True)
    if checked.returncode:
        raise ValueError("Backup archive listing failed; the migration was not started. Retain the backup for investigation.")
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    path.with_suffix(".json").write_text(json.dumps({"backup_file":path.name,"bytes":path.stat().st_size,"sha256":digest,"source_revision":"Recorded in the restored-copy rehearsal proof","target_revision":TARGET,"archive_listing_passed":True,"restore_rehearsed":False}, indent=2), encoding="utf-8")
    print("Backup created and archive listing checked:", path, flush=True)
    print("Archive listing is not a full restore rehearsal.", flush=True)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Back up and apply the additive revision after a restored-copy test")
    parser.add_argument("--ack-tested-copy", action="store_true", help="Confirm the migration and workflows have been tested on your restored local copy")
    parser.add_argument("--test-copy", action="store_true", help="Apply only to a restored disposable local database whose name ends in _test")
    args = parser.parse_args()
    engine = None
    if args.apply and not (args.ack_tested_copy or args.test_copy):
        print("[STOP] --apply requires --test-copy for a restored disposable database, or --ack-tested-copy after successful staging acceptance. Default startup does not migrate.")
        return 2
    try:
        from sqlalchemy import create_engine
        print("[SOURCE] " + str(ROOT), flush=True)
        history = source_history()
        url = connect_url()
        print(f"[DATABASE] {url.host}:{url.port or 5432} / {url.database} | source head {TARGET}", flush=True)
        if args.test_copy and not str(url.database or '').lower().endswith('_test'):
            raise ValueError("--test-copy requires a restored disposable local database ending in _test. No migration or backup was started.")
        engine = create_engine(url)
        state, version = check_database(engine, history)
        if state == "current":
            print("Database is already at", TARGET)
            return 0
        if not args.apply:
            with engine.connect() as connection:
                start = current_revision(connection)
            print(f"[PENDING] Read-only precheck passed at {start}; {TARGET} has not been applied.")
            print("Upgrade path: " + " -> ".join([start] + [r.revision for r in migration_plan(history, start)]))
            print("Run SYNC_LOCAL_DATABASE.bat for a backup, actual test restore, and guided local upgrade.")
            return 3
        backup_database(url, version // 10000)
        # Recheck after backup; the migration checks again under table locks.
        state_after_backup, _ = check_database(engine, history)
        if state_after_backup == "current":
            print("Another controlled upgrade has already reached the target; no duplicate migration was run.")
            return 0
        engine.dispose()
        completed = subprocess.run([sys.executable, "-m", "flask", "--app", "run.py", "db", "upgrade", TARGET], cwd=ROOT)
        if completed.returncode:
            raise ValueError("Migration did not complete. Keep the backup and share the migration error; do not stamp or delete migrations.")
        state, _version = check_database(engine, history)
        if state != "current":
            raise ValueError("Post-upgrade verification did not reach the expected head.")
        print("Compatibility upgrade completed:", TARGET)
        return 0
    except ValueError as exc:
        print("[STOP]", str(exc))
        return 2
    except Exception as exc:
        print("[STOP] Check could not complete:", type(exc).__name__)
        print("No automatic stamp/reset/downgrade was attempted. Share this output for review.")
        return 2
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
