"""0344 additive inventory changes."""
from alembic import op

revision = 'life_0050_remarks'
down_revision = 'life_0049_adjust'
branch_labels = depends_on = None


def precheck(connection, applied=False):
    if not applied and connection.exec_driver_sql("""
        SELECT EXISTS (SELECT FROM pg_attribute WHERE attrelid=to_regclass('public.stock_adjustment_requests') AND attname='remarks' AND NOT attisdropped)
    """).scalar():
        return ['Unexpected 0344 objects on predecessor schema. Inspect the schema before upgrading.']
    return []


def upgrade():
    op.execute("SET LOCAL lock_timeout='4s'")
    op.execute("""
ALTER TABLE stock_adjustment_requests ADD COLUMN remarks TEXT;
    """)


def downgrade():
    raise RuntimeError("Preserve business records. Use the compatible bridge and a reviewed forward migration.")
