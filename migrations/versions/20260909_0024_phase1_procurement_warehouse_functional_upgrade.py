"""phase1 procurement and warehouse functional upgrade

Revision ID: 20260909_0024
Revises: 20260909_0023
Create Date: 2026-09-09

Additive/compatibility-safe changes for:
- supplier confirmation over ordered quantity
- persistent line-level Shortfall entities
- Cleared from Port shipment milestone
- shared normalized inbound receipt -> product line -> batch structure
  used by new purchase receiving and direct stock receiving
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260909_0024"
down_revision: Union[str, Sequence[str], None] = "20260909_0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Supplier confirmation may legitimately exceed ordered quantity because of
    # MOQ/pack/carton constraints. Keep non-negative validation only.
    op.drop_constraint("ck_supplier_responses_approved_within_ordered", "supplier_responses", type_="check")
    op.drop_constraint("ck_supplier_response_lines_approved_within_ordered", "supplier_response_lines", type_="check")

    op.create_table(
        "purchase_order_shortfalls",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("shortfall_ref", sa.String(length=32), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("supplier_response_line_id", sa.BigInteger(), nullable=True),
        sa.Column("supplier_name_snapshot", sa.String(length=255), nullable=False),
        sa.Column("supplier_email_snapshot", sa.String(length=255), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("ordered_qty", sa.BigInteger(), nullable=False),
        sa.Column("confirmed_qty", sa.BigInteger(), nullable=False),
        sa.Column("shortfall_qty", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="OPEN"),
        sa.Column("reordered_po_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ordered_qty > 0", name="ck_po_shortfalls_ordered_positive"),
        sa.CheckConstraint("confirmed_qty >= 0", name="ck_po_shortfalls_confirmed_nonnegative"),
        sa.CheckConstraint("shortfall_qty >= 0", name="ck_po_shortfalls_qty_nonnegative"),
        sa.CheckConstraint("status IN ('OPEN','REORDERED','CLOSED')", name="ck_po_shortfalls_status"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_line_id"], ["purchase_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["supplier_response_line_id"], ["supplier_response_lines.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reordered_po_id"], ["purchase_orders.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("shortfall_ref", name="uq_po_shortfalls_ref"),
        sa.UniqueConstraint("supplier_response_line_id", name="uq_po_shortfalls_response_line"),
    )
    op.create_index("ix_po_shortfalls_status_created", "purchase_order_shortfalls", ["status", "created_at"])
    op.create_index("ix_po_shortfalls_supplier_status", "purchase_order_shortfalls", ["supplier_name_snapshot", "status"])
    op.create_index("ix_po_shortfalls_po_line", "purchase_order_shortfalls", ["purchase_order_id", "purchase_order_line_id"])

    # New Shipment flow: Arrived at Port -> Cleared from Port -> Warehouse Receipt.
    # Legacy ARRIVED_AT_WAREHOUSE remains valid/readable.
    op.add_column("shipments", sa.Column("cleared_from_port_date", sa.Date(), nullable=True))
    op.drop_constraint("ck_shipments_status", "shipments", type_="check")
    op.create_check_constraint(
        "ck_shipments_status",
        "shipments",
        "status IN ('DISPATCHED','IN_TRANSIT','ARRIVED_AT_PORT','CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')",
    )

    op.drop_constraint("ck_purchase_orders_status", "purchase_orders", type_="check")
    op.create_check_constraint(
        "ck_purchase_orders_status",
        "purchase_orders",
        "status IN ('DRAFT','EMAIL_FAILED','OPEN','WAITING_SUPPLIER_REVIEW','SUPPLIER_CONFIRMED','SUPPLIER_PARTIALLY_CONFIRMED','SUPPLIER_NOT_CONFIRMED','CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')",
    )

    # Shared normalized receipt engine. Inventory stays the existing active-stock
    # engine; these tables represent physical receipt/batches before allocation.
    op.create_table(
        "inbound_receipts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("receipt_ref", sa.String(length=32), nullable=False),
        sa.Column("source_type", sa.String(length=20), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=True),
        sa.Column("shipment_id", sa.BigInteger(), nullable=True),
        sa.Column("dispatch_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="AWAITING_ALLOCATION"),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("source_type IN ('PURCHASE','DIRECT')", name="ck_inbound_receipts_source_type"),
        sa.CheckConstraint("status IN ('AWAITING_ALLOCATION','PARTIALLY_ALLOCATED','ALLOCATED')", name="ck_inbound_receipts_status"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["dispatch_id"], ["purchase_order_dispatches.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("receipt_ref", name="uq_inbound_receipts_ref"),
    )
    op.create_index("ix_inbound_receipts_source_created", "inbound_receipts", ["source_type", "created_at"])
    op.create_index("ix_inbound_receipts_status_created", "inbound_receipts", ["status", "created_at"])
    op.create_index("ix_inbound_receipts_shipment", "inbound_receipts", ["shipment_id"])

    op.create_table(
        "inbound_receipt_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("inbound_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("shipment_line_id", sa.BigInteger(), nullable=True),
        sa.Column("received_qty", sa.BigInteger(), nullable=False),
        sa.Column("good_qty", sa.BigInteger(), nullable=False),
        sa.Column("damage_qty", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("damage_remarks", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("received_qty > 0", name="ck_inbound_receipt_lines_received_positive"),
        sa.CheckConstraint("good_qty >= 0", name="ck_inbound_receipt_lines_good_nonnegative"),
        sa.CheckConstraint("damage_qty >= 0", name="ck_inbound_receipt_lines_damage_nonnegative"),
        sa.CheckConstraint("received_qty = good_qty + damage_qty", name="ck_inbound_receipt_lines_accounting"),
        sa.ForeignKeyConstraint(["inbound_receipt_id"], ["inbound_receipts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["shipment_line_id"], ["shipment_lines.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_inbound_receipt_lines_receipt", "inbound_receipt_lines", ["inbound_receipt_id"])
    op.create_index("ix_inbound_receipt_lines_item", "inbound_receipt_lines", ["item_id"])
    op.create_index("ix_inbound_receipt_lines_shipment_line", "inbound_receipt_lines", ["shipment_line_id"])

    op.create_table(
        "inbound_receipt_batches",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("inbound_receipt_line_id", sa.BigInteger(), nullable=False),
        sa.Column("batch", sa.String(length=128), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("mfg_date", sa.Date(), nullable=False),
        sa.Column("exp_date", sa.Date(), nullable=False),
        sa.Column("warehouse_receipt_id", sa.BigInteger(), nullable=True),
        sa.Column("inventory_receipt_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_inbound_receipt_batches_qty_positive"),
        sa.CheckConstraint("exp_date > mfg_date", name="ck_inbound_receipt_batches_dates"),
        sa.ForeignKeyConstraint(["inbound_receipt_line_id"], ["inbound_receipt_lines.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["warehouse_receipt_id"], ["warehouse_receipts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["inventory_receipt_id"], ["inventory_receipts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("warehouse_receipt_id", name="uq_inbound_receipt_batches_warehouse_receipt"),
        sa.UniqueConstraint("inventory_receipt_id", name="uq_inbound_receipt_batches_inventory_receipt"),
    )
    op.create_index("ix_inbound_receipt_batches_line", "inbound_receipt_batches", ["inbound_receipt_line_id"])
    op.create_index("ix_inbound_receipt_batches_inventory", "inbound_receipt_batches", ["inventory_receipt_id"])
    op.create_index("ix_inbound_receipt_batches_warehouse", "inbound_receipt_batches", ["warehouse_receipt_id"])


def downgrade() -> None:
    op.drop_index("ix_inbound_receipt_batches_warehouse", table_name="inbound_receipt_batches")
    op.drop_index("ix_inbound_receipt_batches_inventory", table_name="inbound_receipt_batches")
    op.drop_index("ix_inbound_receipt_batches_line", table_name="inbound_receipt_batches")
    op.drop_table("inbound_receipt_batches")
    op.drop_index("ix_inbound_receipt_lines_shipment_line", table_name="inbound_receipt_lines")
    op.drop_index("ix_inbound_receipt_lines_item", table_name="inbound_receipt_lines")
    op.drop_index("ix_inbound_receipt_lines_receipt", table_name="inbound_receipt_lines")
    op.drop_table("inbound_receipt_lines")
    op.drop_index("ix_inbound_receipts_shipment", table_name="inbound_receipts")
    op.drop_index("ix_inbound_receipts_status_created", table_name="inbound_receipts")
    op.drop_index("ix_inbound_receipts_source_created", table_name="inbound_receipts")
    op.drop_table("inbound_receipts")

    op.drop_constraint("ck_purchase_orders_status", "purchase_orders", type_="check")
    op.create_check_constraint(
        "ck_purchase_orders_status", "purchase_orders",
        "status IN ('DRAFT','EMAIL_FAILED','OPEN','WAITING_SUPPLIER_REVIEW','SUPPLIER_CONFIRMED','SUPPLIER_PARTIALLY_CONFIRMED','SUPPLIER_NOT_CONFIRMED','CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')",
    )
    op.drop_constraint("ck_shipments_status", "shipments", type_="check")
    op.execute("UPDATE shipments SET status='ARRIVED_AT_PORT' WHERE status='CLEARED_FROM_PORT'")
    op.create_check_constraint(
        "ck_shipments_status", "shipments",
        "status IN ('DISPATCHED','IN_TRANSIT','ARRIVED_AT_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')",
    )
    op.drop_column("shipments", "cleared_from_port_date")

    op.drop_index("ix_po_shortfalls_po_line", table_name="purchase_order_shortfalls")
    op.drop_index("ix_po_shortfalls_supplier_status", table_name="purchase_order_shortfalls")
    op.drop_index("ix_po_shortfalls_status_created", table_name="purchase_order_shortfalls")
    op.drop_table("purchase_order_shortfalls")

    op.create_check_constraint(
        "ck_supplier_response_lines_approved_within_ordered",
        "supplier_response_lines",
        "approved_qty <= ordered_qty",
    )
    op.create_check_constraint(
        "ck_supplier_responses_approved_within_ordered",
        "supplier_responses",
        "approved_qty <= ordered_qty",
    )
