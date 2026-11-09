"""Transfer Out Replacement Delivery metadata.

Revision ID: 20260910_0030
Revises: 20260910_0029

Safe additive Transfer Out extension only:
- Existing TRO rows remain Normal via replacement_mode=false.
- Actual stock deductions remain in existing transfer_out_lines/batch lines.
- Original PO reference quantities are normalized child rows and never stock movements.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260910_0030"
down_revision: Union[str, Sequence[str], None] = "20260910_0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "transfer_outs",
        sa.Column("replacement_mode", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_transfer_outs_replacement_created", "transfer_outs", ["replacement_mode", "created_at", "id"])

    op.create_table(
        "transfer_out_replacement_original_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("transfer_out_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("reference_qty", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("reference_qty > 0", name="ck_tro_replacement_original_qty_positive"),
        sa.ForeignKeyConstraint(["transfer_out_id"], ["transfer_outs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_line_id"], ["purchase_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("transfer_out_id", "purchase_order_line_id", name="uq_tro_replacement_original_po_line"),
    )
    op.create_index("ix_tro_replacement_original_transfer", "transfer_out_replacement_original_lines", ["transfer_out_id", "id"])
    op.create_index("ix_tro_replacement_original_po_line", "transfer_out_replacement_original_lines", ["purchase_order_line_id"])
    op.create_index("ix_tro_replacement_original_po", "transfer_out_replacement_original_lines", ["purchase_order_id"])
    op.create_index("ix_tro_replacement_original_item", "transfer_out_replacement_original_lines", ["item_id"])


def downgrade() -> None:
    op.drop_index("ix_tro_replacement_original_item", table_name="transfer_out_replacement_original_lines")
    op.drop_index("ix_tro_replacement_original_po", table_name="transfer_out_replacement_original_lines")
    op.drop_index("ix_tro_replacement_original_po_line", table_name="transfer_out_replacement_original_lines")
    op.drop_index("ix_tro_replacement_original_transfer", table_name="transfer_out_replacement_original_lines")
    op.drop_table("transfer_out_replacement_original_lines")
    op.drop_index("ix_transfer_outs_replacement_created", table_name="transfer_outs")
    op.drop_column("transfer_outs", "replacement_mode")
