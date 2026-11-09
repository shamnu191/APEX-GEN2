"""Pin the approved Healthcare integration identity in Life."""
from alembic import op
import sqlalchemy as sa
revision='life_0004_peer'
down_revision='life_0003_receipt_ack'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('intercompany_peers',sa.Column('workspace',sa.String(16),primary_key=True),
        sa.Column('instance_id',sa.String(36),nullable=False,unique=True),sa.Column('paired_at',sa.DateTime(timezone=True),nullable=False))

def downgrade():raise RuntimeError('Peer identity cannot be removed by an automatic downgrade.')
