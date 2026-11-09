"""Operations Booking fulfillment identity for normal / replacement delivery.

Revision ID: 20260915_0055
Revises: 20260915_0054
"""
from alembic import op
import sqlalchemy as sa

revision = "20260915_0055"
down_revision = "20260915_0054"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "operations_bookings",
        sa.Column("fulfillment_mode", sa.String(length=16), nullable=False, server_default="NORMAL"),
    )
    op.add_column(
        "operations_bookings",
        sa.Column("replacement_item_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_operations_bookings_replacement_item",
        "operations_bookings", "items",
        ["replacement_item_id"], ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_operations_bookings_replacement_item",
        "operations_bookings", ["replacement_item_id"], unique=False,
    )
    op.create_check_constraint(
        "ck_operations_bookings_fulfillment_mode",
        "operations_bookings",
        "fulfillment_mode IN ('NORMAL','REPLACEMENT')",
    )
    op.create_check_constraint(
        "ck_operations_bookings_replacement_identity",
        "operations_bookings",
        "(fulfillment_mode = 'NORMAL' AND replacement_item_id IS NULL) OR "
        "(fulfillment_mode = 'REPLACEMENT' AND replacement_item_id IS NOT NULL)",
    )


def downgrade():
    op.drop_constraint("ck_operations_bookings_replacement_identity", "operations_bookings", type_="check")
    op.drop_constraint("ck_operations_bookings_fulfillment_mode", "operations_bookings", type_="check")
    op.drop_index("ix_operations_bookings_replacement_item", table_name="operations_bookings")
    op.drop_constraint("fk_operations_bookings_replacement_item", "operations_bookings", type_="foreignkey")
    op.drop_column("operations_bookings", "replacement_item_id")
    op.drop_column("operations_bookings", "fulfillment_mode")
