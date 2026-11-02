"""Read-only database/lineage gate. Never stamps, resets, or repairs a database.

python -m deploy.predeploy_gate --check-source  # no dependencies/DB connection
python -m deploy.predeploy_gate                 # read-only PostgreSQL check
"""
from __future__ import annotations
import argparse
import os
import sys
from deploy.source_check import check_source, ROOT


def database_engine():
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    from sqlalchemy.pool import NullPool
    raw = os.environ.get("DATABASE_URL", "").strip()
    if not raw or raw.startswith("${"):
        raise RuntimeError("DATABASE_URL is missing/unresolved. Use the actual attached database component binding.")
    try:
        url = make_url(raw)
    except Exception:
        raise RuntimeError("DATABASE_URL is not a valid PostgreSQL URL (value hidden).") from None
    if url.drivername not in {"postgresql", "postgresql+psycopg"}:
        raise RuntimeError("Only the centralized PostgreSQL connection is supported.")
    return create_engine(url.set(drivername="postgresql+psycopg"), poolclass=NullPool, hide_parameters=True,
                         connect_args={"connect_timeout": 15})


def inspect_connection(connection, manifest: dict) -> str:
    """SELECT/catalog inspection only; caller owns the transaction and its mode."""
    from sqlalchemy import inspect, text
    inspector = inspect(connection)
    if connection.execute(text("SELECT current_schema()")).scalar_one() != "public":
        raise RuntimeError("Expected canonical public schema. Do not change the schema/search_path to force an upgrade.")
    tables = set(inspector.get_table_names(schema="public"))
    if "alembic_version" not in tables:
        raise RuntimeError("No alembic_version: this package upgrades the existing cloud DB; it does not reset/initialize it.")
    rows = list(connection.execute(text("SELECT version_num FROM public.alembic_version")).scalars())
    if len(rows) != 1:
        raise RuntimeError("Expected one active Alembic revision, found " + str(len(rows)))
    revision = rows[0]
    chain = manifest["chain"]
    if revision not in chain:
        raise RuntimeError("Database revision " + str(revision) + " belongs to a different history. Stop; do not stamp/reset.")
    position = chain.index(revision)
    if position < chain.index(manifest["confirmed_production_base"]):
        raise RuntimeError("Database predates the confirmed cloud 20261026_0099 baseline; review before upgrading.")
    def since(rev): return position >= chain.index(rev)
    def require_tables(names, label):
        absent = sorted(set(names) - tables)
        if absent:
            raise RuntimeError(label + " fingerprint missing tables: " + ", ".join(absent))
    def require_columns(table, names, label):
        if table not in tables:
            raise RuntimeError(label + " missing table: " + table)
        present = {c["name"] for c in inspector.get_columns(table, schema="public")}
        absent = sorted(set(names) - present)
        if absent:
            raise RuntimeError(label + " missing columns: " + table + "." + ", ".join(absent))
    require_tables(("users", "items", "locations", "warehouses", "purchase_order_ready_events",
        "hospitals", "hospital_item_codes", "warehouse_stock_holdings", "warehouse_stock_holding_lines",
        "warehouse_stock_holding_positions", "warehouse_stock_holding_transfers",
        "warehouse_holding_actions", "warehouse_holding_action_lines", "operations_opening_import_batches",
        "operations_opening_import_rows", "operations_historical_openings", "operations_opening_invoice_matches",
        "operations_opening_corrections", "operations_opening_import_invoice_selections"), "Cloud 0099")
    if tables & {"warehouse_holdings", "warehouse_holding_lines", "warehouse_holding_transfer_lines"}:
        raise RuntimeError("Alternate Warehouse Holdings Variant B detected; do not merge/stamp histories.")
    require_columns("navigation_main_module_overrides", ("sort_order_override",), "Cloud 0089")
    # Distinguish the confirmed cloud 0099 (Historical Openings) from the
    # unrelated local revision that reused the same ID for Durable Import.
    uniques = inspector.get_unique_constraints("inbound_receipt_batches", schema="public")
    if not any(u.get("name") == "uq_inbound_receipt_batches_wr_lot_identity"
               and u.get("column_names") == ["warehouse_receipt_id", "batch", "mfg_date", "exp_date"]
               for u in uniques):
        raise RuntimeError("Cloud multi-batch recovery constraint fingerprint missing; this may be the alternate local lineage.")
    if since("20261029_0100_import"):
        require_tables(("operations_import_file_chunks", "operations_import_workers"), "Durable Import")
    elif tables & {"operations_import_file_chunks", "operations_import_workers"}:
        raise RuntimeError("Revision 0099 has Durable Import tables: alternate or mixed history, not the confirmed production 0099 baseline.")
    if since("20261029_0104_compat"):
        require_tables(("sales_order_approvals", "sales_order_approval_lines", "delivery_offer_revisions",
            "delivery_replacement_groups", "delivery_replacement_mappings"), "Controlled delivery")
    if since("20261029_0108_response"):
        require_columns("supplier_response_lines", ("response_recorded",), "Supplier response")
        require_columns("supplier_confirmation_events", ("response_mode",), "Supplier confirmation")
        require_columns("supplier_confirmation_event_lines", ("shortfall_qty",), "Supplier confirmation")
    if since("20261030_0113_celiac"):
        require_tables(("sales_areas",), "Celiac")
        require_columns("operations_order_lines", ("area_id",), "Celiac")
        require_columns("delivery_requests", ("celiac_area_id", "hospital_name", "number_of_meals",
            "replacement_allowed", "celiac_submission_key"), "Celiac")
    else:
        if "sales_areas" in tables:
            raise RuntimeError("Future Celiac tables already exist below their recorded revision; inspect partial/mixed history.")
        count = connection.execute(text("SELECT count(*) FROM public.delivery_requests WHERE request_type='CELIAC'")).scalar_one()
        if count:
            raise RuntimeError(f"{count} pre-existing Celiac requests need reviewed area/hospital/meal mapping before the new constraint. No placeholder data will be invented.")
    if since("20261030_0114_smart_import"):
        require_tables(("operations_po_import_changes",), "Smart Sales PO import")
        require_columns("operations_opening_import_batches", ("comparison_version", "compared_at"), "Smart import")
        require_columns("operations_opening_import_rows", ("operations_order_id", "expected_record_hash", "proposal_hash"), "Smart import")
    elif "operations_po_import_changes" in tables:
        raise RuntimeError("Future smart-import schema exists below its recorded revision.")
    if since("20261101_0117_task_assignees"):
        require_tables(("task_assignments",), "Shared Tasks")
        require_columns("tasks", ("assignment_version",), "Shared Tasks")
        functions = set(connection.execute(text("SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'")).scalars())
        needed = {"apex_task_seed_assignment", "apex_task_project_assignee", "apex_task_guard_projection", "apex_task_require_assignment"}
        if not needed <= functions:
            raise RuntimeError("Shared Task relationship functions are incomplete.")
    else:
        if "task_assignments" in tables:
            raise RuntimeError("Future task_assignments exists below its recorded revision.")
        invalid = connection.execute(text("SELECT count(*) FROM public.tasks WHERE assigned_to_user_id IS NULL OR created_by_user_id IS NULL")).scalar_one()
        if invalid:
            raise RuntimeError("Legacy Tasks have missing assignee/creator identities; review before migration.")
    if since("20261101_0118_delivery_location"):
        # Reuse the supplied revision's explicit type/nullability/index contract.
        import importlib.util
        path = ROOT / "migrations/versions/20261101_0118_delivery_location.py"
        spec = importlib.util.spec_from_file_location("apex_delivery_location_contract", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        problems = module.precheck(connection, applied=True)
        if problems:
            raise RuntimeError("Delivery Location contract: " + "; ".join(problems))
    else:
        for table in ("operations_order_lines", "sales_order_approvals"):
            if table in tables and "delivery_location" in {c["name"] for c in inspector.get_columns(table, schema="public")}:
                raise RuntimeError("Future delivery_location column already exists below its revision: " + table)
    from deploy.factory_contracts import inspect_factory_schema
    inspect_factory_schema(connection, manifest, revision)
    return revision


def check_database(manifest: dict) -> str:
    from sqlalchemy import text
    engine = database_engine()
    try:
        with engine.connect() as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                connection.execute(text("SET LOCAL lock_timeout = '5s'"))
                connection.execute(text("SET LOCAL statement_timeout = '30s'"))
                revision = inspect_connection(connection, manifest)
        print("READ-ONLY DATABASE CHECK PASSED: " + revision + " -> " + manifest["head"], flush=True)
        return revision
    finally:
        engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-source", action="store_true")
    args = parser.parse_args(argv)
    try:
        manifest = check_source()
        print(f"SOURCE CHECK PASSED: {len(manifest['chain'])} migrations; head={manifest['head']}", flush=True)
        if not args.check_source:
            check_database(manifest)
        return 0
    except Exception as exc:
        # SQLAlchemy normally masks passwords; nevertheless keep connection URLs out of error output.
        message = str(exc)
        raw = os.environ.get("DATABASE_URL", "")
        if raw: message = message.replace(raw, "[DATABASE_URL hidden]")
        print("APEX PREDEPLOY BLOCKED: " + message, file=sys.stderr, flush=True)
        print("Preflight made no database changes. Do not stamp/reset/bypass checks.", file=sys.stderr, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
