"""Add immutable line and lot evidence for newly answered coordinator cycles."""
from alembic import op
import sqlalchemy as sa

revision = '20261231_0397_asn_evidence'
down_revision = '20261231_0396_asn_letters'
branch_labels = depends_on = None


def upgrade():
    op.create_table('delivery_asn_response_evidence',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('task_id', sa.BigInteger(), sa.ForeignKey('delivery_asn_tasks.id'), nullable=False),
        sa.Column('line_id', sa.BigInteger(), sa.ForeignKey('delivery_request_lines.id'), nullable=False),
        sa.Column('result_id', sa.BigInteger(), sa.ForeignKey('delivery_asn_results.id')),
        sa.Column('entry_id', sa.BigInteger(), sa.ForeignKey('operations_order_lines.id'), nullable=False),
        sa.Column('item_id', sa.BigInteger(), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('po_number', sa.Text(), nullable=False),
        sa.Column('po_line', sa.Text(), nullable=False),
        sa.Column('requested_qty', sa.BigInteger(), nullable=False),
        sa.Column('source_line_id', sa.BigInteger(), sa.ForeignKey('operations_batch_allocation_lines.id')),
        sa.Column('receipt_id', sa.BigInteger(), sa.ForeignKey('inventory_receipts.id')),
        sa.Column('position_id', sa.BigInteger(), sa.ForeignKey('inventory_receipt_locations.id')),
        sa.Column('location_id', sa.BigInteger(), sa.ForeignKey('locations.id')),
        sa.Column('allocated_qty', sa.BigInteger()),
        sa.Column('batch', sa.String(128)),
        sa.Column('mfg_date', sa.Date()),
        sa.Column('exp_date', sa.Date()),
        sa.Column('letter_id', sa.BigInteger(), sa.ForeignKey('delivery_asn_draft_letters.id')),
        sa.UniqueConstraint('task_id','line_id','source_line_id',name='uq_asn_evidence_task_line_source'),

    )


def downgrade():
    raise RuntimeError('Keep historical response evidence during code rollback.')
