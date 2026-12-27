"""Append-only warehouse batch lineage. Existing batch rows need no rewrite."""
from alembic import op
import sqlalchemy as sa

revision = '20261227_0380_batches'
down_revision = '20261226_0378_checks'
branch_labels = depends_on = None


def upgrade():
    op.create_table('incoming_batch_revisions',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('batch_id', sa.BigInteger(), sa.ForeignKey('incoming_shipment_batches.id'), nullable=False),
        sa.Column('parent_id', sa.BigInteger(), sa.ForeignKey('incoming_shipment_batches.id'), nullable=False),
        sa.Column('root_id', sa.BigInteger(), sa.ForeignKey('incoming_shipment_batches.id'), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('corrected_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_incoming_batch_revisions_batch', 'incoming_batch_revisions', ['batch_id','id'])


def downgrade():
    raise RuntimeError('Retain warehouse correction history during code rollback.')
