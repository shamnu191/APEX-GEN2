"""operations order tracking normalized parent and line data

Revision ID: 20260913_0043
Revises: 20260913_0042
Create Date: 2026-09-13
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260913_0043"
down_revision: Union[str, Sequence[str], None] = "20260913_0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "operations_orders",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("operations_ref", sa.String(length=32), nullable=False),
        sa.Column("external_po_number", sa.String(length=120), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("operations_ref", name="uq_operations_orders_ref"),
        sa.UniqueConstraint("external_po_number", name="uq_operations_orders_external_po"),
    )
    op.create_index("ix_operations_orders_created_id", "operations_orders", ["created_at", "id"])

    op.create_table(
        "operations_order_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("operations_order_id", sa.BigInteger(), nullable=False),
        sa.Column("line_number", sa.String(length=80), nullable=False),
        sa.Column("item_code", sa.String(length=160), nullable=True),
        sa.Column("product_description", sa.String(length=500), nullable=True),
        sa.Column("item_type", sa.String(length=120), nullable=True),
        sa.Column("area", sa.String(length=180), nullable=True),
        sa.Column("type", sa.String(length=180), nullable=True),
        sa.Column("hospital", sa.String(length=300), nullable=True),
        sa.Column("schedule_date", sa.Date(), nullable=True),
        sa.Column("price_wo_vat", sa.Numeric(precision=18, scale=3), nullable=True),
        sa.Column("price_w_vat", sa.Numeric(precision=18, scale=3), nullable=True),
        sa.Column("quantity", sa.BigInteger(), nullable=True),
        sa.Column("on_hold", sa.BigInteger(), nullable=True),
        sa.Column("booked", sa.BigInteger(), nullable=True),
        sa.Column("delivered", sa.BigInteger(), nullable=True),
        sa.Column("remaining", sa.BigInteger(), nullable=True),
        sa.Column("moh_code", sa.String(length=160), nullable=True),
        sa.Column("hospital_code", sa.String(length=160), nullable=True),
        sa.Column("hospital_internal_po", sa.String(length=180), nullable=True),
        sa.Column("tender", sa.String(length=180), nullable=True),
        sa.Column("update_date", sa.Date(), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("supervisor", sa.String(length=200), nullable=True),
        sa.Column("med_rep", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("price_wo_vat IS NULL OR price_wo_vat >= 0", name="ck_operations_lines_price_wo_nonnegative"),
        sa.CheckConstraint("price_w_vat IS NULL OR price_w_vat >= 0", name="ck_operations_lines_price_w_nonnegative"),
        sa.CheckConstraint("quantity IS NULL OR quantity >= 0", name="ck_operations_lines_quantity_nonnegative"),
        sa.CheckConstraint("on_hold IS NULL OR on_hold >= 0", name="ck_operations_lines_on_hold_nonnegative"),
        sa.CheckConstraint("booked IS NULL OR booked >= 0", name="ck_operations_lines_booked_nonnegative"),
        sa.CheckConstraint("delivered IS NULL OR delivered >= 0", name="ck_operations_lines_delivered_nonnegative"),
        sa.CheckConstraint("remaining IS NULL OR remaining >= 0", name="ck_operations_lines_remaining_nonnegative"),
        sa.ForeignKeyConstraint(["operations_order_id"], ["operations_orders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("operations_order_id", "line_number", name="uq_operations_order_lines_order_line"),
    )
    op.create_index("ix_operations_lines_order", "operations_order_lines", ["operations_order_id"])
    op.create_index("ix_operations_lines_item_code", "operations_order_lines", ["item_code"])
    op.create_index("ix_operations_lines_item_type", "operations_order_lines", ["item_type"])
    op.create_index("ix_operations_lines_area", "operations_order_lines", ["area"])
    op.create_index("ix_operations_lines_type", "operations_order_lines", ["type"])
    op.create_index("ix_operations_lines_hospital", "operations_order_lines", ["hospital"])
    op.create_index("ix_operations_lines_schedule_date", "operations_order_lines", ["schedule_date"])
    op.create_index("ix_operations_lines_hospital_internal_po", "operations_order_lines", ["hospital_internal_po"])
    op.create_index("ix_operations_lines_supervisor", "operations_order_lines", ["supervisor"])
    op.create_index("ix_operations_lines_med_rep", "operations_order_lines", ["med_rep"])
    op.create_index("ix_operations_lines_update_date", "operations_order_lines", ["update_date"])
    op.create_index("ix_operations_lines_created_id", "operations_order_lines", ["created_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_operations_lines_created_id", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_update_date", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_med_rep", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_supervisor", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_hospital_internal_po", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_schedule_date", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_hospital", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_type", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_area", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_item_type", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_item_code", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_order", table_name="operations_order_lines")
    op.drop_table("operations_order_lines")
    op.drop_index("ix_operations_orders_created_id", table_name="operations_orders")
    op.drop_table("operations_orders")
