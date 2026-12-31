"""One independent document owner per damage image, proof or destruction form."""
from alembic import op
import sqlalchemy as sa

revision = '20261231_0398_proofs'
down_revision = '20261231_0398_shelf'
branch_labels = depends_on = None


def upgrade():
    op.create_table('shelf_proofs',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('item_id', sa.BigInteger(), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('receipt_id', sa.BigInteger(), sa.ForeignKey('inventory_receipts.id'), nullable=False),
        sa.Column('record_id', sa.BigInteger(), sa.ForeignKey('damage_shelf_records.id')),
        sa.Column('event_id', sa.BigInteger(), sa.ForeignKey('damage_shelf_events.id')),
        sa.Column('operation', sa.Text(), nullable=False),
        sa.Column('field', sa.Text(), nullable=False),
        sa.Column('fingerprint', sa.Text(), nullable=False),
        sa.Column('ticket', sa.Text(), nullable=False),
        sa.UniqueConstraint('actor_id', 'operation', 'ticket', name='uq_shelf_proof_ticket'))
    op.create_index('ix_shelf_proof_record', 'shelf_proofs', ['record_id','event_id','id'])
    op.create_table('shelf_proof_files',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('proof_id', sa.BigInteger(), sa.ForeignKey('shelf_proofs.id'), nullable=False),
        sa.Column('file_id', sa.BigInteger(), sa.ForeignKey('apex_doc_files.id'), nullable=False),
        sa.UniqueConstraint('file_id', name='uq_shelf_proof_file'))
    op.create_index('ix_shelf_proof_files', 'shelf_proof_files', ['proof_id','file_id'])


def downgrade():
    raise RuntimeError('Retain damage and destruction evidence during rollback.')
