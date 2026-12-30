"""Each task attachment owns an independent permanent document slot."""
from alembic import op
import sqlalchemy as sa

revision = '20261230_0394_task_files'
down_revision = '20261230_0392_reopen'
branch_labels = depends_on = None


def upgrade():
    op.create_table('task_attachments',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('task_id', sa.BigInteger(), sa.ForeignKey('tasks.id'), nullable=False),
        sa.Column('file_id', sa.BigInteger(), sa.ForeignKey('apex_doc_files.id'), nullable=True),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('name_key', sa.Text(), nullable=True),
        sa.UniqueConstraint('file_id'),
        sa.UniqueConstraint('task_id', 'name_key'))
    op.create_index('ix_task_attachments_history', 'task_attachments', ['task_id', 'published_at', 'id'])


def downgrade():
    raise RuntimeError('Retain task document links during application rollback.')
