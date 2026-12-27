"""Permit depleted positions for increases. No change to ledger or proposal history."""
from alembic import op

revision = '20261227_0382_adjust_zero'
down_revision = '20261227_0380_batches'
branch_labels = depends_on = None


def upgrade():
    # Do not queue an exclusive lock behind another transaction. The online
    # coordinator retries busy windows and bounds the validation statement.
    op.execute("LOCK TABLE public.stock_adjustment_lines IN ACCESS EXCLUSIVE MODE NOWAIT")
    op.execute("""
        ALTER TABLE public.stock_adjustment_lines
        DROP CONSTRAINT stock_adjustment_lines_before_qty_check,
        ADD CONSTRAINT ck_adjustment_start_quantity
        CHECK (before_qty >= 0 AND (before_qty > 0 OR direction = 'INCREASE'))
    """)


def downgrade():
    raise RuntimeError("Keep the expanded check on application rollback. Zero-start proposals are permanent.")
