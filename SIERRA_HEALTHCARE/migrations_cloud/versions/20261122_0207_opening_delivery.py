"""Optional imported Sales PO Delivered opening, without stock or invoice changes.

Existing lines are backfilled with zero and retain their current delivered,
invoice, booking, DOE and remaining amounts. New lines may record a historical
Delivered opening through a separately validated Excel import; no transfer,
stock movement or invoice is fabricated by this migration.
"""
from alembic import op
import sqlalchemy as sa
import re

revision = "20261122_0207_opening_delivery"
down_revision = "20261122_0206_drq_location"
branch_labels = None
depends_on = None

COLUMN = "opening_delivered_qty"
CONSTRAINT = "ck_operations_lines_opening_delivered"


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    if not {"apex_database_identity", "operations_order_lines"}.issubset(tables):
        return ["Missing required Sierra Healthcare identity/Sales PO tables."]
    identity = connection.execute(sa.text(
        "SELECT workspace, instance_id FROM public.apex_database_identity WHERE id=1"
    )).one_or_none()
    if not identity or identity.workspace != "healthcare" or identity.instance_id is None:
        return ["0207 must target the identified Sierra Healthcare database only."]
    if "alembic_version_life" in tables:
        return ["A Life migration marker exists; Healthcare schema changes are not allowed."]
    cols = {c["name"]: c for c in inspector.get_columns("operations_order_lines", schema="public")}
    checks = {c["name"] for c in inspector.get_check_constraints("operations_order_lines", schema="public")}
    if not applied:
        if COLUMN in cols or CONSTRAINT in checks:
            return ["Delivered opening schema already exists before the recorded 0207 revision. Do not stamp or overwrite history."]
        return []
    field = cols.get(COLUMN)
    if not field:
        return ["Missing operations_order_lines.opening_delivered_qty after migration."]
    kind = str(field["type"].compile(dialect=connection.dialect)).upper()
    if kind != "BIGINT" or field["nullable"] or re.sub(r"[()\'\s]", "", str(field.get("default") or "").lower()) not in {"0", "0::bigint", "0::integer"}:
        return ["Unexpected Delivered opening column type, nullability or default."]
    if CONSTRAINT not in checks:
        return ["Missing Delivered opening quantity safety constraint."]
    return []


def upgrade():
    connection = op.get_bind()
    if problems := precheck(connection):
        raise RuntimeError("0207 Healthcare precheck failed: " + " ".join(problems))
    op.add_column("operations_order_lines", sa.Column(COLUMN, sa.BigInteger(), nullable=False,
        server_default=sa.text("0")), schema="public")
    op.create_check_constraint(CONSTRAINT, "operations_order_lines",
        "opening_delivered_qty >= 0 AND (quantity IS NULL OR opening_delivered_qty <= quantity)",
        schema="public")
    if problems := precheck(connection, applied=True):
        raise RuntimeError("0207 Healthcare verification failed: " + " ".join(problems))


def downgrade():
    raise RuntimeError("0207 is forward-only. Historical imported delivery balances must not be deleted.")
