"""phase 6 upgrade transfer out returns

Revision ID: 20260909_0020
Revises: 20260909_0019
Create Date: 2026-09-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260909_0020"
down_revision: Union[str, Sequence[str], None] = "20260909_0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A returned batch may be placed into a Location that never held this Inventory
    # root before. A zero-baseline allocation row provides the existing exact
    # Inventory/location FK anchor; current quantity is then derived from return
    # movements. Historical Warehouse Allocation quantities remain unchanged.
    op.execute("ALTER TABLE inventory_receipt_locations DROP CONSTRAINT IF EXISTS ck_inventory_receipt_locations_qty_positive")
    op.create_check_constraint(
        "ck_inventory_receipt_locations_qty_nonnegative",
        "inventory_receipt_locations",
        "quantity >= 0",
    )

    op.create_table(
        "transfer_out_returns",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("return_ref", sa.String(length=32), nullable=False),
        sa.Column("transfer_out_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="Confirmed", nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_by", sa.BigInteger(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('Confirmed')", name="ck_transfer_out_returns_status"),
        sa.CheckConstraint("btrim(reason) <> ''", name="ck_transfer_out_returns_reason_not_blank"),
        sa.ForeignKeyConstraint(["transfer_out_id"], ["transfer_outs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["confirmed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("return_ref", name="uq_transfer_out_returns_ref"),
    )
    op.create_index("ix_transfer_out_returns_transfer_out_id", "transfer_out_returns", ["transfer_out_id"], unique=False)
    op.create_index("ix_transfer_out_returns_created_id", "transfer_out_returns", ["created_at", "id"], unique=False)

    op.create_table(
        "transfer_out_return_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("return_id", sa.BigInteger(), nullable=False),
        sa.Column("transfer_out_line_id", sa.BigInteger(), nullable=False),
        sa.Column("inventory_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("return_qty", sa.BigInteger(), nullable=False),
        sa.Column("batch", sa.String(length=128), nullable=False),
        sa.Column("mfg_date", sa.Date(), nullable=False),
        sa.Column("exp_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("return_qty > 0", name="ck_transfer_out_return_lines_qty_positive"),
        sa.ForeignKeyConstraint(["return_id"], ["transfer_out_returns.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["transfer_out_line_id"], ["transfer_out_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inventory_receipt_id"], ["inventory_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("return_id", "transfer_out_line_id", name="uq_transfer_out_return_lines_source_once"),
    )
    op.create_index("ix_transfer_out_return_lines_return_id", "transfer_out_return_lines", ["return_id"], unique=False)
    op.create_index("ix_transfer_out_return_lines_transfer_line_id", "transfer_out_return_lines", ["transfer_out_line_id"], unique=False)
    op.create_index("ix_transfer_out_return_lines_inventory_id", "transfer_out_return_lines", ["inventory_receipt_id"], unique=False)
    op.create_index("ix_transfer_out_return_lines_item_id", "transfer_out_return_lines", ["item_id"], unique=False)

    op.create_table(
        "transfer_out_return_locations",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("return_line_id", sa.BigInteger(), nullable=False),
        sa.Column("inventory_receipt_location_id", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_transfer_out_return_locations_qty_positive"),
        sa.ForeignKeyConstraint(["return_line_id"], ["transfer_out_return_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inventory_receipt_location_id"], ["inventory_receipt_locations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("return_line_id", "inventory_receipt_location_id", name="uq_transfer_out_return_locations_once"),
    )
    op.create_index("ix_transfer_out_return_locations_return_line_id", "transfer_out_return_locations", ["return_line_id"], unique=False)
    op.create_index("ix_transfer_out_return_locations_allocation_id", "transfer_out_return_locations", ["inventory_receipt_location_id"], unique=False)
    op.create_index("ix_transfer_out_return_locations_location_id", "transfer_out_return_locations", ["location_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_transfer_out_return_locations_location_id", table_name="transfer_out_return_locations")
    op.drop_index("ix_transfer_out_return_locations_allocation_id", table_name="transfer_out_return_locations")
    op.drop_index("ix_transfer_out_return_locations_return_line_id", table_name="transfer_out_return_locations")
    op.drop_table("transfer_out_return_locations")

    op.drop_index("ix_transfer_out_return_lines_item_id", table_name="transfer_out_return_lines")
    op.drop_index("ix_transfer_out_return_lines_inventory_id", table_name="transfer_out_return_lines")
    op.drop_index("ix_transfer_out_return_lines_transfer_line_id", table_name="transfer_out_return_lines")
    op.drop_index("ix_transfer_out_return_lines_return_id", table_name="transfer_out_return_lines")
    op.drop_table("transfer_out_return_lines")

    op.drop_index("ix_transfer_out_returns_created_id", table_name="transfer_out_returns")
    op.drop_index("ix_transfer_out_returns_transfer_out_id", table_name="transfer_out_returns")
    op.drop_table("transfer_out_returns")

    # Before Phase 6 returns, zero-baseline allocation anchors did not exist.
    op.execute("DELETE FROM inventory_receipt_locations WHERE quantity = 0")
    op.execute("ALTER TABLE inventory_receipt_locations DROP CONSTRAINT IF EXISTS ck_inventory_receipt_locations_qty_nonnegative")
    op.create_check_constraint(
        "ck_inventory_receipt_locations_qty_positive",
        "inventory_receipt_locations",
        "quantity > 0",
    )
