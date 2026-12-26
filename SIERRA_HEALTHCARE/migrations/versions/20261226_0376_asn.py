"""Optional invoice ASN projections, Warehouse reply history and recovery progress."""
from alembic import op
import sqlalchemy as sa

revision = '20261226_0376_asn'
down_revision = '20261225_0374_warehouse'
branch_labels = depends_on = None


def upgrade():
    op.execute("ALTER TABLE invoice_workflows ADD COLUMN asn_sources JSONB")
    op.execute("ALTER TABLE delivery_request_offers ADD COLUMN shared_asn JSONB")
    op.create_table('hc_shared_asn_replies',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('revision_id', sa.BigInteger(), sa.ForeignKey('delivery_offer_revisions.id'), nullable=False),
        sa.Column('asn_id', sa.BigInteger(), sa.ForeignKey('asn_booking_headers.id'), nullable=False),
        sa.UniqueConstraint('revision_id', name='uq_hc_shared_asn_revision'))
    op.create_index('ix_hc_shared_asn_header', 'hc_shared_asn_replies', ['asn_id'])
    op.create_table('hc_asn_recovery',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('task', sa.String(48), nullable=False),
        sa.Column('through_id', sa.BigInteger(), nullable=False),
        sa.Column('upper_id', sa.BigInteger(), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('task', name='uq_hc_asn_recovery_task'))


def downgrade():
    raise RuntimeError('Rollback the code without discarding invoice and request history.')

