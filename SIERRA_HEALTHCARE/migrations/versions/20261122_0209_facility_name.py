"""Healthcare Sales PO Facility Name (line-specific), independent of Facility Type.

No existing orders, names, quantities, invoices, or inventory records are changed.
Legacy rows retain NULL Facility Name. This revision is Healthcare only.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261122_0209_facility_name"
down_revision = "20261122_0207_opening_delivery"
branch_labels = None
depends_on = None

TABLES = ("operations_order_lines", "sales_order_approval_lines")
COLUMN = "facility_name"


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    required = set(TABLES) | {"apex_database_identity"}
    if not required.issubset(tables):
        return ["Missing Healthcare schema prerequisites: " + ", ".join(sorted(required - tables))]
    identity = connection.execute(sa.text(
        "SELECT workspace, instance_id FROM public.apex_database_identity WHERE id=1"
    )).one_or_none()
    if not identity or identity.workspace != "healthcare" or identity.instance_id is None:
        return ["Facility Name migration must target the identified Sierra Healthcare database."]
    if "alembic_version_life" in tables:
        return ["Life migration marker detected; abort Healthcare migration."]
    for table in TABLES:
        columns = {c["name"]: c for c in inspector.get_columns(table, schema="public")}
        col = columns.get(COLUMN)
        if not applied and col:
            return [f"{table}.{COLUMN} already exists before migration; inspect recorded revision."]
        if applied:
            if not col:
                return [f"{table}.{COLUMN} missing after migration."]
            actual_type = str(col["type"].compile(dialect=connection.dialect)).upper()
            if actual_type != "VARCHAR(200)" or not col["nullable"] or col.get("default") is not None:
                return [f"Unexpected {table}.{COLUMN}: expected nullable VARCHAR(200), no default."]
    return []


def upgrade():
    connection = op.get_bind()
    if errors := precheck(connection):
        raise RuntimeError("0209 Healthcare Facility Name precheck failed: " + " ".join(errors))
    for table in TABLES:
        op.add_column(table, sa.Column(COLUMN, sa.String(200), nullable=True), schema="public")
    if errors := precheck(connection, applied=True):
        raise RuntimeError("0209 Healthcare Facility Name verification failed: " + " ".join(errors))


def downgrade():
    raise RuntimeError("0209 is forward-only; saved Facility Names and Sales PO histories must be preserved.")
