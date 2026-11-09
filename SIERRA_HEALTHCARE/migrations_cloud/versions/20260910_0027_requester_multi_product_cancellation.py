"""Requester multi-product cancellation request lines.

Revision ID: 20260910_0027
Revises: 20260910_0026

Adds only a normalized child-line table under the existing PCR header. Existing
single-line PCR/PCA rows remain unchanged and readable.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260910_0027"
down_revision: Union[str, Sequence[str], None] = "20260910_0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "purchase_order_cancellation_request_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("cancellation_request_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("requested_qty", sa.BigInteger(), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("requested_qty > 0", name="ck_po_cancel_request_lines_qty_positive"),
        sa.CheckConstraint("btrim(remarks) <> ''", name="ck_po_cancel_request_lines_remarks_not_blank"),
        sa.ForeignKeyConstraint(["cancellation_request_id"], ["purchase_order_cancellation_requests.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["purchase_order_line_id"], ["purchase_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cancellation_request_id", "purchase_order_line_id", name="uq_po_cancel_request_line"),
    )
    op.create_index("ix_po_cancel_request_lines_request", "purchase_order_cancellation_request_lines", ["cancellation_request_id"])
    op.create_index("ix_po_cancel_request_lines_po_line", "purchase_order_cancellation_request_lines", ["purchase_order_line_id"])
    op.create_index("ix_po_cancel_request_lines_item", "purchase_order_cancellation_request_lines", ["item_id"])


def downgrade() -> None:
    op.drop_index("ix_po_cancel_request_lines_item", table_name="purchase_order_cancellation_request_lines")
    op.drop_index("ix_po_cancel_request_lines_po_line", table_name="purchase_order_cancellation_request_lines")
    op.drop_index("ix_po_cancel_request_lines_request", table_name="purchase_order_cancellation_request_lines")
    op.drop_table("purchase_order_cancellation_request_lines")
