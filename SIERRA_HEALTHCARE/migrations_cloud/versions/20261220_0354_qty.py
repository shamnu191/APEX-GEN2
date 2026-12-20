"""Retain requester decisions for non-exact PO booking corrections."""
from alembic import op
import sqlalchemy as sa

revision = '20261220_0354_qty'
down_revision = '20261219_0348_delivery'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('booking_quantity_reviews',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('booking_id', sa.BigInteger(), sa.ForeignKey('operations_bookings.id'), nullable=False),
        sa.Column('request_id', sa.BigInteger(), sa.ForeignKey('delivery_requests.id'), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('decided_by', sa.BigInteger(), sa.ForeignKey('users.id')),
        sa.Column('before_qty', sa.BigInteger(), nullable=False),
        sa.Column('after_qty', sa.BigInteger(), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(12), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('decided_at', sa.DateTime(timezone=True)),
        sa.Column('pending_booking_id', sa.BigInteger(), sa.ForeignKey('operations_bookings.id')),
        sa.UniqueConstraint('pending_booking_id',name='uq_booking_qty_pending'))
    op.create_index('ix_booking_qty_request', 'booking_quantity_reviews', ['request_id', 'status'])


def downgrade():
    raise RuntimeError('Roll back the web release and retain the compatible expansion.')
