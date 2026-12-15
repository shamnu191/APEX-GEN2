"""Derived balances, scoped attention, catalog recovery and bounded operations."""
from apex_runtime import attention_0327, performance_0327, stock_projection_0327

revision = 'life_0045_perf'
down_revision = 'life_0044_catalog'
branch_labels = depends_on = None


def upgrade():
    performance_0327.upgrade('life')
    stock_projection_0327.upgrade('life')
    attention_0327.upgrade('life')


def downgrade():
    raise RuntimeError('Use a reviewed forward migration to retain pending work.')
