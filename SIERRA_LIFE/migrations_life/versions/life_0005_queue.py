"""Bounded pending-delivery lookup independent of acknowledged history size."""
from alembic import op
import sqlalchemy as sa
revision='life_0005_queue'
down_revision='life_0004_peer'
branch_labels=None
depends_on=None

def upgrade():
    op.create_index('ix_intercompany_pending_delivery','intercompany_outbox',['attempts','id'],postgresql_where=sa.text('acknowledged_at IS NULL'))

def downgrade():
    op.drop_index('ix_intercompany_pending_delivery',table_name='intercompany_outbox')
