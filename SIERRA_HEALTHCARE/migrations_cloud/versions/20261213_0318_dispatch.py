"""0318 signed dispatch request fulfillment display, Healthcare-owned projection."""
from alembic import op

revision = '20261213_0318_dispatch'
down_revision = '20261213_0311_workflow'
branch_labels = depends_on = None

def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    op.execute("ALTER TABLE customer_factory_delivery_request ADD COLUMN fulfilled_qty BIGINT NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE customer_factory_delivery_request ADD CONSTRAINT ck_customer_factory_delivery_fulfilled_0318 CHECK(fulfilled_qty>=0 AND fulfilled_qty<=qty)")

def downgrade():
    raise RuntimeError('Preserve signed fulfillment history with a reviewed forward repair.')
