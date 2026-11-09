#!/usr/bin/env python3
"""APEX GEN2 — PostgreSQL/Alembic 0090 provenance audit (READ-ONLY).

Does not import the ERP application, start Flask, run Alembic, change schema,
run DML, or print secrets. It inspects only the configured PostgreSQL target.
Run inside the application's virtual environment from its project directory.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

REVISION_0090 = "20261022_0090"

SCHEMA_A = {
    "warehouse_stock_holdings": {"id", "holding_ref", "warehouse_id", "hospital_id", "held_for", "remarks", "created_by", "cancelled_by", "status"},
    "warehouse_stock_holding_lines": {"id", "holding_id", "inventory_receipt_id", "original_allocation_id", "held_qty", "transferred_qty"},
    "warehouse_stock_holding_positions": {"id", "holding_line_id", "inventory_allocation_id", "allocated_qty"},
    "warehouse_stock_holding_transfers": {"id", "holding_line_id", "transfer_out_id", "transfer_out_line_id", "quantity"},
}
SCHEMA_B = {
    "warehouse_holdings": {"id", "holding_ref", "warehouse_id", "held_for", "remarks", "created_by_user_id", "cancellation_remarks", "updated_at"},
    "warehouse_holding_lines": {"id", "holding_id", "inventory_allocation_id", "original_qty", "remaining_qty", "transferred_qty", "released_qty"},
    "warehouse_holding_transfer_lines": {"id", "holding_line_id", "transfer_out_line_id", "quantity"},
}
TABLES = sorted(set(SCHEMA_A) | set(SCHEMA_B))
CONSTRAINTS_A = {
    "warehouse_stock_holdings": {"ck_whh_required_text", "ck_whh_status", "ck_whh_cancel_reason"},
    "warehouse_stock_holding_lines": {"ck_whhl_quantities", "uq_whhl_original_position"},
    "warehouse_stock_holding_positions": {"ck_whhp_qty", "uq_whhp_line_position"},
    "warehouse_stock_holding_transfers": {"ck_whht_qty", "uq_whht_line_transfer"},
}
CONSTRAINTS_B = {
    "warehouse_holdings": {"uq_warehouse_holdings_ref", "ck_whh_held_for", "ck_whh_remarks"},
    "warehouse_holding_lines": {"uq_whhl_holding_source", "ck_whhl_original_positive", "ck_whhl_balances_nonnegative", "ck_whhl_conservation"},
    "warehouse_holding_transfer_lines": {"uq_whht_transfer_line", "ck_whht_qty_positive"},
}
INDEXES_A = {
    "warehouse_stock_holdings": {"ix_whh_created", "ix_whh_warehouse_status_date"},
    "warehouse_stock_holding_lines": {"ix_whhl_holding"},
    "warehouse_stock_holding_positions": {"ix_whhp_allocation"},
    "warehouse_stock_holding_transfers": {"ix_whht_transfer"},
}
INDEXES_B = {
    "warehouse_holdings": {"ix_whh_warehouse_status", "ix_whh_created"},
    "warehouse_holding_lines": {"ix_whhl_allocation_active", "ix_whhl_holding"},
    "warehouse_holding_transfer_lines": {"ix_whht_holding_line"},
}


def expected_objects_present(actual: dict[str, set[str]], expected: dict[str, set[str]]) -> bool:
    return all(object_names <= actual.get(table, set()) for table, object_names in expected.items())


def identify_variant(columns: dict[str, set[str]], transfer_check: str | None) -> str:
    """Classify only with complete unambiguous schema evidence; never guess."""
    found_a = any(table in columns for table in SCHEMA_A)
    found_b = any(table in columns for table in SCHEMA_B)
    if found_a and found_b:
        return "AMBIGUOUS_MIXED"
    if not found_a and not found_b:
        return "NO_0090_HOLDING_TABLES"
    if found_a:
        return "A" if all(required <= columns.get(table, set()) for table, required in SCHEMA_A.items()) else "PARTIAL_A"
    valid_b = all(required <= columns.get(table, set()) for table, required in SCHEMA_B.items())
    valid_check = transfer_check is not None and "Warehouse Holding" in transfer_check
    return "B" if valid_b and valid_check else "PARTIAL_B"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect 0090 migration provenance without modifying PostgreSQL")
    parser.add_argument("--expected", choices=["A", "B"], help="Require this original migration variant and revision 0090")
    args = parser.parse_args(argv)

    # Same precedence as app.core.config: the process environment overrides .env.
    project_root = Path(__file__).resolve().parent.parent if Path(__file__).parent.name == 'tools' else Path.cwd()
    load_dotenv(project_root / ".env", override=False)
    database_url = os.getenv("DATABASE_URL", "")
    if not database_url:
        print("BLOCKED: DATABASE_URL is absent; no database contacted.")
        return 2
    try:
        parsed = make_url(database_url)
    except Exception:
        print("BLOCKED: DATABASE_URL cannot be parsed; credentials never printed.")
        return 2
    if parsed.drivername not in {"postgresql", "postgresql+psycopg"}:
        print("BLOCKED: unsupported URL dialect (only PostgreSQL is permitted).")
        return 2
    # The ERP installs psycopg3. Force its dialect for plain postgresql:// URLs.
    if parsed.drivername == "postgresql":
        parsed = parsed.set(drivername="postgresql+psycopg")

    print("APEX GEN2 — READ-ONLY DATABASE PROVENANCE AUDIT")
    print("Target: PostgreSQL | host=%s | port=%s | database=%s | credentials=HIDDEN" % (
        parsed.host or "(socket/default)", parsed.port or "(default)", parsed.database or "(unspecified)",
    ))

    engine = None
    try:
        engine = create_engine(parsed, pool_pre_ping=False, connect_args={"connect_timeout": 8})
        with engine.connect() as conn:
            # Explicit PostgreSQL read-only transaction: no schema/data changes.
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            actual = conn.execute(text("SELECT current_database() AS db_name, current_schema() AS schema_name, inet_server_addr()::text AS server_addr, inet_server_port() AS server_port")).mappings().one()
            print("Connected database=%s | schema=%s | server=%s:%s" % (
                actual["db_name"], actual["schema_name"], actual["server_addr"] or "(local/socket)", actual["server_port"] or "(default)",
            ))
            if conn.execute(text("SELECT to_regclass('alembic_version') IS NOT NULL")).scalar():
                revisions = [str(row[0]) for row in conn.execute(text("SELECT version_num FROM alembic_version"))]
            else:
                revisions = []
            print("Database alembic_version rows: %s" % (", ".join(revisions) if revisions else "NONE / TABLE NOT FOUND"))
            fields = conn.execute(text("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name IN (" + ",".join("'"+t+"'" for t in TABLES) + ")"))
            columns: dict[str, set[str]] = {}
            for table_name, column_name in fields:
                columns.setdefault(str(table_name), set()).add(str(column_name))
            cdefs = [str(row[0]) for row in conn.execute(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_transfer_outs_source_type' AND conrelid = to_regclass('transfer_outs')"))]
            transfer_check = cdefs[0] if len(cdefs) == 1 else None
            variant = identify_variant(columns, transfer_check)
            constraints: dict[str, set[str]] = {}
            constraint_query = """SELECT tab.relname AS table_name, con.conname AS name
                FROM pg_constraint AS con JOIN pg_class AS tab ON tab.oid = con.conrelid
                JOIN pg_namespace AS ns ON ns.oid = tab.relnamespace
                WHERE ns.nspname = current_schema() AND tab.relname IN (""" + ",".join("'"+t+"'" for t in TABLES) + ")"
            for table_name, constraint_name in conn.execute(text(constraint_query)):
                constraints.setdefault(str(table_name), set()).add(str(constraint_name))
            indexes: dict[str, set[str]] = {}
            index_query = "SELECT tablename, indexname FROM pg_indexes WHERE schemaname=current_schema() AND tablename IN (" + ",".join("'"+t+"'" for t in TABLES) + ")"
            for table_name, index_name in conn.execute(text(index_query)):
                indexes.setdefault(str(table_name), set()).add(str(index_name))
            if variant == 'A' and not (expected_objects_present(constraints, CONSTRAINTS_A) and expected_objects_present(indexes, INDEXES_A)):
                variant = 'PARTIAL_A_CONSTRAINTS_OR_INDEXES'
            if variant == 'B' and not (expected_objects_present(constraints, CONSTRAINTS_B) and expected_objects_present(indexes, INDEXES_B)):
                variant = 'PARTIAL_B_CONSTRAINTS_OR_INDEXES'
            print("Detected schema variant: %s" % variant)
            print("Variant A tables present: %s/%s" % (sum(x in columns for x in SCHEMA_A), len(SCHEMA_A)))
            print("Variant B tables present: %s/%s" % (sum(x in columns for x in SCHEMA_B), len(SCHEMA_B)))
            print("Has Warehouse Holding transfer source constraint: %s" % ("YES" if transfer_check and 'Warehouse Holding' in transfer_check else "NO / NOT FOUND"))
            conn.rollback()
    except Exception as exc:
        # Never emit exception text or tracebacks: connection errors sometimes
        # include DSNs, server details or other sensitive parameters.
        print("BLOCKED: connection or read-only query failed (error class: %s)." % type(exc).__name__)
        return 2
    finally:
        if engine is not None:
            engine.dispose()

    if len(revisions) != 1 or revisions[0] != REVISION_0090:
        print("BLOCKED: current DB revision is not exactly 20261022_0090; investigate provenance and missing later revisions.")
        return 2
    if variant not in {"A", "B"}:
        print("BLOCKED: schema cannot be uniquely matched to either original 0090 migration.")
        return 2
    if args.expected and args.expected != variant:
        print("BLOCKED: selected source migration does NOT match the observed database schema.")
        return 2
    print("MATCH: revision and schema correspond to original 0090 variant %s." % variant)
    print("This is a read-only provenance match, NOT an application regression test or database upgrade validation.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
