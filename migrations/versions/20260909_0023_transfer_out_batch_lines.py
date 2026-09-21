"""transfer out logical batch lines

Revision ID: 20260909_0023
Revises: 20260909_0022
Create Date: 2026-09-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260909_0023"
down_revision: Union[str, Sequence[str], None] = "20260909_0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "transfer_out_batch_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("transfer_out_id", sa.BigInteger(), nullable=False),
        sa.Column("inventory_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("batch", sa.String(length=128), nullable=False),
        sa.Column("mfg_date", sa.Date(), nullable=False),
        sa.Column("exp_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["transfer_out_id"], ["transfer_outs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inventory_receipt_id"], ["inventory_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("transfer_out_id", "inventory_receipt_id", name="uq_transfer_out_batch_lines_transfer_inventory"),
    )
    op.create_index("ix_transfer_out_batch_lines_transfer_id", "transfer_out_batch_lines", ["transfer_out_id"])
    op.create_index("ix_transfer_out_batch_lines_inventory_id", "transfer_out_batch_lines", ["inventory_receipt_id"])
    op.create_index("ix_transfer_out_batch_lines_item_id", "transfer_out_batch_lines", ["item_id"])

    # Preserve historical TROs. Existing exact source rows are grouped
    # deterministically by their already-relational Inventory receipt/batch root.
    op.execute(
        "INSERT INTO transfer_out_batch_lines "
        "(transfer_out_id,inventory_receipt_id,item_id,batch,mfg_date,exp_date,created_at) "
        "SELECT transfer_out_id,inventory_receipt_id,item_id,batch,MIN(mfg_date),MIN(exp_date),MIN(created_at) "
        "FROM transfer_out_lines "
        "GROUP BY transfer_out_id,inventory_receipt_id,item_id,batch"
    )

    op.add_column("transfer_out_lines", sa.Column("batch_line_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_transfer_out_lines_batch_line_id",
        "transfer_out_lines",
        "transfer_out_batch_lines",
        ["batch_line_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_transfer_out_lines_batch_line_id", "transfer_out_lines", ["batch_line_id"])
    op.execute(
        "UPDATE transfer_out_lines src SET batch_line_id=bl.id "
        "FROM transfer_out_batch_lines bl "
        "WHERE bl.transfer_out_id=src.transfer_out_id "
        "AND bl.inventory_receipt_id=src.inventory_receipt_id"
    )
    op.alter_column("transfer_out_lines", "batch_line_id", existing_type=sa.BigInteger(), nullable=False)


def downgrade() -> None:
    op.drop_index("ix_transfer_out_lines_batch_line_id", table_name="transfer_out_lines")
    op.drop_constraint("fk_transfer_out_lines_batch_line_id", "transfer_out_lines", type_="foreignkey")
    op.drop_column("transfer_out_lines", "batch_line_id")
    op.drop_index("ix_transfer_out_batch_lines_item_id", table_name="transfer_out_batch_lines")
    op.drop_index("ix_transfer_out_batch_lines_inventory_id", table_name="transfer_out_batch_lines")
    op.drop_index("ix_transfer_out_batch_lines_transfer_id", table_name="transfer_out_batch_lines")
    op.drop_table("transfer_out_batch_lines")
