"""phase 4 draft/send, cancellation history and simulated PO delivery

Revision ID: 20260908_0009
Revises: 20260908_0008
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260908_0009"
down_revision: Union[str, Sequence[str], None] = "20260908_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Upgrade PO lifecycle without rewriting Phase 4's original tables/data.
    op.drop_constraint("ck_purchase_orders_status", "purchase_orders", type_="check")
    op.drop_constraint("ck_purchase_orders_email_status", "purchase_orders", type_="check")
    op.execute("UPDATE purchase_orders SET status = 'DRAFT' WHERE status = 'PO_CREATED'")
    op.execute("UPDATE purchase_orders SET email_status = 'NOT_SENT' WHERE email_status = 'PENDING'")
    op.alter_column("purchase_orders", "status", server_default="DRAFT")
    op.alter_column("purchase_orders", "email_status", server_default="NOT_SENT")
    op.create_check_constraint(
        "ck_purchase_orders_status",
        "purchase_orders",
        "status IN ('DRAFT','EMAIL_FAILED','OPEN','CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','PARTIALLY_RECEIVED','COMPLETED')",
    )
    op.create_check_constraint(
        "ck_purchase_orders_email_status",
        "purchase_orders",
        "email_status IN ('NOT_SENT','SENT','FAILED')",
    )

    # Existing attempt rows came from the previous SMTP-capable implementation.
    # New rows default to SIMULATED so real SMTP can be enabled later without ambiguity.
    op.add_column(
        "purchase_order_email_attempts",
        sa.Column("delivery_mode", sa.String(length=20), server_default="SMTP", nullable=False),
    )
    op.alter_column("purchase_order_email_attempts", "delivery_mode", server_default="SIMULATED")
    op.create_check_constraint(
        "ck_purchase_order_email_attempts_delivery_mode",
        "purchase_order_email_attempts",
        "delivery_mode IN ('SIMULATED','SMTP')",
    )

    op.create_table(
        "purchase_order_cancellation_requests",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("request_ref", sa.String(length=32), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("requested_by", sa.BigInteger(), nullable=True),
        sa.Column("cancellation_type", sa.String(length=20), nullable=False),
        sa.Column("requested_qty", sa.BigInteger(), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=30), server_default="PENDING", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("cancellation_type IN ('FULL','PARTIAL')", name="ck_po_cancellation_requests_type"),
        sa.CheckConstraint("status IN ('PENDING','APPROVED','PARTIALLY_APPROVED','CANNOT_CANCEL')", name="ck_po_cancellation_requests_status"),
        sa.CheckConstraint("requested_qty > 0", name="ck_po_cancellation_requests_qty_positive"),
        sa.CheckConstraint("btrim(remarks) <> ''", name="ck_po_cancellation_requests_remarks_not_blank"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_ref", name="uq_po_cancellation_requests_ref"),
    )
    op.create_index("ix_po_cancellation_requests_po_created", "purchase_order_cancellation_requests", ["purchase_order_id", "created_at"], unique=False)
    op.create_index("ix_po_cancellation_requests_status_created", "purchase_order_cancellation_requests", ["status", "created_at"], unique=False)
    op.create_index("ix_po_cancellation_requests_created_id", "purchase_order_cancellation_requests", ["created_at", "id"], unique=False)

    op.create_table(
        "purchase_order_cancellation_actions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("action_ref", sa.String(length=32), nullable=False),
        sa.Column("cancellation_request_id", sa.BigInteger(), nullable=True),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("action_type", sa.String(length=30), nullable=False),
        sa.Column("approved_cancel_qty", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("remarks", sa.Text(), nullable=False),
        sa.Column("performed_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action_type IN ('APPROVE_FULL','APPROVE_PARTIAL','CANNOT_CANCEL','DIRECT_FULL','DIRECT_PARTIAL')",
            name="ck_po_cancellation_actions_type",
        ),
        sa.CheckConstraint("approved_cancel_qty >= 0", name="ck_po_cancellation_actions_qty_nonnegative"),
        sa.CheckConstraint("btrim(remarks) <> ''", name="ck_po_cancellation_actions_remarks_not_blank"),
        sa.ForeignKeyConstraint(["cancellation_request_id"], ["purchase_order_cancellation_requests.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["performed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("action_ref", name="uq_po_cancellation_actions_ref"),
    )
    op.create_index("ix_po_cancellation_actions_po_created", "purchase_order_cancellation_actions", ["purchase_order_id", "created_at"], unique=False)
    op.create_index("ix_po_cancellation_actions_request_created", "purchase_order_cancellation_actions", ["cancellation_request_id", "created_at"], unique=False)
    op.create_index("ix_po_cancellation_actions_created_id", "purchase_order_cancellation_actions", ["created_at", "id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_po_cancellation_actions_created_id", table_name="purchase_order_cancellation_actions")
    op.drop_index("ix_po_cancellation_actions_request_created", table_name="purchase_order_cancellation_actions")
    op.drop_index("ix_po_cancellation_actions_po_created", table_name="purchase_order_cancellation_actions")
    op.drop_table("purchase_order_cancellation_actions")

    op.drop_index("ix_po_cancellation_requests_created_id", table_name="purchase_order_cancellation_requests")
    op.drop_index("ix_po_cancellation_requests_status_created", table_name="purchase_order_cancellation_requests")
    op.drop_index("ix_po_cancellation_requests_po_created", table_name="purchase_order_cancellation_requests")
    op.drop_table("purchase_order_cancellation_requests")

    op.drop_constraint("ck_purchase_order_email_attempts_delivery_mode", "purchase_order_email_attempts", type_="check")
    op.drop_column("purchase_order_email_attempts", "delivery_mode")

    op.drop_constraint("ck_purchase_orders_status", "purchase_orders", type_="check")
    op.drop_constraint("ck_purchase_orders_email_status", "purchase_orders", type_="check")
    op.execute("UPDATE purchase_orders SET status = 'PO_CREATED' WHERE status = 'DRAFT'")
    op.execute("UPDATE purchase_orders SET status = 'OPEN' WHERE status IN ('CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED')")
    op.execute("UPDATE purchase_orders SET email_status = 'PENDING' WHERE email_status = 'NOT_SENT'")
    op.alter_column("purchase_orders", "status", server_default="PO_CREATED")
    op.alter_column("purchase_orders", "email_status", server_default="PENDING")
    op.create_check_constraint(
        "ck_purchase_orders_status",
        "purchase_orders",
        "status IN ('PO_CREATED','EMAIL_FAILED','OPEN','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','PARTIALLY_RECEIVED','COMPLETED')",
    )
    op.create_check_constraint(
        "ck_purchase_orders_email_status",
        "purchase_orders",
        "email_status IN ('PENDING','SENT','FAILED')",
    )
