"""Independent coordinator routes and outcomes. Existing booking ownership stays intact."""
from alembic import op
import sqlalchemy as sa

revision = '20261230_0391_asn'
down_revision = '20261229_0387_returns'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('delivery_asn_tasks',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False),
        sa.Column('request_id', sa.BigInteger(), sa.ForeignKey('delivery_requests.id'), nullable=False),
        sa.Column('cycle', sa.BigInteger(), nullable=False),
        sa.Column('source', sa.String(16), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('answered_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('responder_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.UniqueConstraint('request_id', 'cycle', name='uq_drq_asn_cycle'),
    )
    op.create_index('ix_drq_asn_pending', 'delivery_asn_tasks', ['answered_at', 'id'], unique=False)
    op.create_table('delivery_asn_results',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False),
        sa.Column('task_id', sa.BigInteger(), sa.ForeignKey('delivery_asn_tasks.id'), nullable=False),
        sa.Column('line_id', sa.BigInteger(), sa.ForeignKey('delivery_request_lines.id'), nullable=False),
        sa.Column('action', sa.String(16), nullable=False),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('requested_qty', sa.BigInteger(), nullable=False),
        sa.Column('booking_id', sa.BigInteger(), sa.ForeignKey('operations_bookings.id'), nullable=True),
        sa.Column('asn_id', sa.BigInteger(), sa.ForeignKey('asn_booking_headers.id'), nullable=True),
        sa.Column('booked_qty', sa.BigInteger(), nullable=True),
        sa.Column('direct_request_id', sa.BigInteger(), sa.ForeignKey('delivery_requests.id'), nullable=True),
        sa.UniqueConstraint('task_id', 'line_id', name='uq_drq_asn_outcome'),
    )
    op.create_index('ix_drq_asn_result_booking', 'delivery_asn_results', ['booking_id'], unique=False)
    op.create_index('ix_drq_asn_result_asn', 'delivery_asn_results', ['asn_id'], unique=False)
    op.create_index('ix_drq_asn_result_line', 'delivery_asn_results', ['line_id'], unique=False)
    op.create_index('uq_drq_asn_direct', 'delivery_asn_results', ['direct_request_id'], unique=True)


def downgrade():
    raise RuntimeError('Retain ASN decisions and direct delivery history on rollback.')
