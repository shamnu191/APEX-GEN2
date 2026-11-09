#!/usr/bin/env python3
"""Guided local catch-up from reviewed 0102 through 0126 to 0127.

Legacy filename retained. Requires a real restore rehearsal.

Does not claim ERP/business acceptance. Keeps the backup and the uniquely named
rehearsal database. Does not edit .env, stamp, downgrade, reset, or drop databases.
The private transaction mode is invoked only after this runner has made a proof.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

import upgrade_local_with_backup as guard

ROOT = guard.ROOT
PARENT = guard.PARENT
TARGET = guard.TARGET
LOCK_KEY = (7041027, 10499)
APP_NAME = "APEX_0104_GUIDED_UPGRADE"
PROOF_FORMAT = 3


def write_json(path, value):
    """Atomic, UTF-8 sidecar. Contains hashes/metadata, never table rows or secrets."""
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def source_digest():
    files = [ROOT / "migrations/env.py", ROOT / "migrations/schema/integration_0147.sql", ROOT / "tools/independent_schema_contract.py", *sorted((ROOT / "migrations/versions").glob("*.py")),
             ROOT / "tools/upgrade_local_with_backup.py", ROOT / "tools/fix_local_0104_startup.py",
             ROOT / "tools/local_upgrade_contracts.py", ROOT / "tools/compat_0102_task_history.py"]
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
        digest.update(b"\0")
    return digest.hexdigest()


def validate_url(url):
    """Do not allow libpq query arguments to silently change the checked target."""
    allowed = {"sslmode", "sslrootcert", "sslcert", "sslkey", "application_name"}
    if url.get_backend_name() != "postgresql" or (url.host or "").lower() not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Only a local loopback PostgreSQL database is supported. Cloud targets are refused.")
    if not url.database or url.database.lower() in {"postgres", "template0", "template1"}:
        raise ValueError("DATABASE_URL must identify your local ERP database, not a PostgreSQL system database.")
    if set(url.query) - allowed or any(not isinstance(v, str) for v in url.query.values()):
        raise ValueError("Unsupported/ambiguous DATABASE_URL query options. No migration was attempted.")
    if url.drivername not in {"postgresql+psycopg", "postgresql"}:
        raise ValueError("Use the existing psycopg PostgreSQL driver for this local upgrade.")


def connection_environment(url):
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env.update(PGHOST=url.host, PGPORT=str(url.port or 5432), PGDATABASE=url.database,
               PGUSER=url.username or "postgres", PGPASSWORD=url.password or "", PGCONNECT_TIMEOUT="15")
    for name, variable in {"sslmode":"PGSSLMODE", "sslrootcert":"PGSSLROOTCERT", "sslcert":"PGSSLCERT", "sslkey":"PGSSLKEY"}.items():
        if name in url.query:
            env[variable] = url.query[name]
    return env


def child_environment(url):
    env = connection_environment(url)
    # Explicit normalized values take precedence over .env inside the child.
    # Never place DATABASE_URL or credentials in command arguments.
    raw = url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    env.update(DATABASE_URL=raw, HEALTHCARE_DATABASE_URL=raw, TEST_DATABASE_URL=raw, FLASK_SKIP_DOTENV="1",
               PYTHONUNBUFFERED="1", PYTHONUTF8="1")
    return env


def redact(text, url):
    text = str(text or "")
    # Mask URLs first, then standalone password values reported by a driver.
    text = re.sub(r"(postgres(?:ql)?(?:\+\w+)?://)[^\s'\"<>]+", r"\1[REDACTED]", text, flags=re.I)
    if url.password:
        text = text.replace(url.password, "[REDACTED]")
    return text


def run_command(args, *, env, log, url, label):
    try:
        result = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ValueError(f"{label} could not start ({type(exc).__name__}).") from exc
    output = redact((result.stdout or "") + (result.stderr or ""), url)
    with Path(log).open("a", encoding="utf-8") as stream:
        stream.write(f"\n--- {label} ---\n{output}\nexit={result.returncode}\n")
    if result.returncode:
        # Show a useful diagnostic, not just a generic connection error.
        print(output[-6000:], flush=True)
        raise ValueError(f"{label} failed. The next step was not started. Diagnostic log: {log}")
    if output.strip():
        print(output[-2500:].strip(), flush=True)


def new_engine(url):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool
    return create_engine(url.set(drivername="postgresql+psycopg"), poolclass=NullPool,
                         connect_args={"connect_timeout":15, "application_name":APP_NAME})


def check_local_connection(connection, expected_database):
    from sqlalchemy import text
    row = connection.execute(text("SELECT current_database(), host(inet_server_addr()), current_schema()" )).one()
    if row[0] != expected_database or not row[1] or not ipaddress.ip_interface(row[1]).ip.is_loopback:
        raise ValueError("The actual PostgreSQL connection is not the expected loopback database. Refusing migration.")
    if row[2] != "public":
        raise ValueError("The active database schema is not public. This configuration needs separate review.")


def assert_quiet(connection, allowed_pids=()):
    from sqlalchemy import text
    # Never terminate another user's connection. Idle application connections
    # also block this maintenance workflow because they can resume writing.
    rows = connection.execute(text("SELECT pid FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND backend_type='client backend'" )).scalars()
    if any(int(pid) not in set(allowed_pids) for pid in rows):
        raise ValueError("Other connections are using this database. Close APEX on all computers and close pgAdmin/query tabs, then retry. No sessions were terminated.")


@contextmanager
def maintenance_guard(url):
    from sqlalchemy import text
    engine = new_engine(url)
    connection = None
    try:
        connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        check_local_connection(connection, url.database)
        acquired = connection.execute(text("SELECT pg_try_advisory_lock(:a,:b)"), {"a":LOCK_KEY[0],"b":LOCK_KEY[1]}).scalar_one()
        if not acquired:
            raise ValueError("Another guided upgrade is already running for this database.")
        assert_quiet(connection)
        yield connection, int(connection.execute(text("SELECT pg_backend_pid()" )).scalar_one())
    finally:
        # Session advisory locks are released when this NullPool connection closes.
        if connection is not None:
            connection.close()
        engine.dispose()


def database_settings(connection):
    from sqlalchemy import text
    if not connection.execute(text("SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname=current_user" )).scalar_one():
        raise ValueError("The configured PostgreSQL role needs CREATEDB permission to rehearse this upgrade. No existing database was changed. Do not bypass the restore rehearsal.")
    row = connection.execute(text("SELECT to_jsonb(d), pg_encoding_to_char(d.encoding) FROM pg_database d WHERE d.datname=current_database()" )).one()
    data = dict(row[0])
    data["encoding_name"] = row[1]
    return data


def create_database_sql(connection, name, settings):
    from sqlalchemy import String, literal
    if not re.fullmatch(r"apex_0131_rehearsal_[a-z0-9_]+_test", name) or len(name) > 63:
        raise ValueError("Unsafe rehearsal database name; creation refused.")
    quote = connection.dialect.identifier_preparer.quote
    def value(v):
        return str(literal(str(v), type_=String()).compile(dialect=connection.dialect, compile_kwargs={"literal_binds":True}))
    sql = f"CREATE DATABASE {quote(name)} WITH TEMPLATE template0 ENCODING {value(settings['encoding_name'])}"
    provider = settings.get("datlocprovider", "c")
    if provider == "c":
        sql += f" LC_COLLATE {value(settings['datcollate'])} LC_CTYPE {value(settings['datctype'])}"
        if "datlocprovider" in settings:
            sql += " LOCALE_PROVIDER libc"
    elif provider == "i":
        locale = settings.get("datlocale") or settings.get("daticulocale")
        if not locale:
            raise ValueError("ICU database locale could not be determined.")
        sql += f" LOCALE_PROVIDER icu ICU_LOCALE {value(locale)}"
        if settings.get("daticurules"):
            sql += f" ICU_RULES {value(settings['daticurules'])}"
    elif provider == "b" and settings.get("datlocale"):
        sql += f" LOCALE_PROVIDER builtin BUILTIN_LOCALE {value(settings['datlocale'])}"
    else:
        raise ValueError("The source database locale provider is not supported by this rehearsal tool.")
    return sql


def create_rehearsal(url, settings):
    name = "apex_0131_rehearsal_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8] + "_test"
    admin = new_engine(url.set(database="postgres"))
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            check_local_connection(connection, "postgres")
            connection.exec_driver_sql(create_database_sql(connection, name, settings))
    finally:
        admin.dispose()
    # No DROP DATABASE is used, even on failure. Retain the copy for inspection.
    return url.set(database=name)


def fingerprint(connection, columns=None, *, expected_new_tables=(), table_renames=None, expected_revision=None,
                expected_factory_permission=False, expected_ready_permissions=False, expected_designer_preferences=False):
    """Order-independent row count + two MD5-half sums for existing columns.

    Bounded server-side aggregation; no business rows are exported into logs.
    This detects migration data drift, not business-workflow correctness.

    The default is strict: no tables may appear or disappear. Only the
    post-migration call supplies the exact new-table manifest from the target
    revision. Those new tables must all exist, and no others may be added.
    Hashes still cover every pre-existing table and its original columns.
    Before0120, its optional expected projection substitutes only the exact
    authorized route/issued/status results; no original column is omitted.
    """
    from sqlalchemy import inspect, text, bindparam
    inspector = inspect(connection)
    actual_tables = sorted(t for t in inspector.get_table_names(schema="public") if t != "alembic_version")
    if isinstance(expected_new_tables, (str, bytes)):
        raise ValueError("Expected new tables must be an explicit table-name collection.")
    expected_new_tables = frozenset(expected_new_tables)
    table_renames = dict(table_renames or {})
    if expected_revision not in (None, guard.contracts.SIERRA_RESTORATION):
        raise ValueError("No historical transformation was reviewed for that revision.")
    if expected_revision is not None and columns is None:
        raise ValueError("Expected historical values require the original column snapshot.")
    transformations = (guard.contracts.sierra_preservation_expressions(guard.source_history())
                       if expected_revision is not None else {})
    if expected_designer_preferences:
        if columns is None or guard.TARGET not in (guard.contracts.TABLE_DESIGNER, guard.contracts.DRQ_APPROVAL, guard.contracts.STOCK_PLANNING, guard.contracts.WORKFLOW, guard.contracts.PO_CONTROLS, guard.contracts.LINE_CANCELLATION, guard.contracts.INTERCOMPANY, guard.contracts.INTERCOMPANY_PEER, guard.contracts.INTERCOMPANY_QUEUE):
            raise ValueError('131 preference copy verification requires the original snapshot and reviewed target.')
        designer = guard.source_history().get_revision(guard.contracts.TABLE_DESIGNER).module
        problems = designer.shared_copy_problems(connection)
        if problems:
            raise ValueError(' '.join(problems))
        designer_keys = tuple(designer.LIFE_PREFIX + key for key in designer.SHARED_KEYS)
    if expected_factory_permission:
        if columns is None:
            raise ValueError("121 permission verification requires the original table snapshot.")
        # Catch-up through 0126 also runs 0121's permission backfill. Keep this
        # restricted to reviewed targets; the original snapshot, declared
        # tables and permission validation are still required below.
        if guard.TARGET not in (guard.contracts.FACTORY_INTERNAL, guard.contracts.FACTORY_REQUESTER, guard.contracts.PERSONAL_TABLES, guard.contracts.READY_TO_SHIP, guard.contracts.READY_ITEMS, guard.contracts.WORKSPACES, guard.contracts.DISPATCH_BATCHES, guard.contracts.TABLE_DESIGNER, guard.contracts.DRQ_APPROVAL, guard.contracts.STOCK_PLANNING, guard.contracts.WORKFLOW, guard.contracts.PO_CONTROLS, guard.contracts.LINE_CANCELLATION, guard.contracts.INTERCOMPANY, guard.contracts.INTERCOMPANY_PEER, guard.contracts.INTERCOMPANY_QUEUE):
            raise ValueError("121 permission verification requires a reviewed 0121, 0122, 0125, 0126, 0127, 0128, 0129, 0131 or 0132 target.")
        internal = guard.source_history().get_revision(guard.contracts.FACTORY_INTERNAL).module
        if expected_new_tables != internal.NEW_TABLES and not internal.NEW_TABLES.issubset(expected_new_tables):
            raise ValueError("121 permission verification requires its exact declared normalized tables.")
        problems = internal.permission_backfill_problems(connection)
        if problems:
            raise ValueError(" ".join(problems))
    if expected_ready_permissions:
        if columns is None:
            raise ValueError("126 permission verification requires the original table snapshot.")
        if guard.TARGET not in (guard.contracts.READY_TO_SHIP, guard.contracts.READY_ITEMS, guard.contracts.WORKSPACES, guard.contracts.DISPATCH_BATCHES, guard.contracts.TABLE_DESIGNER, guard.contracts.DRQ_APPROVAL, guard.contracts.STOCK_PLANNING, guard.contracts.WORKFLOW, guard.contracts.PO_CONTROLS, guard.contracts.LINE_CANCELLATION, guard.contracts.INTERCOMPANY, guard.contracts.INTERCOMPANY_PEER, guard.contracts.INTERCOMPANY_QUEUE):
            raise ValueError("126 permission verification requires a reviewed 0126, 0127, 0128, 0129, 0131 or 0132 target.")
        ready = guard.source_history().get_revision(guard.contracts.READY_TO_SHIP).module
        approved_keys = frozenset(("procurement_ready_to_ship", "procurement_ready_stage",
            "procurement_ready_release", "procurement_ready_dispatch",
            "procurement_ready_multi_dispatch", "procurement_ready_history"))
        if frozenset(ready.PERMISSION_KEYS) != approved_keys or not ready.NEW_TABLES.issubset(expected_new_tables):
            raise ValueError("126 permission verification requires its exact table and permission contracts.")
        problems = ready.permission_backfill_problems(connection)
        if problems:
            raise ValueError(" ".join(problems))
    if table_renames and table_renames != guard.contracts.RENAMES:
        raise ValueError("Only the exact reviewed 0103 legacy table retention is permitted.")
    if columns is None:
        if expected_new_tables or table_renames:
            raise ValueError("New tables/renames may only be verified against a pre-migration snapshot.")
        columns = {t:[c["name"] for c in inspector.get_columns(t, schema="public")] for t in actual_tables}
    if set(table_renames) - set(columns) or set(table_renames.values()) & set(columns):
        raise ValueError("Declared retained table identities do not match the original snapshot.")
    physical_tables = {table_renames.get(table, table) for table in columns}
    if expected_new_tables & physical_tables:
        raise ValueError("Declared new tables overlap existing business tables. Migration verification failed.")
    expected_tables = physical_tables | expected_new_tables
    missing = sorted(expected_tables - set(actual_tables))
    unexpected = sorted(set(actual_tables) - expected_tables)
    if missing or unexpected:
        detail = []
        if missing:
            detail.append("Missing tables: " + ", ".join(missing))
        if unexpected:
            detail.append("Unexpected tables: " + ", ".join(unexpected))
        raise ValueError("The public business table set changed unexpectedly. "
                         "Migration verification failed. " + "; ".join(detail))
    connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
    connection.execute(text("SET LOCAL row_security = off"))
    quote = connection.dialect.identifier_preparer.quote
    signatures = {}
    for table in sorted(columns):
        approved = transformations.get(table, {})
        projection = ", ".join((approved[c] + " AS " + quote(c)) if c in approved
                               else "original." + quote(c) for c in columns[table])
        physical_table = table_renames.get(table, table)
        #Only121's separately verified new permission rows are additions. Every
        #original permission row and original field remains in the fingerprint.
        condition = (" WHERE original.permission_key <> 'factory_confirmed_orders'"
                     if expected_factory_permission and table == "user_module_permissions" else "")
        if expected_ready_permissions and table == "user_module_permissions":
            # Only the six frozen, separately verified newly introduced keys
            # are excluded. Every original permission row remains hashed.
            excluded = set(approved_keys)
            if expected_factory_permission:
                excluded.add("factory_confirmed_orders")
            condition = " WHERE original.permission_key NOT IN (" + ",".join("'" + key + "'" for key in sorted(excluded)) + ")"
        if expected_designer_preferences and table == 'user_table_layouts':
            # Only the separately proven exact Life copies are new. Original
            # preference identities, values and every business row stay hashed.
            condition = ' WHERE original.table_key NOT IN :designer_keys'
        elif expected_designer_preferences and table == 'user_table_layout_columns':
            condition = (' WHERE original.user_table_layout_id NOT IN '
                         '(SELECT id FROM public.user_table_layouts WHERE table_key IN :designer_keys)')
        sql = f"""SELECT count(*)::text,
          COALESCE(sum(('x'||substr(h,1,16))::bit(64)::bigint::numeric),0)::text,
          COALESCE(sum(('x'||substr(h,17,16))::bit(64)::bigint::numeric),0)::text
          FROM (SELECT md5(row_to_json(r)::text) AS h FROM
          (SELECT {projection} FROM public.{quote(physical_table)} AS original{condition}) AS r) AS hashes"""
        #Compile literal percent signs in the reviewed ILIKE projection for
        #psycopg's parameter style; no dynamic values enter this statement.
        statement = text(sql)
        parameters = {}
        if expected_designer_preferences and table in ('user_table_layouts', 'user_table_layout_columns'):
            statement = statement.bindparams(bindparam('designer_keys', expanding=True))
            parameters['designer_keys'] = designer_keys
        signatures[table] = list(connection.execute(statement, parameters).one())
    return {"columns":columns, "rows":signatures}


def assert_same(before, after, message):
    if before != after:
        different = sorted(t for t in set(before.get("rows",{})) | set(after.get("rows",{}))
                           if before.get("rows",{}).get(t) != after.get("rows",{}).get(t))
        raise ValueError(message + (" Tables: " + ", ".join(different[:12]) if different else ""))


def read_proof(path):
    proof = json.loads(Path(path).read_text(encoding="utf-8"))
    if proof.get("format") != PROOF_FORMAT or proof.get("parent") not in guard.SUPPORTED_PARENTS or proof.get("target") != TARGET:
        raise ValueError("The rehearsal proof does not match this exact migration path.")
    if proof.get("source_digest") != source_digest():
        raise ValueError("Migration files or verification tools changed after the rehearsal was prepared. Restart the guided process.")
    return proof


def apply_transaction(proof_path, kind, guard_pid=None):
    """Child process: locks, exact source state, Alembic and checks in ONE transaction."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect, text
    proof = read_proof(proof_path)
    url = guard.connect_url()
    validate_url(url)
    expected = proof["rehearsal_database"] if kind == "rehearsal" else proof["source_database"]
    if url.database != expected:
        raise ValueError("The child migration database is not the expected target.")
    if kind == "working" and not proof.get("migration_rehearsal_passed"):
        raise ValueError("A passed restore-and-migration rehearsal is required before the working local database.")
    sys.path.insert(0, str(ROOT))
    # Import the real application; do not manufacture a second runtime engine.
    from SIERRA_HEALTHCARE.app import create_app
    from SIERRA_HEALTHCARE.app.extensions import db
    app = create_app()
    with app.app_context():
        with db.engine.begin() as connection:
            check_local_connection(connection, expected)
            assert_quiet(connection, [guard_pid] if guard_pid else [])
            connection.execute(text("SET LOCAL lock_timeout='15s'"))
            connection.execute(text("SET LOCAL statement_timeout='300s'"))
            tables = sorted(inspect(connection).get_table_names(schema="public"))
            quote = connection.dialect.identifier_preparer.quote
            if tables:
                connection.exec_driver_sql("LOCK TABLE " + ",".join("public."+quote(t) for t in tables) + " IN ACCESS EXCLUSIVE MODE")
            revisions = list(connection.execute(text("SELECT version_num FROM public.alembic_version ORDER BY version_num")).scalars())
            if revisions != [proof["parent"]]:
                raise ValueError(f"Expected the parent revision under the migration lock; found {revisions}.")
            before = fingerprint(connection, proof["fingerprint"]["columns"])
            assert_same(proof["fingerprint"], before, "Source data differs from the backup rehearsal. Stop writers and retry with a fresh backup.")
            history = guard.source_history()
            plan = guard.migration_plan(history,proof["parent"])
            added_tables = guard.declared_new_tables(history,proof["parent"])
            renames = guard.declared_renamed_tables(history, proof["parent"])
            expected_after = before
            if any(revision.revision == guard.contracts.SIERRA_RESTORATION for revision in plan):
                expected_after = fingerprint(connection, before["columns"],
                                             expected_revision=guard.contracts.SIERRA_RESTORATION)
            original_oids = guard.contracts.capture_retained_oids(connection, renames)
            retained_names = {renames.get(table, table) for table in before["columns"]}
            if added_tables & retained_names:
                raise ValueError("Target new tables already exist before migration. No DDL was run.")
            config = Config(str(ROOT / "migrations/alembic.ini"))
            config.set_main_option("script_location", str(ROOT / "migrations"))
            config.attributes["connection"] = connection
            # Only this backup/rehearsal-protected transaction enables the
            # reviewed valid-task-link case. The immutable DDL runs normally.
            config.attributes[guard.contracts.retained_history.CONFIG_FLAG] = True
            command.upgrade(config, TARGET)
            guard.contracts.verify_retained_oids(connection, renames, original_oids)
            options = {"expected_new_tables": added_tables}
            if any(revision.revision == guard.contracts.FACTORY_INTERNAL for revision in plan):
                options["expected_factory_permission"] = True
            if any(revision.revision == guard.contracts.READY_TO_SHIP for revision in plan):
                options["expected_ready_permissions"] = True
            if any(revision.revision == guard.contracts.TABLE_DESIGNER for revision in plan):
                options['expected_designer_preferences'] = True
            if renames:
                options["table_renames"] = renames
            after = fingerprint(connection, proof["fingerprint"]["columns"], **options)
            assert_same(expected_after, after, "Existing business values differ from the exact reviewed migration result. Transaction rolled back.")
            revisions = list(connection.execute(text("SELECT version_num FROM public.alembic_version ORDER BY version_num")).scalars())
            if revisions != [TARGET]:
                raise ValueError("The migration did not reach the expected target inside the transaction.")
            for revision in plan:
                problems = guard.contracts.revision_postcheck(connection, history, revision)
                if problems:
                    raise ValueError("Post-migration schema checks failed at "+revision.revision+": " + " ".join(problems))
        db.engine.dispose()
    print(f"[PASS] {kind}: {TARGET}; checked existing values in {len(before['rows'])} business tables "
          f"and validated {len(added_tables)} declared new tables before commit.")
    return 0


