"""Healthcare Sales PO creation events and expiring per-user notifications."""
from alembic import op
import sqlalchemy as sa

revision = '20261111_0157_po_notices'
down_revision = '20261107_0151_federation'
branch_labels = None
depends_on = None


def upgrade():
    # This descendant belongs only to Healthcare's independent history.
    connection = op.get_bind()
    owner = connection.execute(sa.text("SELECT workspace FROM apex_database_identity WHERE id=1")).scalar_one_or_none()
    if owner != 'healthcare':
        raise RuntimeError('Sales PO notifications require the Healthcare database identity.')
    op.add_column('notifications', sa.Column('operations_order_id', sa.BigInteger(), nullable=True))
    op.add_column('notifications', sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key('fk_notifications_operations_order', 'notifications', 'operations_orders', ['operations_order_id'], ['id'], ondelete='CASCADE')
    op.create_check_constraint('ck_notifications_sales_po_reference', 'notifications', "target_action <> 'SALES_PO_NEW' OR (source_type = 'OPERATIONS' AND operations_order_id IS NOT NULL AND source_id = operations_order_id AND expires_at IS NOT NULL)")
    op.create_index('ix_notifications_new_po_active', 'notifications', ['recipient_user_id', 'expires_at', 'created_at', 'id'], postgresql_where=sa.text("target_action = 'SALES_PO_NEW' AND is_read = false"))
    op.create_table('notification_sales_po_events',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('operations_order_id', sa.BigInteger(), sa.ForeignKey('operations_orders.id', ondelete='CASCADE'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('operations_order_id', name='uq_notification_sales_po_events_order'),
        sa.CheckConstraint('expires_at > created_at', name='ck_notification_sales_po_events_expiry'))
    op.create_index('ix_notification_sales_po_events_pending', 'notification_sales_po_events', ['created_at', 'id'], postgresql_where=sa.text('delivered_at IS NULL'))


def downgrade():
    raise RuntimeError('Use a reviewed rollback; do not delete committed notification/view history automatically.')
