"""normalized Order Request to Warehouse Delivery Requests

Revision ID: 20260914_0051
Revises: 20260914_0050
"""
from alembic import op
import sqlalchemy as sa

revision = "20260914_0051"
down_revision = "20260914_0050"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "delivery_requests",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("request_ref", sa.String(length=32), nullable=False),
        sa.Column("source_order_id", sa.BigInteger(), nullable=False),
        sa.Column("requested_by_user_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="PENDING", nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["requested_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_ref", name="uq_delivery_requests_ref"),
    )
    op.create_index("ix_delivery_requests_source_order_created", "delivery_requests", ["source_order_id", "created_at", "id"])
    op.create_index("ix_delivery_requests_requester_created", "delivery_requests", ["requested_by_user_id", "created_at", "id"])
    op.create_index("ix_delivery_requests_status_created", "delivery_requests", ["status", "created_at", "id"])

    op.create_table(
        "delivery_request_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("delivery_request_id", sa.BigInteger(), nullable=False),
        sa.Column("source_order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("requested_qty", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="PENDING", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("requested_qty > 0", name="ck_delivery_request_lines_qty_positive"),
        sa.ForeignKeyConstraint(["delivery_request_id"], ["delivery_requests.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_order_line_id"], ["purchase_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("delivery_request_id", "source_order_line_id", name="uq_delivery_request_lines_request_source_line"),
    )
    op.create_index("ix_delivery_request_lines_request", "delivery_request_lines", ["delivery_request_id", "id"])
    op.create_index("ix_delivery_request_lines_source_line", "delivery_request_lines", ["source_order_line_id", "id"])
    op.create_index("ix_delivery_request_lines_item", "delivery_request_lines", ["item_id", "id"])
    op.create_index("ix_delivery_request_lines_status", "delivery_request_lines", ["status", "id"])
    # Database-level concurrency protection: only one active request can cover an
    # exact source PO line at a time. Future terminal requests do not block a new
    # request when the canonical Order state later has genuinely eligible qty.
    op.create_index(
        "uq_delivery_request_lines_active_source_line",
        "delivery_request_lines",
        ["source_order_line_id"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('COMPLETED','REJECTED','CANCELLED')"),
    )


def downgrade():
    op.drop_index("uq_delivery_request_lines_active_source_line", table_name="delivery_request_lines")
    op.drop_index("ix_delivery_request_lines_status", table_name="delivery_request_lines")
    op.drop_index("ix_delivery_request_lines_item", table_name="delivery_request_lines")
    op.drop_index("ix_delivery_request_lines_source_line", table_name="delivery_request_lines")
    op.drop_index("ix_delivery_request_lines_request", table_name="delivery_request_lines")
    op.drop_table("delivery_request_lines")
    op.drop_index("ix_delivery_requests_status_created", table_name="delivery_requests")
    op.drop_index("ix_delivery_requests_requester_created", table_name="delivery_requests")
    op.drop_index("ix_delivery_requests_source_order_created", table_name="delivery_requests")
    op.drop_table("delivery_requests")
