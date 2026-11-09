"""Operations ASN delivery date and normalized batch allocation hold.

Revision ID: 20260914_0047
Revises: 20260913_0046
Create Date: 2026-09-14
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260914_0047"
down_revision: Union[str, Sequence[str], None] = "20260913_0046"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("operations_bookings", sa.Column("delivery_date", sa.Date(), nullable=True))

    op.create_table(
        "operations_batch_allocations",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("allocation_ref", sa.String(length=32), nullable=False),
        sa.Column("operations_booking_id", sa.BigInteger(), nullable=False),
        sa.Column("operations_entry_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("allocated_qty", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="ACTIVE", nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("released_by", sa.BigInteger(), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("release_reason", sa.Text(), nullable=True),
        sa.Column("consumed_transfer_out_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("allocated_qty > 0", name="ck_operations_batch_allocations_qty_positive"),
        sa.CheckConstraint("status IN ('ACTIVE','RELEASED','CONSUMED')", name="ck_operations_batch_allocations_status"),
        sa.ForeignKeyConstraint(["operations_booking_id"], ["operations_bookings.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["operations_entry_id"], ["operations_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["released_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["consumed_transfer_out_id"], ["transfer_outs.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("allocation_ref", name="uq_operations_batch_allocations_ref"),
        sa.UniqueConstraint("operations_booking_id", name="uq_operations_batch_allocations_booking"),
    )
    op.create_index("ix_operations_batch_allocations_booking_status", "operations_batch_allocations", ["operations_booking_id", "status"])
    op.create_index("ix_operations_batch_allocations_entry", "operations_batch_allocations", ["operations_entry_id"])
    op.create_index("ix_operations_batch_allocations_item", "operations_batch_allocations", ["item_id"])
    op.create_index("ix_operations_batch_allocations_status_created", "operations_batch_allocations", ["status", "created_at", "id"])

    op.create_table(
        "operations_batch_allocation_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("allocation_id", sa.BigInteger(), nullable=False),
        sa.Column("inventory_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("inventory_allocation_id", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("allocated_qty", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("allocated_qty > 0", name="ck_operations_batch_allocation_lines_qty_positive"),
        sa.ForeignKeyConstraint(["allocation_id"], ["operations_batch_allocations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["inventory_receipt_id"], ["inventory_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inventory_allocation_id"], ["inventory_receipt_locations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("allocation_id", "inventory_allocation_id", name="uq_operations_batch_allocation_line_source"),
    )
    op.create_index("ix_operations_batch_allocation_lines_allocation", "operations_batch_allocation_lines", ["allocation_id"])
    op.create_index("ix_operations_batch_allocation_lines_inventory_receipt", "operations_batch_allocation_lines", ["inventory_receipt_id"])
    op.create_index("ix_operations_batch_allocation_lines_inventory_allocation", "operations_batch_allocation_lines", ["inventory_allocation_id"])
    op.create_index("ix_operations_batch_allocation_lines_location", "operations_batch_allocation_lines", ["location_id"])


def downgrade() -> None:
    op.drop_table("operations_batch_allocation_lines")
    op.drop_table("operations_batch_allocations")
    op.drop_column("operations_bookings", "delivery_date")
