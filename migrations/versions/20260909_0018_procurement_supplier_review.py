"""procurement supplier review and confirmation gating

Revision ID: 20260909_0018
Revises: 20260909_0017
Create Date: 2026-09-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260909_0018"
down_revision: Union[str, Sequence[str], None] = "20260909_0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "supplier_responses",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("response_ref", sa.String(length=32), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("ordered_qty", sa.BigInteger(), nullable=False),
        sa.Column("approved_qty", sa.BigInteger(), nullable=False),
        sa.Column("supplier_reference", sa.String(length=255), nullable=False),
        sa.Column("etd", sa.Date(), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("recorded_by", sa.BigInteger(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ordered_qty > 0", name="ck_supplier_responses_ordered_qty_positive"),
        sa.CheckConstraint("approved_qty >= 0", name="ck_supplier_responses_approved_qty_nonnegative"),
        sa.CheckConstraint("approved_qty <= ordered_qty", name="ck_supplier_responses_approved_within_ordered"),
        sa.CheckConstraint("status IN ('CONFIRMED','PARTIALLY_CONFIRMED','NOT_CONFIRMED')", name="ck_supplier_responses_status"),
        sa.CheckConstraint("btrim(supplier_reference) <> ''", name="ck_supplier_responses_reference_not_blank"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["recorded_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("response_ref", name="uq_supplier_responses_ref"),
        sa.UniqueConstraint("purchase_order_id", name="uq_supplier_responses_purchase_order_id"),
    )
    op.create_index("ix_supplier_responses_po_id", "supplier_responses", ["purchase_order_id"], unique=False)
    op.create_index("ix_supplier_responses_created_at", "supplier_responses", ["recorded_at"], unique=False)

    op.execute("ALTER TABLE purchase_orders DROP CONSTRAINT IF EXISTS ck_purchase_orders_status")
    op.create_check_constraint(
        "ck_purchase_orders_status",
        "purchase_orders",
        "status IN ('DRAFT','EMAIL_FAILED','OPEN','WAITING_SUPPLIER_REVIEW','SUPPLIER_CONFIRMED','SUPPLIER_PARTIALLY_CONFIRMED','SUPPLIER_NOT_CONFIRMED','CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','ARRIVED_AT_WAREHOUSE')",
    )

    # Existing email-sent POs with no downstream operational history enter the
    # new Supplier Review stage. Historical POs with Dispatch/Cancellation stay
    # untouched and are treated as legacy operational records by the service layer.
    op.execute(
        "UPDATE purchase_orders AS po SET status='WAITING_SUPPLIER_REVIEW' "
        "WHERE po.email_status='SENT' AND po.status='OPEN' "
        "AND NOT EXISTS (SELECT 1 FROM purchase_order_dispatches d WHERE d.purchase_order_id=po.id) "
        "AND NOT EXISTS (SELECT 1 FROM purchase_order_cancellation_requests r WHERE r.purchase_order_id=po.id) "
        "AND NOT EXISTS (SELECT 1 FROM purchase_order_cancellation_actions a WHERE a.purchase_order_id=po.id)"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE purchase_orders SET status='OPEN' "
        "WHERE status IN ('WAITING_SUPPLIER_REVIEW','SUPPLIER_CONFIRMED','SUPPLIER_PARTIALLY_CONFIRMED','SUPPLIER_NOT_CONFIRMED')"
    )
    op.execute("ALTER TABLE purchase_orders DROP CONSTRAINT IF EXISTS ck_purchase_orders_status")
    op.create_check_constraint(
        "ck_purchase_orders_status",
        "purchase_orders",
        "status IN ('DRAFT','EMAIL_FAILED','OPEN','CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','ARRIVED_AT_WAREHOUSE')",
    )
    op.drop_index("ix_supplier_responses_created_at", table_name="supplier_responses")
    op.drop_index("ix_supplier_responses_po_id", table_name="supplier_responses")
    op.drop_table("supplier_responses")
