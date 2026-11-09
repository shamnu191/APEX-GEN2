"""Add Operations ASN / Booked Qty transaction history.

Revision ID: 20260913_0045
Revises: 20260913_0044
Create Date: 2026-09-13

Bookings are normalized transactions linked to one exact Operations entry and
Item Master record. Inventory movement remains in the existing Transfer Out
engine and is linked through transfer_out_id/source_record_id.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260913_0045"
down_revision: Union[str, Sequence[str], None] = "20260913_0044"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "operations_bookings",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("booking_ref", sa.String(length=32), nullable=False),
        sa.Column("operations_entry_id", sa.BigInteger(), sa.ForeignKey("operations_order_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("booked_qty", sa.BigInteger(), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="AWAITING_DELIVERY"),
        sa.Column("transfer_out_id", sa.BigInteger(), sa.ForeignKey("transfer_outs.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("cancelled_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.Column("delivered_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("booking_ref", name="uq_operations_bookings_ref"),
        sa.UniqueConstraint("transfer_out_id", name="uq_operations_bookings_transfer_out"),
        sa.CheckConstraint("booked_qty > 0", name="ck_operations_bookings_qty_positive"),
        sa.CheckConstraint("status IN ('AWAITING_DELIVERY','DELIVERED','CANCELLED')", name="ck_operations_bookings_status"),
    )
    op.create_index("ix_operations_bookings_entry_status", "operations_bookings", ["operations_entry_id", "status"])
    op.create_index("ix_operations_bookings_item", "operations_bookings", ["item_id"])
    op.create_index("ix_operations_bookings_status_created", "operations_bookings", ["status", "created_at", "id"])
    op.create_index("ix_operations_bookings_created_id", "operations_bookings", ["created_at", "id"])

    # The business rule is now explicit. Preserve existing stored Booked/Delivered/
    # On Hold values and normalize Remaining to their canonical relationship.
    op.execute(
        """
        UPDATE operations_order_lines
        SET remaining = GREATEST(
            0,
            COALESCE(quantity, 0) - COALESCE(on_hold, 0) - COALESCE(booked, 0) - COALESCE(delivered, 0)
        )
        WHERE quantity IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_operations_bookings_created_id", table_name="operations_bookings")
    op.drop_index("ix_operations_bookings_status_created", table_name="operations_bookings")
    op.drop_index("ix_operations_bookings_item", table_name="operations_bookings")
    op.drop_index("ix_operations_bookings_entry_status", table_name="operations_bookings")
    op.drop_table("operations_bookings")
