"""Healthcare-only, non-reserving Auto Allocation drafts and committed snapshots."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261111_0159_auto_allocation'
down_revision = '20261111_0157_po_notices'
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    owner = connection.execute(sa.text("SELECT workspace FROM apex_database_identity WHERE id=1")).scalar_one_or_none()
    if owner != 'healthcare':
        raise RuntimeError('Auto Allocation belongs only to the Healthcare business database.')
    op.create_table('auto_allocation_drafts',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('draft_ref', sa.String(32), nullable=False),
        sa.Column('submission_key', sa.String(36), nullable=False),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('status', sa.String(16), server_default='DRAFT', nullable=False),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False),
        sa.Column('filter_context', postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('submission_digest', sa.String(64)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('booked_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('draft_ref', name='uq_auto_allocation_drafts_ref'),
        sa.UniqueConstraint('submission_key', name='uq_auto_allocation_drafts_submission'),
        sa.CheckConstraint("status IN ('DRAFT','BOOKED','DELETED')", name='ck_auto_allocation_draft_status'),
        sa.CheckConstraint('version > 0', name='ck_auto_allocation_draft_version'))
    op.create_index('ix_auto_allocation_drafts_owner_status_updated', 'auto_allocation_drafts', ['created_by','status','updated_at','id'])
    op.create_table('auto_allocation_draft_lines',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('draft_id', sa.BigInteger(), sa.ForeignKey('auto_allocation_drafts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('operations_entry_id', sa.BigInteger(), sa.ForeignKey('operations_order_lines.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('proposed_qty', sa.BigInteger(), nullable=False),
        sa.Column('booking_reference', sa.String(32)),
        sa.Column('delivery_date', sa.Date()),
        sa.Column('validation_state', sa.String(64), nullable=False),
        sa.Column('snapshot', postgresql.JSONB(), nullable=False),
        sa.Column('booking_id', sa.BigInteger(), sa.ForeignKey('operations_bookings.id', ondelete='RESTRICT')),
        sa.UniqueConstraint('draft_id','operations_entry_id',name='uq_auto_allocation_draft_line'),
        sa.CheckConstraint('proposed_qty >= 0',name='ck_auto_allocation_draft_qty'))
    op.create_index('ix_auto_allocation_draft_lines_draft','auto_allocation_draft_lines',['draft_id','id'])
    op.create_table('auto_allocation_draft_batches',
        sa.Column('id',sa.BigInteger(),sa.Identity(),primary_key=True),
        sa.Column('draft_line_id',sa.BigInteger(),sa.ForeignKey('auto_allocation_draft_lines.id',ondelete='CASCADE'),nullable=False),
        sa.Column('inventory_allocation_id',sa.BigInteger(),sa.ForeignKey('inventory_receipt_locations.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('inventory_receipt_id',sa.BigInteger(),sa.ForeignKey('inventory_receipts.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('proposed_qty',sa.BigInteger(),nullable=False),
        sa.UniqueConstraint('draft_line_id','inventory_allocation_id',name='uq_auto_allocation_draft_batch_source'),
        sa.CheckConstraint('proposed_qty > 0',name='ck_auto_allocation_draft_batch_qty'))
    op.create_index('ix_auto_allocation_draft_batches_line','auto_allocation_draft_batches',['draft_line_id','id'])


def downgrade():
    raise RuntimeError('Forward-only: use a reviewed backup/rollback procedure; never delete allocation and booking history automatically.')
