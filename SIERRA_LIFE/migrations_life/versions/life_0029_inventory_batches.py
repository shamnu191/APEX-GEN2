"""Index exact item/batch/date expansion without scanning unrelated stock."""
from alembic import op
import sqlalchemy as sa

revision = 'life_0029_inventory_batches'
down_revision = 'life_0028_dispatch_requests'
branch_labels = None
depends_on = None


def upgrade():
    # The same database's canonical receipt identity; no stock rows are changed.
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_inventory_receipts_batch_identity "
                       "ON inventory_receipts (item_id, batch, mfg_date, exp_date, id)"))


def downgrade():
    op.drop_index('ix_inventory_receipts_batch_identity', table_name='inventory_receipts')
