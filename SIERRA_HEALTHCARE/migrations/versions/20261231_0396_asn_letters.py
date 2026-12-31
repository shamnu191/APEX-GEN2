"""Number coordinator proposal downloads without creating bookings or stock claims."""
from alembic import op
import sqlalchemy as sa

revision = '20261231_0396_asn_letters'
down_revision = '20261230_0395_delivery'
branch_labels = depends_on = None


def upgrade():
    op.create_table('delivery_asn_draft_letters',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('task_id', sa.BigInteger(), sa.ForeignKey('delivery_asn_tasks.id'), nullable=False),
        sa.Column('line_id', sa.BigInteger(), sa.ForeignKey('delivery_request_lines.id'), nullable=False),
        sa.Column('entry_id', sa.BigInteger(), sa.ForeignKey('operations_order_lines.id'), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('selection_key', sa.String(64), nullable=False),
        sa.Column('evidence', sa.Text(), nullable=False),
        sa.Column('reference', sa.String(64), nullable=False),
        sa.UniqueConstraint('reference'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('task_id','line_id','selection_key',name='uq_asn_letter_selection'))


def downgrade():
    raise RuntimeError('Keep previously issued GL references and evidence during code rollback.')