def child_migrate(url, proof_path, kind, log, guard_pid=None):
    args = [sys.executable, str(Path(__file__).resolve()), "--transaction-child", kind, "--proof", str(proof_path)]
    if guard_pid is not None:
        args += ["--guard-pid", str(guard_pid)]
    run_command(args, env=child_environment(url), log=log, url=url, label=kind + " migration")


def confirm_working(database, input_fn=input):
    phrase = "UPGRADE " + database
    print("\nThe restored-copy migration and structural/data checks passed.")
    print("This is NOT full ERP functional testing. The application remains a local candidate.")
    print("The next step changes ONLY the local database shown below; your backup is retained.")
    print("Keep APEX and other database tools closed. Press Enter to leave it unchanged.")
    return input_fn("Type " + phrase + " to apply: ").strip() == phrase


def guided():
    history = guard.source_history()
    url = guard.connect_url()
    validate_url(url)
    print(f"Local target: {url.host}:{url.port or 5432} / {url.database}", flush=True)
    print("No stamp, reset, downgrade, deleted business data, or cloud migration is performed.")
    with maintenance_guard(url) as (control, pid):
        engine = new_engine(url)
        try:
            state, version = guard.check_database(engine, history)
            if state == "current":
                print("[READY] Database is already at " + TARGET + ". Run RUN_ERP.bat.")
                return 0
            settings = database_settings(control)
            _dump, restore = guard.postgres_tools(version // 10000)
            print("[1/5] Creating and checking a full PostgreSQL backup...", flush=True)
            backup = guard.backup_database(url, version // 10000)
            log = backup.with_suffix(".upgrade.log")
            proof_path = backup.with_suffix(".rehearsal.json")
            print("[2/5] Restoring the backup into a new isolated local test database...", flush=True)
            clone = create_rehearsal(url, settings)
            print("Retained rehearsal database: " + clone.database, flush=True)
            run_command([str(restore), "--no-password", "--exit-on-error", "--single-transaction",
                         "--no-owner", "--no-privileges", "--dbname", clone.database, str(backup)],
                        env=connection_environment(clone), log=log, url=clone, label="backup restore")
            clone_engine = new_engine(clone)
            try:
                clone_state, _ = guard.check_database(clone_engine, history)
                if clone_state != "pending":
                    raise ValueError("The restored backup does not have the expected parent schema.")
                with clone_engine.begin() as connection:
                    connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                    before = fingerprint(connection)
                    actual_parent = guard.current_revision(connection)
                guard.migration_plan(history,actual_parent)
                proof = {"format":PROOF_FORMAT, "parent":actual_parent, "target":TARGET,
                         "source_digest":source_digest(), "source_database":url.database,
                         "rehearsal_database":clone.database, "backup_file":backup.name,
                         "fingerprint":before, "restore_rehearsed":True, "migration_rehearsal_passed":False}
                write_json(proof_path, proof)
                print("[3/5] Testing the exact migration on the restored database...", flush=True)
                child_migrate(clone, proof_path, "rehearsal", log)
                verified, _ = guard.check_database(clone_engine, history)
                if verified != "current":
                    raise ValueError("Restored-copy post-migration verification failed.")
                proof["migration_rehearsal_passed"] = True
                write_json(proof_path, proof)
            finally:
                clone_engine.dispose()
            print("[4/5] Rechecking the unchanged working local database...", flush=True)
            assert_quiet(control)
            state, _ = guard.check_database(engine, history)
            if state != "pending":
                raise ValueError("Working database revision changed while rehearsing. No working upgrade was started.")
            with engine.begin() as connection:
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                assert_same(before, fingerprint(connection, before["columns"]), "Working data changed during rehearsal; create a fresh backup and retry.")
            print("Backup retained at: " + str(backup), flush=True)
            if not confirm_working(url.database):
                print("[CANCELLED] Working database was not migrated. Backup and rehearsal database retained.")
                return 3
            print("[5/5] Applying the rehearsed migration to the local database...", flush=True)
            child_migrate(url, proof_path, "working", log, pid)
            state, _ = guard.check_database(engine, history)
            if state != "current":
                raise ValueError("Final database check did not reach the expected head.")
            proof["working_upgrade_verified"] = True
            write_json(proof_path, proof)
            print("[READY] " + TARGET + " applied and verified. Start APEX with RUN_ERP.bat.")
            print("Backup and test database retained. No .env changes were made.")
            return 0
        finally:
            engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transaction-child", choices=["rehearsal", "working"], help=argparse.SUPPRESS)
    parser.add_argument("--proof", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--guard-pid", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.transaction_child:
            if args.proof is None:
                raise ValueError("No rehearsal proof was supplied.")
            return apply_transaction(args.proof, args.transaction_child, args.guard_pid)
        return guided()
    except (KeyboardInterrupt, EOFError):
        print("\n[STOP] Cancelled. Keep the backup and rehearsal database. No stamp/reset was attempted.")
        return 2
    except Exception as exc:
        try:
            url = guard.connect_url()
            message = redact(str(exc), url)
        except Exception:
            message = type(exc).__name__ + ": check .env and the error above."
        print("[STOP] " + message)
        print("Do not stamp, delete migration files, or reset tables. Keep any backup/log printed above.")
        return 2


if __name__ == "__main__":
    sys.exit(main())
