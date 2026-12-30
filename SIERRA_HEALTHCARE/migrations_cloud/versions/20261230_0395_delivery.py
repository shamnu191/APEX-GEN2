"""Immutable delivery evidence and one Warehouse reply per request cycle."""
from alembic import op
import sqlalchemy as sa

revision = '20261230_0395_delivery'
down_revision = '20261230_0394_task_files'
branch_labels = depends_on = None


def upgrade():
    op.create_table('delivery_note_proofs',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('note_id', sa.BigInteger(), sa.ForeignKey('delivery_notes.id'), nullable=False),
        sa.Column('file_id', sa.BigInteger(), sa.ForeignKey('apex_doc_files.id'), nullable=False),
        sa.UniqueConstraint('file_id'))
    op.create_index('ix_note_proof_history', 'delivery_note_proofs', ['note_id', 'id'])
    op.create_table('warehouse_delivery_confirmations',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('request_id', sa.BigInteger(), sa.ForeignKey('delivery_requests.id'), nullable=False),
        sa.Column('workflow_cycle', sa.BigInteger(), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('invoice_number', sa.Text(), nullable=True),
        sa.Column('delivery_date', sa.Date(), nullable=True),
        sa.Column('remarks', sa.Text(), nullable=True),
        sa.UniqueConstraint('request_id', 'workflow_cycle'))


def downgrade():
    raise RuntimeError('Keep evidence and confirmation history on code rollback.')
