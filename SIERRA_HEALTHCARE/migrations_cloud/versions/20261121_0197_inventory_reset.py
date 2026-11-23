"""Explicit administrator Inventory / Operational Reset evidence and guards.

Schema only. No reset, historical renumbering, balance change, receipt deletion,
sequence restart, database stamp or business-data migration is performed here.
The frozen SQL snapshots are shared byte-for-byte by local and cloud histories.
"""
from pathlib import Path
import re

from alembic import op
import sqlalchemy as sa

revision = "20261121_0197_inventory_reset"
down_revision = "20261120_0195_drq_timing"
branch_labels = None
depends_on = None

NEW_TABLES = ("inventory_reset_backups", "inventory_reset_runs", "inventory_reset_retired_sources")
ADDED_COLUMNS = {
    "inventory_receipts": {"inventory_reset_run_id"},
    "inbound_receipt_lines": {"inventory_reset_run_id"},
    "stock_activities": {"reset_run_id", "reset_inventory_allocation_id", "reset_inbound_line_id"},
}
REQUIRED = {"users", "apex_database_identity", "inventory_receipts", "inventory_receipt_locations", "stock_activities", "inbound_receipts", "inbound_receipt_lines", "inbound_receipt_batches", "warehouse_receipts"}
RESET_SHAPE = "(activity_type <> 'ADMIN_INVENTORY_RESET' AND inventory_receipt_id IS NOT NULL AND reset_run_id IS NULL AND reset_inventory_allocation_id IS NULL AND reset_inbound_line_id IS NULL) OR (activity_type = 'ADMIN_INVENTORY_RESET' AND reset_run_id IS NOT NULL AND quantity_out IS NOT NULL AND quantity_out > 0 AND quantity_in IS NULL AND internal_quantity IS NULL AND old_quantity IS NOT NULL AND new_quantity IS NOT NULL AND old_quantity = quantity_out AND new_quantity = 0 AND ((inventory_receipt_id IS NOT NULL AND reset_inventory_allocation_id IS NOT NULL AND reset_inbound_line_id IS NULL) OR (inventory_receipt_id IS NULL AND reset_inventory_allocation_id IS NULL AND reset_inbound_line_id IS NOT NULL)))"


def _sql(name):
    return (Path(__file__).resolve().parents[1] / "schema" / name).read_text(encoding="utf-8")


def _guard_problems(connection):
    source = _sql("inventory_reset_0197_guards.sql")
    expected = set(re.findall(r'CREATE TRIGGER "?(\w+)"? BEFORE (?:INSERT OR UPDATE OR DELETE|UPDATE OR DELETE) ON public\."(\w+)"', source))
    actual = set(connection.execute(sa.text("""SELECT t.tgname,c.relname FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal AND t.tgenabled='O'""")).all())
    problems = [f"Missing or disabled reset trigger: {table}.{trigger}." for trigger, table in sorted(expected - actual)]
    # Match dollar-quoted function bodies, including the full operational fence.
    for name, marker, body in re.findall(r"CREATE OR REPLACE FUNCTION (?:public\.)?(\w+)\([^;]*?AS (\$\w*\$)(.*?)\2", source, re.S):
        actual_body = connection.scalar(sa.text("SELECT p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=:name"), {"name": name})
        if not isinstance(actual_body, str) or actual_body.strip() != body.strip():
            problems.append("Reset guard body differs from this reviewed revision: " + name + ".")
    return problems


def precheck(connection, *, applied=False):
    """Read-only local/cloud preview; ambiguous or partial schema fails closed."""
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    missing = REQUIRED - tables
    if missing:
        return ["Missing canonical Healthcare tables: " + ", ".join(sorted(missing))]
    identity_columns = {c["name"] for c in inspector.get_columns("apex_database_identity", schema="public")}
    if not {"id", "workspace", "instance_id"}.issubset(identity_columns):
        return ["Healthcare database identity is missing or ambiguous."]
    identity = connection.execute(sa.text("SELECT workspace,instance_id FROM public.apex_database_identity WHERE id=1")).one_or_none()
    if not identity or identity.workspace != "healthcare" or identity.instance_id is None:
        return ["Inventory & Operational Reset migration belongs to an identified Sierra Healthcare database only."]
    problems = []
    if not applied and set(NEW_TABLES) & tables:
        problems.append("Reset evidence tables already exist before the recorded revision; inspect migration history without stamping.")
    if applied and set(NEW_TABLES) - tables:
        problems.append("Missing reset evidence tables: " + ", ".join(sorted(set(NEW_TABLES) - tables)))
    for table, names in ADDED_COLUMNS.items():
        columns = {row["name"]: row for row in inspector.get_columns(table, schema="public")}
        if not applied and names & columns.keys():
            problems.append(table + ": reset columns already exist before this revision.")
        if applied:
            for name in sorted(names):
                if name not in columns or str(columns[name]["type"]) != "BIGINT" or not columns[name]["nullable"]:
                    problems.append(f"Missing or incompatible reset column: {table}.{name}.")
    if applied:
        columns = {row["name"]: row for row in inspector.get_columns("stock_activities", schema="public")}
        if not columns["inventory_receipt_id"]["nullable"]:
            problems.append("Pending-only reset movements require the guarded nullable Inventory anchor.")
        checks = {entry["name"] for entry in inspector.get_check_constraints("stock_activities", schema="public")}
        if "ck_stock_activities_reset_shape" not in checks:
            problems.append("Missing strict reset movement source constraint.")
        if not (set(NEW_TABLES) - tables):
            problems.extend(_guard_problems(connection))
    return problems


def upgrade():
    connection = op.get_bind()
    problems = precheck(connection, applied=False)
    if problems:
        raise RuntimeError("0197 Healthcare reset precheck failed: " + " ".join(problems))
    op.execute(_sql("inventory_reset_0197_tables.sql"))
    for table in ("inventory_receipts", "inbound_receipt_lines"):
        op.add_column(table, sa.Column("inventory_reset_run_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key("fk_" + table + "_reset_run", table, "inventory_reset_runs", ["inventory_reset_run_id"], ["id"], ondelete="RESTRICT")
        op.create_index("ix_" + table + "_inventory_reset_run_id", table, ["inventory_reset_run_id"])
    op.alter_column("stock_activities", "inventory_receipt_id", existing_type=sa.BigInteger(), nullable=True)
    for name, parent in (("reset_run_id", "inventory_reset_runs"), ("reset_inventory_allocation_id", "inventory_receipt_locations"), ("reset_inbound_line_id", "inbound_receipt_lines")):
        op.add_column("stock_activities", sa.Column(name, sa.BigInteger(), nullable=True))
        op.create_foreign_key("fk_stock_activities_" + name, "stock_activities", parent, [name], ["id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_stock_activities_reset_shape", "stock_activities", RESET_SHAPE)
    op.create_unique_constraint("uq_stock_reset_allocation", "stock_activities", ["reset_run_id", "reset_inventory_allocation_id"])
    op.create_unique_constraint("uq_stock_reset_pending_line", "stock_activities", ["reset_run_id", "reset_inbound_line_id"])
    op.create_index("ix_stock_reset_allocation", "stock_activities", ["reset_inventory_allocation_id"])
    op.execute(_sql("inventory_reset_0197_guards.sql"))
    problems = precheck(connection, applied=True)
    if problems:
        raise RuntimeError("0197 Healthcare reset post-migration verification failed: " + " ".join(problems))


def downgrade():
    raise RuntimeError("0197 is forward-only. Reset evidence and historical source protections must never be dropped by a downgrade.")
