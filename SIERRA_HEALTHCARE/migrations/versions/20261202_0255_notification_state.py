"""Indexed existing Notification action state; no queue or business copies."""
revision = '20261202_0255_notice_state'
down_revision = '20261202_0254_ship_invoice'
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade():
    for name, kind in (
        ('action_identity', sa.String(180)), ('action_provider', sa.String(100)),
        ('action_unit_id', sa.BigInteger()), ('action_parent_id', sa.BigInteger()),
        ('action_updated_at', sa.DateTime(timezone=True)), ('action_resolved_at', sa.DateTime(timezone=True)),
    ):
        op.add_column('notifications', sa.Column(name, kind, nullable=True))
    op.add_column('notifications', sa.Column('action_pending', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('users', sa.Column('notification_actions_cursor', postgresql.JSONB(), nullable=True))
    op.add_column('users', sa.Column('notification_actions_reconciled_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('uq_notifications_action_identity', 'notifications', ['recipient_user_id', 'action_identity'], unique=True, postgresql_where=sa.text('action_identity IS NOT NULL'))
    op.create_index('ix_notifications_pending_recipient', 'notifications', ['recipient_user_id', 'action_provider', 'id'], postgresql_where=sa.text('action_pending = true'))
    op.create_index('ix_notifications_pending_source', 'notifications', ['action_provider', 'action_parent_id'], postgresql_where=sa.text('action_pending = true'))


def downgrade():
    raise RuntimeError('Notification history and resolution state are retained; use the previous compatible application without dropping stored history.')
