"""phase 3 inventory receipts

Revision ID: 20260907_0004
Revises: 20260907_0003
Create Date: 2026-09-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260907_0004"
down_revision: Union[str, Sequence[str], None] = "20260907_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inventory_receipts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("inventory_ref", sa.String(length=32), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("batch", sa.String(length=128), nullable=False),
        sa.Column("received_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("mfg_date", sa.Date(), nullable=False),
        sa.Column("exp_date", sa.Date(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("received_qty > 0", name="ck_inventory_receipts_qty_positive"),
        sa.CheckConstraint("exp_date > mfg_date", name="ck_inventory_receipts_dates"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("inventory_ref", name="uq_inventory_receipts_ref"),
    )
    op.create_index("ix_inventory_receipts_created_id", "inventory_receipts", ["created_at", "id"], unique=False)
    op.create_index("ix_inventory_receipts_item_id", "inventory_receipts", ["item_id"], unique=False)
    op.create_index("ix_inventory_receipts_location_id", "inventory_receipts", ["location_id"], unique=False)
    op.create_index("ix_inventory_receipts_batch", "inventory_receipts", ["batch"], unique=False)
    op.create_index("ix_inventory_receipts_item_created", "inventory_receipts", ["item_id", "created_at"], unique=False)
    op.create_index("ix_inventory_receipts_location_created", "inventory_receipts", ["location_id", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_inventory_receipts_location_created", table_name="inventory_receipts")
    op.drop_index("ix_inventory_receipts_item_created", table_name="inventory_receipts")
    op.drop_index("ix_inventory_receipts_batch", table_name="inventory_receipts")
    op.drop_index("ix_inventory_receipts_location_id", table_name="inventory_receipts")
    op.drop_index("ix_inventory_receipts_item_id", table_name="inventory_receipts")
    op.drop_index("ix_inventory_receipts_created_id", table_name="inventory_receipts")
    op.drop_table("inventory_receipts")
