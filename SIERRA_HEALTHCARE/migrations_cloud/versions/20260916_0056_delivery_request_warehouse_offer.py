"""Delivery Request warehouse stock proposal, request mode and timed hold.

Revision ID: 20260916_0056
Revises: 20260915_0055
"""
from alembic import op
import sqlalchemy as sa

revision = "20260916_0056"
down_revision = "20260915_0055"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "delivery_requests",
        sa.Column("request_mode", sa.String(length=32), nullable=False, server_default="ORIGINAL_ONLY"),
    )
    op.create_check_constraint(
        "ck_delivery_requests_request_mode",
        "delivery_requests",
        "request_mode IN ('ORIGINAL_ONLY','REPLACEMENT_ALLOWED')",
    )

    op.create_table(
        "delivery_request_offers",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("offer_ref", sa.String(length=32), nullable=False),
        sa.Column("delivery_request_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="AWAITING_RESPONSE", nullable=False),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("response_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("responded_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('AWAITING_RESPONSE','ACCEPTED','REJECTED','EXPIRED')",
            name="ck_delivery_request_offers_status",
        ),
        sa.ForeignKeyConstraint(["delivery_request_id"], ["delivery_requests.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["responded_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("offer_ref", name="uq_delivery_request_offers_ref"),
        sa.UniqueConstraint("delivery_request_id", name="uq_delivery_request_offers_request"),
    )
    op.create_index(
        "ix_delivery_request_offers_status_expiry",
        "delivery_request_offers", ["status", "expires_at", "id"], unique=False,
    )
    op.create_index(
        "ix_delivery_request_offers_request",
        "delivery_request_offers", ["delivery_request_id", "id"], unique=False,
    )

    op.create_table(
        "delivery_request_offer_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("offer_id", sa.BigInteger(), nullable=False),
        sa.Column("delivery_request_line_id", sa.BigInteger(), nullable=False),
        sa.Column("actual_item_id", sa.BigInteger(), nullable=False),
        sa.Column("proposed_qty", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("proposed_qty > 0", name="ck_dr_offer_lines_qty_positive"),
        sa.ForeignKeyConstraint(["offer_id"], ["delivery_request_offers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["delivery_request_line_id"], ["delivery_request_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actual_item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("offer_id", "delivery_request_line_id", name="uq_dr_offer_lines_offer_request_line"),
    )
    op.create_index("ix_dr_offer_lines_request_line", "delivery_request_offer_lines", ["delivery_request_line_id", "id"])
    op.create_index("ix_dr_offer_lines_actual_item", "delivery_request_offer_lines", ["actual_item_id", "id"])

    op.create_table(
        "delivery_request_offer_allocation_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("offer_line_id", sa.BigInteger(), nullable=False),
        sa.Column("inventory_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("inventory_allocation_id", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("allocated_qty", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("allocated_qty > 0", name="ck_dr_offer_alloc_lines_qty_positive"),
        sa.ForeignKeyConstraint(["offer_line_id"], ["delivery_request_offer_lines.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["inventory_receipt_id"], ["inventory_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inventory_allocation_id"], ["inventory_receipt_locations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("offer_line_id", "inventory_allocation_id", name="uq_dr_offer_alloc_line_source"),
    )
    op.create_index("ix_dr_offer_alloc_lines_offer_line", "delivery_request_offer_allocation_lines", ["offer_line_id", "id"])
    op.create_index("ix_dr_offer_alloc_lines_inventory_allocation", "delivery_request_offer_allocation_lines", ["inventory_allocation_id", "id"])
    op.create_index("ix_dr_offer_alloc_lines_inventory_receipt", "delivery_request_offer_allocation_lines", ["inventory_receipt_id", "id"])
    op.create_index("ix_dr_offer_alloc_lines_location", "delivery_request_offer_allocation_lines", ["location_id", "id"])


def downgrade():
    op.drop_index("ix_dr_offer_alloc_lines_location", table_name="delivery_request_offer_allocation_lines")
    op.drop_index("ix_dr_offer_alloc_lines_inventory_receipt", table_name="delivery_request_offer_allocation_lines")
    op.drop_index("ix_dr_offer_alloc_lines_inventory_allocation", table_name="delivery_request_offer_allocation_lines")
    op.drop_index("ix_dr_offer_alloc_lines_offer_line", table_name="delivery_request_offer_allocation_lines")
    op.drop_table("delivery_request_offer_allocation_lines")
    op.drop_index("ix_dr_offer_lines_actual_item", table_name="delivery_request_offer_lines")
    op.drop_index("ix_dr_offer_lines_request_line", table_name="delivery_request_offer_lines")
    op.drop_table("delivery_request_offer_lines")
    op.drop_index("ix_delivery_request_offers_request", table_name="delivery_request_offers")
    op.drop_index("ix_delivery_request_offers_status_expiry", table_name="delivery_request_offers")
    op.drop_table("delivery_request_offers")
    op.drop_constraint("ck_delivery_requests_request_mode", "delivery_requests", type_="check")
    op.drop_column("delivery_requests", "request_mode")
