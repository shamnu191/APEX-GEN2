"""phase 6 stock master transfer out

Revision ID: 20260909_0017
Revises: 20260908_0016
Create Date: 2026-09-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260909_0017"
down_revision: Union[str, Sequence[str], None] = "20260908_0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "transfer_outs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("transfer_ref", sa.String(length=32), nullable=False),
        sa.Column("source_type", sa.String(length=32), server_default="Manual", nullable=False),
        sa.Column("source_record_id", sa.BigInteger(), nullable=True),
        sa.Column("destination_type", sa.String(length=32), nullable=False),
        sa.Column("destination_name", sa.String(length=255), nullable=False),
        sa.Column("external_reference", sa.String(length=255), nullable=True),
        sa.Column("transfer_date", sa.Date(), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="Confirmed", nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_by", sa.BigInteger(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("source_type IN ('Manual','Invoice','Internal Transfer','Return','Other')", name="ck_transfer_outs_source_type"),
        sa.CheckConstraint("destination_type IN ('Customer','Hospital','Branch','Other Warehouse','Other')", name="ck_transfer_outs_destination_type"),
        sa.CheckConstraint("status IN ('Confirmed')", name="ck_transfer_outs_status"),
        sa.CheckConstraint("btrim(destination_name) <> ''", name="ck_transfer_outs_destination_name_not_blank"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["confirmed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("transfer_ref", name="uq_transfer_outs_ref"),
    )
    op.create_index("ix_transfer_outs_transfer_date", "transfer_outs", ["transfer_date"], unique=False)
    op.create_index("ix_transfer_outs_created_id", "transfer_outs", ["created_at", "id"], unique=False)
    op.create_index("ix_transfer_outs_destination_name", "transfer_outs", ["destination_name"], unique=False)
    op.create_index("ix_transfer_outs_source", "transfer_outs", ["source_type", "source_record_id"], unique=False)

    op.create_table(
        "transfer_out_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("transfer_out_id", sa.BigInteger(), nullable=False),
        sa.Column("inventory_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("inventory_receipt_location_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("batch", sa.String(length=128), nullable=False),
        sa.Column("mfg_date", sa.Date(), nullable=False),
        sa.Column("exp_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_transfer_out_lines_qty_positive"),
        sa.ForeignKeyConstraint(["transfer_out_id"], ["transfer_outs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inventory_receipt_id"], ["inventory_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inventory_receipt_location_id"], ["inventory_receipt_locations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("transfer_out_id", "inventory_receipt_location_id", name="uq_transfer_out_lines_source_once"),
    )
    op.create_index("ix_transfer_out_lines_transfer_out_id", "transfer_out_lines", ["transfer_out_id"], unique=False)
    op.create_index("ix_transfer_out_lines_inventory_id", "transfer_out_lines", ["inventory_receipt_id"], unique=False)
    op.create_index("ix_transfer_out_lines_allocation_id", "transfer_out_lines", ["inventory_receipt_location_id"], unique=False)
    op.create_index("ix_transfer_out_lines_item_id", "transfer_out_lines", ["item_id"], unique=False)
    op.create_index("ix_transfer_out_lines_location_id", "transfer_out_lines", ["location_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_transfer_out_lines_location_id", table_name="transfer_out_lines")
    op.drop_index("ix_transfer_out_lines_item_id", table_name="transfer_out_lines")
    op.drop_index("ix_transfer_out_lines_allocation_id", table_name="transfer_out_lines")
    op.drop_index("ix_transfer_out_lines_inventory_id", table_name="transfer_out_lines")
    op.drop_index("ix_transfer_out_lines_transfer_out_id", table_name="transfer_out_lines")
    op.drop_table("transfer_out_lines")
    op.drop_index("ix_transfer_outs_source", table_name="transfer_outs")
    op.drop_index("ix_transfer_outs_destination_name", table_name="transfer_outs")
    op.drop_index("ix_transfer_outs_created_id", table_name="transfer_outs")
    op.drop_index("ix_transfer_outs_transfer_date", table_name="transfer_outs")
    op.drop_table("transfer_outs")
