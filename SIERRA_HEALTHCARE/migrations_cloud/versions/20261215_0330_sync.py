"""Atomic outbox notifications, due work index and optional Home launcher pins."""
revision = '20261215_0330_sync'
down_revision = '20261215_0328_stock'
branch_labels = depends_on = None


def upgrade():
    from apex_runtime import signal_schema_0330
    signal_schema_0330.upgrade('healthcare')


def downgrade():
    raise RuntimeError('Retain saved launcher pins. Use a reviewed forward migration.')
