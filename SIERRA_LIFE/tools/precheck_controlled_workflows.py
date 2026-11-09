#!/usr/bin/env python3
"""Read-only migration provenance and focused schema check. Never repairs or stamps.

Run from the application root with the intended DATABASE_URL configured. Output
contains schema metadata only. A successful check is not permission to migrate,
proof of a complete schema match, or a substitute for a verified backup.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from alembic.config import Config
from alembic.script import ScriptDirectory
from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "20261026_0102"
CANDIDATE = "20261027_0103_compat"
NEW_TABLES = (
    "sales_order_approvals", "sales_order_approval_lines", "delivery_offer_revisions",
    "delivery_offer_revision_lines", "delivery_offer_revision_allocations",
    "delivery_replacement_groups", "delivery_replacement_originals",
    "delivery_replacement_items", "delivery_replacement_mappings",
)


def collect():
    load_dotenv(ROOT / ".env", override=False)
    url = os.environ.get("DATABASE_URL")
    if not url:
        return {"read_only": True, "status": "BLOCKED", "reason": "DATABASE_URL is not configured."}
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    history = ScriptDirectory.from_config(config)
    known = {revision.revision for revision in history.walk_revisions()}
    result = {"read_only": True, "source_heads": history.get_heads(), "status": "BLOCKED"}
    engine = create_engine(url)
    try:
        if engine.dialect.name != "postgresql":
            raise ValueError("Only the configured central PostgreSQL database is supported.")
        with engine.connect() as connection, connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SET LOCAL statement_timeout='10s'"))
            connection.execute(text("SET LOCAL lock_timeout='2s'"))
            inspector = inspect(connection)
            tables = set(inspector.get_table_names())
            revisions = list(connection.execute(text("SELECT version_num FROM alembic_version")).scalars()) if "alembic_version" in tables else []
            result["database_revisions"] = revisions
            result["unknown_revisions"] = sorted(set(revisions) - known)
            result["server_version"] = connection.execute(text("SHOW server_version")).scalar_one()
            required = {
                "users": {"id", "staff_access"}, "operations_order_lines": {"id", "item_id", "operations_order_id"},
                "delivery_request_offers": {"id", "delivery_request_id", "status"},
                "user_dashboard_layouts": {"id", "user_id"},
                "operations_opening_import_batches": {"id", "validation_cursor", "source_digest", "validated_digest"},
            }
            if revisions == [CANDIDATE]:
                required["delivery_request_offers"].update({"version", "change_request_remarks"})
                required["user_dashboard_layouts"].add("ui_preferences")
                required.update({name: {"id"} for name in NEW_TABLES})
            missing = {}
            for table, columns in required.items():
                actual = {column["name"] for column in inspector.get_columns(table)} if table in tables else set()
                if columns - actual:
                    missing[table] = sorted(columns - actual)
            result["missing_required_columns"] = missing
            bad_ids = []
            for table in NEW_TABLES:
                if table not in tables:
                    continue
                columns = {column["name"]: str(column["type"]) for column in inspector.get_columns(table)}
                relational = {"id"}
                for foreign_key in inspector.get_foreign_keys(table):
                    relational.update(foreign_key["constrained_columns"])
                bad_ids.extend(f"{table}.{column}: {columns.get(column)}" for column in relational if columns.get(column) != "BIGINT")
            result["non_bigint_new_relationships"] = bad_ids
            result["unvalidated_new_constraints"] = list(connection.execute(text(
                "SELECT c.conname FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid "
                "JOIN pg_namespace n ON n.oid=t.relnamespace "
                "WHERE n.nspname=current_schema() AND t.relname=ANY(:tables) AND NOT c.convalidated"
            ), {"tables": list(NEW_TABLES)}).scalars())
            if history.get_heads() != [CANDIDATE]:
                result["reason"] = "Mixed source migration branches. Extract the compatibility ZIP into a fresh folder; do not copy old migration files."
            elif result["unknown_revisions"]:
                result["reason"] = "Recover authentic missing migration history and verify the schema on a compatible copy. Do not invent 0102, stamp, downgrade, reset, or upgrade this database."
            elif revisions not in ([BASELINE], [CANDIDATE]):
                result["reason"] = "Database is not at the verified source baseline or candidate revision. Reconcile its authentic history first."
            elif missing or bad_ids or result["unvalidated_new_constraints"]:
                result["reason"] = "Focused schema checks failed. Investigate without changing business data."
            elif revisions == [BASELINE] and (problems := history.get_revision(CANDIDATE).module.precheck(connection)):
                result["reason"] = "0102 compatibility precheck failed: " + " ".join(problems)
            else:
                result["status"] = "FOCUSED_CHECKS_PASS"
                result["reason"] = "History is recognized and focused catalog checks pass. Full schema/data comparison, verified backup and native PostgreSQL acceptance are still required."
    finally:
        engine.dispose()
    return result


def main():
    try:
        result = collect()
    except Exception as exc:
        result = {"read_only": True, "status": "BLOCKED", "error_type": type(exc).__name__,
                  "reason": "Precheck could not complete. No changes were attempted. Check configuration, connectivity and authentic migration history."}
    print(json.dumps(result, indent=2, default=str))
    return 0 if result["status"] == "FOCUSED_CHECKS_PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
