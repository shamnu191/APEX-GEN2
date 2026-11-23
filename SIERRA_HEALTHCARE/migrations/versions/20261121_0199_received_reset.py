"""Include terminal Healthcare received shipments in Complete Operational Reset.

Forward-only, schema/trigger definitions only. No stock, shipment, receipt or
other business record is reset, changed or deleted while applying migration.
Inventory Only and optional-backup 0198 requirements remain unchanged.
"""
from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = "20261121_0199_received_reset"
down_revision = "20261121_0198_backup_optional"
branch_labels = None
depends_on = None

SHIPMENT_TABLES = ("shipments", "shipment_lines", "shipment_line_batches", "shipment_activities", "shipment_comments")
REQUIRED = set(SHIPMENT_TABLES) | {"apex_database_identity", "warehouse_receipts", "purchase_order_dispatches",
    "inventory_reset_runs", "inventory_reset_retired_sources"}


def _sql():
    return (Path(__file__).resolve().parents[1] / "schema" / "inventory_reset_0199_shipment_guards.sql").read_text(encoding="utf-8")


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    problems = []
    if missing := REQUIRED - tables:
        return ["Healthcare reset/shipment tables missing: " + ", ".join(sorted(missing))]
    identity = connection.execute(sa.text(
        "SELECT workspace, instance_id FROM public.apex_database_identity WHERE id=1")).one_or_none()
    if not identity or identity.workspace != "healthcare" or identity.instance_id is None:
        return ["Received-shipment reset migration is restricted to identified Sierra Healthcare databases."]
    existing = set(connection.scalars(sa.text("""SELECT c.relname FROM pg_trigger t
        JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE NOT t.tgisinternal AND n.nspname='public' AND t.tgname='trg_reset_fence_0197'
        AND t.tgenabled='O'""")))
    if "warehouse_receipts" not in existing:
        problems.append("The existing 0197 reset protection is not installed. Apply the migration chain in order.")
    shipping = existing & set(SHIPMENT_TABLES)
    if applied:
        if missing := set(SHIPMENT_TABLES) - shipping:
            problems.append("Received-shipment reset triggers missing: " + ", ".join(sorted(missing)))
        expected_sql = _sql()
        expected_body = expected_sql.split("$reset$", 2)[1].strip()
        actual_body = connection.scalar(sa.text("""SELECT p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname='public' AND p.proname='apex_operational_reset_fence_0197' AND p.pronargs=0"""))
        if not isinstance(actual_body, str) or actual_body.strip() != expected_body:
            problems.append("Received-shipment replay protection function differs from the reviewed 0199 SQL.")
    elif shipping:
        problems.append("Received-shipment reset triggers already exist before the recorded revision; do not stamp or repeat the migration.")
    return problems


def upgrade():
    connection = op.get_bind()
    if problems := precheck(connection, applied=False):
        raise RuntimeError("0199 Healthcare shipment reset precheck failed: " + " ".join(problems))
    op.execute(_sql())
    if problems := precheck(connection, applied=True):
        raise RuntimeError("0199 Healthcare shipment reset verification failed: " + " ".join(problems))


def downgrade():
    raise RuntimeError("0199 is forward-only. Shipment replay protections and reset history must not be dropped.")
