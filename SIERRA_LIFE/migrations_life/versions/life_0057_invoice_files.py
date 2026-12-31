"""Permanent invoice attachments in Sierra Life, including original GR evidence."""
from alembic import op
import sqlalchemy as sa

revision = 'life_0057_invoice_files'
down_revision = 'life_0056_task_files'
branch_labels = depends_on = None


def upgrade():
    # Older workers can continue using the existing shared file ledger unchanged.
    op.create_table('life_invoice_files',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('invoice_id', sa.BigInteger(), sa.ForeignKey('invoices.id'), nullable=False),
        sa.Column('file_id', sa.BigInteger(), sa.ForeignKey('apex_doc_files.id'), nullable=False),
        sa.UniqueConstraint('file_id'))


def downgrade():
    raise RuntimeError('Retain invoice evidence and its history during application rollback.')
