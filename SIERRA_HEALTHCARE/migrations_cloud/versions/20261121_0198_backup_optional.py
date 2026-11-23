"""Allow optional backup evidence for explicit administrator resets (Healthcare only).

Schema-only, forward-only; never performs a reset. Existing verified backup
rows and existing reset-run references remain unchanged. A NULL backup_id in
new run rows explicitly denotes no backup verified/supplied.
"""

from alembic import op
import sqlalchemy as sa

revision = "20261121_0198_backup_optional"
down_revision = "20261121_0197_inventory_reset"
branch_labels = None
depends_on = None


def _precheck(connection, *, applied):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    if not {"apex_database_identity", "inventory_reset_runs", "inventory_reset_backups"}.issubset(tables):
        raise RuntimeError("Healthcare reset evidence or workspace identity schema is missing.")
    identity = connection.execute(sa.text(
        "SELECT workspace, instance_id FROM public.apex_database_identity WHERE id=1"
    )).one_or_none()
    if not identity or identity.workspace != "healthcare" or identity.instance_id is None:
        raise RuntimeError("Backup-optional reset migration is limited to identified Sierra Healthcare.")
    columns = {entry["name"]: entry for entry in inspector.get_columns("inventory_reset_runs", schema="public")}
    column = columns.get("backup_id")
    if not column or str(column["type"]).upper() != "BIGINT":
        raise RuntimeError("Missing or incompatible inventory_reset_runs.backup_id.")
    if bool(column["nullable"]) != bool(applied):
        raise RuntimeError("Unexpected backup_id nullability for the recorded revision; do not stamp or rewrite history.")
    return True


def upgrade():
    connection = op.get_bind()
    _precheck(connection, applied=False)
    op.alter_column("inventory_reset_runs", "backup_id", existing_type=sa.BigInteger(),
                    existing_nullable=False, nullable=True, schema="public")
    _precheck(connection, applied=True)


def downgrade():
    raise RuntimeError("0198 is forward-only. Do not invalidate legitimate backup-optional reset audit rows.")
