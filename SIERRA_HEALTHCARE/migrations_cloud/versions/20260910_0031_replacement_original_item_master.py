"""Replacement original reference uses Item Master.

Revision ID: 20260910_0031
Revises: 20260910_0030

Safe additive/compatibility change only:
- New Replacement reference rows may point directly to Item Master.
- Legacy PO/PO-Line links remain preserved when present.
- Actual Transfer Out stock lines and Inventory formulas are unchanged.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260910_0031"
down_revision: Union[str, Sequence[str], None] = "20260910_0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "transfer_out_replacement_original_lines",
        "purchase_order_id",
        existing_type=sa.BigInteger(),
        nullable=True,
    )
    op.alter_column(
        "transfer_out_replacement_original_lines",
        "purchase_order_line_id",
        existing_type=sa.BigInteger(),
        nullable=True,
    )


def downgrade() -> None:
    # Rows created from Item Master without a PO cannot be represented by the
    # older schema, so remove only those reference-only rows during downgrade.
    op.execute(
        "DELETE FROM transfer_out_replacement_original_lines "
        "WHERE purchase_order_id IS NULL OR purchase_order_line_id IS NULL"
    )
    op.alter_column(
        "transfer_out_replacement_original_lines",
        "purchase_order_line_id",
        existing_type=sa.BigInteger(),
        nullable=False,
    )
    op.alter_column(
        "transfer_out_replacement_original_lines",
        "purchase_order_id",
        existing_type=sa.BigInteger(),
        nullable=False,
    )
