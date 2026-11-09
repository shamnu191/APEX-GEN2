"""Add independent Sales delivery locations without changing historical values.

Revision ID: 20261101_0118_delivery_location
Revises: 20261101_0117_task_assignees

The historical hospital column remains the storage for the renamed Delivery
Type label. Delivery Location is a separate nullable relational field. Existing
Sales lines and pending approval requests receive NULL, without a data backfill.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261101_0118_delivery_location"
down_revision = "20261101_0117_task_assignees"
branch_labels = None
depends_on = None

ADDITIONS = {
    "operations_order_lines": {"delivery_location": "VARCHAR(300)"},
    "sales_order_approvals": {"delivery_location": "VARCHAR(300)"},
}
LOCATION_INDEX = "ix_operations_lines_delivery_location"


def precheck(connection, *, applied=False, verify_empty=False):
    """Read-only source/schema validation, including the immediate upgrade result."""
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    problems = []
    for table in ADDITIONS:
        if table not in tables:
            problems.append("Required Sales table is missing: " + table)
            continue
        columns = {column["name"]: column for column in inspector.get_columns(table, schema="public")}
        identity = columns.get("id", {})
        if not isinstance(identity.get("type"), sa.BigInteger) or identity.get("nullable", True):
            problems.append("Canonical Sales BIGINT identity is missing/wrong: " + table)
        if inspector.get_pk_constraint(table, schema="public").get("constrained_columns") != ["id"]:
            problems.append("Canonical Sales primary key is missing: " + table)
        historical = columns.get("hospital", {})
        if not isinstance(historical.get("type"), sa.String) or historical["type"].length != 300 or not historical.get("nullable", False):
            problems.append("Historical Delivery Type column is missing/wrong: " + table + ".hospital")
        location = columns.get("delivery_location")
        if not applied:
            if location is not None:
                problems.append("Future Delivery Location column already exists: " + table)
        elif (location is None or not isinstance(location["type"], sa.String)
              or location["type"].length != 300 or not location.get("nullable", False)
              or location.get("default") is not None or location.get("computed") is not None):
            problems.append("Delivery Location must be independent nullable VARCHAR(300), without a default: " + table)
    if "operations_order_lines" in tables:
        indexes = {row["name"]: row for row in inspector.get_indexes("operations_order_lines", schema="public")}
        location_index = indexes.get(LOCATION_INDEX)
        if applied:
            if (location_index is None or location_index.get("column_names") != ["delivery_location"]
                    or location_index.get("unique") or location_index.get("dialect_options", {}).get("postgresql_where")):
                problems.append("The canonical Delivery Location search/sort index is missing/wrong.")
        elif location_index is not None:
            problems.append("Future Delivery Location index already exists under an earlier revision.")
    if applied and verify_empty and not problems:
        for table in ADDITIONS:
            # Only static reviewed table identifiers are interpolated here.
            if connection.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM public.{table} WHERE delivery_location IS NOT NULL)")).scalar_one():
                problems.append("Historical Delivery Location must remain NULL immediately after migration: " + table)
    return problems


def upgrade():
    connection = op.get_bind()
    problems = precheck(connection)
    if problems:
        raise RuntimeError("Delivery Location migration stopped: " + " ".join(problems))
    for table in ADDITIONS:
        op.add_column(table, sa.Column("delivery_location", sa.String(300), nullable=True))
    op.create_index(LOCATION_INDEX, "operations_order_lines", ["delivery_location"])
    problems = precheck(connection, applied=True, verify_empty=True)
    if problems:
        raise RuntimeError("Delivery Location migration verification failed: " + " ".join(problems))


def downgrade():
    connection = op.get_bind()
    for table in ADDITIONS:
        if connection.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM public.{table} WHERE delivery_location IS NOT NULL)")).scalar_one():
            raise RuntimeError("Delivery Location data exists. Restore a verified pre-upgrade backup instead of discarding it.")
    op.drop_index(LOCATION_INDEX, table_name="operations_order_lines")
    for table in reversed(ADDITIONS):
        op.drop_column(table, "delivery_location")
