"""Derived balances, scoped attention, catalog recovery and bounded operations."""
from apex_runtime import attention_0327, performance_0327, stock_projection_0327

revision = '20261215_0327_perf'
down_revision = '20261215_0326_catalog'
branch_labels = depends_on = None


def upgrade():
    performance_0327.upgrade('healthcare')
    stock_projection_0327.upgrade('healthcare')
    attention_0327.upgrade('healthcare')
    from apex_runtime import report_indexes_0327
    report_indexes_0327.upgrade('healthcare')


def downgrade():
    raise RuntimeError('Use a reviewed forward migration to retain pending work.')
