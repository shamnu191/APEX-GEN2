"""Atomic outbox notifications, due work index and optional Home launcher pins."""
revision = 'life_0047_sync'
down_revision = 'life_0046_stock'
branch_labels = depends_on = None


def upgrade():
    from apex_runtime import signal_schema_0330
    signal_schema_0330.upgrade('life')


def downgrade():
    raise RuntimeError('Retain saved launcher pins. Use a reviewed forward migration.')
