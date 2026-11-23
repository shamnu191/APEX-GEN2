"""Healthcare Admin selected-item inventory removal: metadata and source guards.

Additive, forward-only schema migration. Applying it never removes stock,
releases commitments, changes historical quantities, or invokes email.
"""
from pathlib import Path
import re

from alembic import op
import sqlalchemy as sa

revision = "20261122_0203_item_removal"
down_revision = "20261121_0200_business_reset"
branch_labels = None
depends_on = None

REQUIRED = {"apex_database_identity", "users", "items", "inventory_receipts",
    "inventory_receipt_locations", "inventory_stock_removals", "stock_activities",
    "inbound_receipts", "inbound_receipt_lines", "inbound_receipt_batches",
    "delivery_request_offers", "delivery_request_offer_allocation_lines",
    "delivery_request_offer_lines", "delivery_offer_revisions", "delivery_offer_revision_lines", "delivery_offer_revision_allocations",
    "auto_allocation_drafts", "auto_allocation_draft_lines", "auto_allocation_draft_batches",
    "operations_batch_allocations",
    "inventory_reset_runs", "inventory_reset_backups", "inventory_reset_retired_sources"}
NEW_COLUMNS = {
    "inbound_receipt_lines": ("admin_removal_run_id",),
    "stock_activities": ("admin_removal_run_id", "removed_inventory_allocation_id", "removed_inbound_line_id"),
    "delivery_request_offers": ("inventory_removal_run_id",),
    "delivery_request_offer_allocation_lines": ("inventory_removal_run_id",),
    "operations_batch_allocations": ("replaces_allocation_id",),
}
RUN_COLUMNS = {"id", "removal_ref", "request_key", "request_hash", "workspace",
    "database_name", "database_instance_id", "actor_id", "actor_username", "remarks",
    "snapshot_digest", "before_snapshot", "result", "status", "created_at", "completed_at"}


def _sql():
    return (Path(__file__).resolve().parents[1] / "schema" / "inventory_item_removal_0203.sql").read_text(encoding="utf-8")


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    if missing := REQUIRED - tables:
        return ["Required Healthcare inventory tables are missing: " + ", ".join(sorted(missing))]
    identity = connection.execute(sa.text(
        "SELECT workspace, instance_id FROM public.apex_database_identity WHERE id=1")).one_or_none()
    if not identity or identity.workspace != "healthcare" or identity.instance_id is None:
        return ["Item removal migration requires the identified Sierra Healthcare database."]
    if "alembic_version_life" in tables:
        return ["Sierra Life migration markers are present in the Healthcare target; no change is allowed."]
    problems = []
    columns = {table: {row["name"] for row in inspector.get_columns(table, schema="public")} for table in NEW_COLUMNS}
    if not applied:
        if "admin_inventory_removal_runs" in tables or any(set(names) & columns[table] for table, names in NEW_COLUMNS.items()):
            return ["0203 objects already exist before the recorded revision. Inspect the sanitized migration status; do not stamp or repeat unknown changes."]
        existing = set(connection.scalars(sa.text("""SELECT c.relname FROM pg_trigger t
            JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')
              AND t.tgname='trg_inventory_retired_source_0197'""")))
        if not {"inventory_receipts", "inbound_receipt_lines", "stock_activities"}.issubset(existing):
            problems.append("The existing Healthcare retired-source guards are missing. Apply the preceding migration chain in order.")
        return problems
    if "admin_inventory_removal_runs" not in tables:
        return ["Permanent Admin item removal evidence table is missing."]
    if missing := RUN_COLUMNS - {row["name"] for row in inspector.get_columns("admin_inventory_removal_runs", schema="public")}:
        problems.append("Admin item removal evidence columns are missing: " + ", ".join(sorted(missing)))
    for table, names in NEW_COLUMNS.items():
        if missing := set(names) - columns[table]:
            problems.append("Missing item removal columns in " + table + ": " + ", ".join(sorted(missing)))
        fks = {tuple(row["constrained_columns"]): row for row in inspector.get_foreign_keys(table, schema="public")}
        for name in names:
            target = "inventory_receipt_locations" if name == "removed_inventory_allocation_id" else (
                "inbound_receipt_lines" if name == "removed_inbound_line_id" else (
                "operations_batch_allocations" if name == "replaces_allocation_id" else "admin_inventory_removal_runs"))
            fk = fks.get((name,), {})
            if fk.get("referred_table") != target or fk.get("options", {}).get("ondelete") != "RESTRICT":
                problems.append("Required canonical removal relationship is missing: " + table + "." + name)
    uniques = {row["name"] for row in inspector.get_unique_constraints("stock_activities", schema="public")}
    if not {"uq_stock_item_remove_allocation", "uq_stock_item_remove_pending"}.issubset(uniques):
        problems.append("Unique per-position removal adjustment protection is missing.")
    if "uq_operations_batch_replacement" not in {row["name"] for row in inspector.get_unique_constraints("operations_batch_allocations", schema="public")}:
        problems.append("Unique retired-allocation re-selection protection is missing.")
    checks = {row["name"]: row["sqltext"] for row in inspector.get_check_constraints("stock_activities", schema="public")}
    if "ADMIN_ITEM_REMOVAL" not in checks.get("ck_stock_activities_reset_shape", ""):
        problems.append("The canonical StockActivity removal shape is missing.")
    triggers = set(connection.execute(sa.text("""SELECT c.relname,t.tgname FROM pg_trigger t
        JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')
          AND t.tgqual IS NULL AND t.tgnargs=0""")).all())
    expected = re.findall(r'CREATE TRIGGER "([a-z0-9_]+)" .*? ON public\."([a-z0-9_]+)"', _sql())
    for name, table in expected:
        if (table, name) not in triggers:
            problems.append("Required stock-source/evidence guard is missing: " + table + ".")
    for name, body in re.findall(r"CREATE OR REPLACE FUNCTION public\.(\w+)\([^;]*?AS \$\$(.*?)\$\$", _sql(), re.S):
        actual = connection.scalar(sa.text("""SELECT p.prosrc FROM pg_proc p
            JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=:name"""), {"name": name})
        if not isinstance(actual, str) or actual.strip() != body.strip():
            problems.append("Reviewed item removal protection function differs: " + name + ".")
    return problems


def upgrade():
    connection = op.get_bind()
    if problems := precheck(connection, applied=False):
        raise RuntimeError("0203 Healthcare item removal precheck failed: " + " ".join(problems))
    blocks = re.findall(r"DO \$migration0203\$.*?END \$migration0203\$;", _sql(), re.S)
    if len(blocks) != 62:
        raise RuntimeError("The reviewed 0203 schema statements are incomplete; no change was applied.")
    for block in blocks:
        op.execute(block)
    if problems := precheck(connection, applied=True):
        raise RuntimeError("0203 Healthcare item removal verification failed: " + " ".join(problems))


def downgrade():
    raise RuntimeError("0203 is forward-only. Removal evidence and stock-source protections must not be discarded.")
