"""Explicit Healthcare Delivery Request destination, without historical backfill.

This optional destination belongs to the request header. It is not a stock
source/location foreign key. Existing requests keep NULL and retain their
original approval, stock, schedule and transaction history.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261122_0206_drq_location"
down_revision = "20261122_0204_sales_doe"
branch_labels = None
depends_on = None


def precheck(connection, *, applied=False):
    """Read-only checks for the existing reviewed migration runner."""
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    required = {"apex_database_identity", "delivery_requests"}
    if missing := required - tables:
        return ["Missing Healthcare request tables: " + ", ".join(sorted(missing))]
    identity = connection.execute(sa.text(
        "SELECT workspace, instance_id FROM public.apex_database_identity WHERE id=1"
    )).one_or_none()
    if not identity or identity.workspace != "healthcare" or identity.instance_id is None:
        return ["0206 requires the identified Sierra Healthcare database."]
    if "alembic_version_life" in tables:
        return ["A Sierra Life migration marker exists in this target; no Healthcare changes are allowed."]
    column = next((entry for entry in inspector.get_columns("delivery_requests", schema="public")
                   if entry["name"] == "delivery_location"), None)
    if not applied:
        return (["Delivery Location already exists before the recorded 0206 revision. Inspect status; do not stamp or overwrite history."]
                if column else [])
    if column is None:
        return ["Missing delivery_requests.delivery_location."]
    actual_type = str(column["type"].compile(dialect=connection.dialect)).upper()
    if actual_type != "VARCHAR(255)" or not column["nullable"] or column.get("default") is not None:
        return ["Unexpected Delivery Location type, nullability or default; expected nullable VARCHAR(255) without a default."]
    return []


def upgrade():
    connection = op.get_bind()
    if problems := precheck(connection, applied=False):
        raise RuntimeError("0206 Healthcare destination precheck failed: " + " ".join(problems))
    op.add_column("delivery_requests", sa.Column("delivery_location", sa.String(255), nullable=True), schema="public")
    if problems := precheck(connection, applied=True):
        raise RuntimeError("0206 Healthcare destination verification failed: " + " ".join(problems))


def downgrade():
    raise RuntimeError("0206 is forward-only. Saved request destinations and historical business records must be preserved.")
