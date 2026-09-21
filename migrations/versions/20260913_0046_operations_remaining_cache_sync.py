"""Synchronize persisted Operations Remaining cache with canonical quantities.

Revision ID: 20260913_0046
Revises: 20260913_0045
Create Date: 2026-09-13

This is a data-only correction. No schema objects are added or changed. The
application treats Remaining as a synchronized cache; bookability/display are
computed from Quantity - On Hold - Booked - Delivered. This migration repairs
rows created/imported after the earlier 0045 normalization if their stored
Remaining cache is stale.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260913_0046"
down_revision: Union[str, Sequence[str], None] = "20260913_0045"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            corrected_count BIGINT;
        BEGIN
            UPDATE operations_order_lines
            SET remaining = GREATEST(
                0,
                COALESCE(quantity, 0)
                - COALESCE(on_hold, 0)
                - COALESCE(booked, 0)
                - COALESCE(delivered, 0)
            )
            WHERE remaining IS DISTINCT FROM GREATEST(
                0,
                COALESCE(quantity, 0)
                - COALESCE(on_hold, 0)
                - COALESCE(booked, 0)
                - COALESCE(delivered, 0)
            );
            GET DIAGNOSTICS corrected_count = ROW_COUNT;
            RAISE NOTICE 'Operations Remaining cache synchronized for % row(s).', corrected_count;
        END $$;
        """
    )


def downgrade() -> None:
    # Data synchronization is intentionally not reversed: restoring stale
    # Remaining cache values would violate the canonical quantity rule.
    pass
