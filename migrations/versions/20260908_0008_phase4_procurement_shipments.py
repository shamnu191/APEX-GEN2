"""phase 4 procurement, dispatch, shipments and warehouse receiving linkage

Revision ID: 20260908_0008
Revises: 20260907_0007
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20260908_0008"
down_revision: Union[str, Sequence[str], None] = "20260907_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("po_ref", sa.String(length=32), nullable=False),
        sa.Column("requester_id", sa.BigInteger(), nullable=True),
        sa.Column("supplier_email_snapshot", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=40), server_default="PO_CREATED", nullable=False),
        sa.Column("email_status", sa.String(length=20), server_default="PENDING", nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["requester_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint("status IN ('PO_CREATED','EMAIL_FAILED','OPEN','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','PARTIALLY_RECEIVED','COMPLETED')", name="ck_purchase_orders_status"),
        sa.CheckConstraint("email_status IN ('PENDING','SENT','FAILED')", name="ck_purchase_orders_email_status"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("po_ref", name="uq_purchase_orders_ref"),
    )
    op.create_index("ix_purchase_orders_requester_created", "purchase_orders", ["requester_id", "created_at"], unique=False)
    op.create_index("ix_purchase_orders_status_created", "purchase_orders", ["status", "created_at"], unique=False)
    op.create_index("ix_purchase_orders_created_id", "purchase_orders", ["created_at", "id"], unique=False)

    op.create_table(
        "purchase_order_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("ordered_qty", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ordered_qty > 0", name="ck_purchase_order_lines_qty_positive"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_purchase_order_lines_po_id", "purchase_order_lines", ["purchase_order_id"], unique=False)
    op.create_index("ix_purchase_order_lines_item_id", "purchase_order_lines", ["item_id"], unique=False)

    op.create_table(
        "purchase_order_dispatches",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("dispatch_ref", sa.String(length=32), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("dispatched_qty", sa.BigInteger(), nullable=False),
        sa.Column("transport_mode", sa.String(length=10), nullable=False),
        sa.Column("dispatch_date", sa.Date(), nullable=False),
        sa.Column("expected_arrival_date", sa.Date(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("dispatched_qty > 0", name="ck_purchase_order_dispatches_qty_positive"),
        sa.CheckConstraint("transport_mode IN ('AIR','SEA')", name="ck_purchase_order_dispatches_mode"),
        sa.CheckConstraint("expected_arrival_date >= dispatch_date", name="ck_purchase_order_dispatches_dates"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_line_id"], ["purchase_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dispatch_ref", name="uq_purchase_order_dispatches_ref"),
    )
    op.create_index("ix_purchase_order_dispatches_po_id", "purchase_order_dispatches", ["purchase_order_id"], unique=False)
    op.create_index("ix_purchase_order_dispatches_line_id", "purchase_order_dispatches", ["purchase_order_line_id"], unique=False)
    op.create_index("ix_purchase_order_dispatches_dispatch_date", "purchase_order_dispatches", ["dispatch_date"], unique=False)
    op.create_index("ix_purchase_order_dispatches_created_id", "purchase_order_dispatches", ["created_at", "id"], unique=False)

    op.create_table(
        "shipments",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("shipment_ref", sa.String(length=32), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("dispatch_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("shipped_qty", sa.BigInteger(), nullable=False),
        sa.Column("transport_mode", sa.String(length=10), nullable=False),
        sa.Column("dispatch_date", sa.Date(), nullable=False),
        sa.Column("expected_arrival_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=40), server_default="DISPATCHED", nullable=False),
        sa.Column("actual_port_arrival_date", sa.Date(), nullable=True),
        sa.Column("warehouse_transfer_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("shipped_qty > 0", name="ck_shipments_qty_positive"),
        sa.CheckConstraint("transport_mode IN ('AIR','SEA')", name="ck_shipments_mode"),
        sa.CheckConstraint("status IN ('DISPATCHED','IN_TRANSIT','ARRIVED_AT_PORT','TRANSFERRED_TO_WAREHOUSE','RECEIVED')", name="ck_shipments_status"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dispatch_id"], ["purchase_order_dispatches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("shipment_ref", name="uq_shipments_ref"),
        sa.UniqueConstraint("dispatch_id", name="uq_shipments_dispatch_id"),
    )
    op.create_index("ix_shipments_po_id", "shipments", ["purchase_order_id"], unique=False)
    op.create_index("ix_shipments_status_eta", "shipments", ["status", "expected_arrival_date"], unique=False)
    op.create_index("ix_shipments_created_id", "shipments", ["created_at", "id"], unique=False)

    op.create_table(
        "shipment_activities",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("activity_ref", sa.String(length=32), nullable=False),
        sa.Column("shipment_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("activity_type", sa.String(length=40), nullable=False),
        sa.Column("old_status", sa.String(length=40), nullable=True),
        sa.Column("new_status", sa.String(length=40), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("performed_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint("btrim(reason) <> ''", name="ck_shipment_activities_reason_not_blank"),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["performed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("activity_ref", name="uq_shipment_activities_ref"),
    )
    op.create_index("ix_shipment_activities_shipment_created", "shipment_activities", ["shipment_id", "created_at"], unique=False)
    op.create_index("ix_shipment_activities_po_created", "shipment_activities", ["purchase_order_id", "created_at"], unique=False)
    op.create_index("ix_shipment_activities_created_id", "shipment_activities", ["created_at", "id"], unique=False)

    op.create_table(
        "purchase_order_email_attempts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("email_ref", sa.String(length=32), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("recipient_email", sa.String(length=255), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("attempted_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("status IN ('PENDING','SENT','FAILED')", name="ck_purchase_order_email_attempts_status"),
        sa.ForeignKeyConstraint(["attempted_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email_ref", name="uq_purchase_order_email_attempts_ref"),
    )
    op.create_index("ix_purchase_order_email_attempts_po_created", "purchase_order_email_attempts", ["purchase_order_id", "created_at"], unique=False)
    op.create_index("ix_purchase_order_email_attempts_status_created", "purchase_order_email_attempts", ["status", "created_at"], unique=False)

    # Existing Inventory stays valid; procurement-origin receipts gain nullable root links.
    op.add_column("inventory_receipts", sa.Column("purchase_order_id", sa.BigInteger(), nullable=True))
    op.add_column("inventory_receipts", sa.Column("shipment_id", sa.BigInteger(), nullable=True))
    op.add_column("inventory_receipts", sa.Column("dispatch_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_inventory_receipts_purchase_order", "inventory_receipts", "purchase_orders", ["purchase_order_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_inventory_receipts_shipment", "inventory_receipts", "shipments", ["shipment_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_inventory_receipts_dispatch", "inventory_receipts", "purchase_order_dispatches", ["dispatch_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_inventory_receipts_purchase_order_id", "inventory_receipts", ["purchase_order_id"], unique=False)
    op.create_index("ix_inventory_receipts_shipment_id", "inventory_receipts", ["shipment_id"], unique=False)
    op.create_index("ix_inventory_receipts_dispatch_id", "inventory_receipts", ["dispatch_id"], unique=False)

    op.create_table(
        "warehouse_receipts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("receipt_ref", sa.String(length=32), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("shipment_id", sa.BigInteger(), nullable=False),
        sa.Column("dispatch_id", sa.BigInteger(), nullable=False),
        sa.Column("inventory_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("received_qty", sa.BigInteger(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("received_qty > 0", name="ck_warehouse_receipts_qty_positive"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dispatch_id"], ["purchase_order_dispatches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inventory_receipt_id"], ["inventory_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("receipt_ref", name="uq_warehouse_receipts_ref"),
        sa.UniqueConstraint("inventory_receipt_id", name="uq_warehouse_receipts_inventory_receipt"),
    )
    op.create_index("ix_warehouse_receipts_shipment_created", "warehouse_receipts", ["shipment_id", "created_at"], unique=False)
    op.create_index("ix_warehouse_receipts_po_created", "warehouse_receipts", ["purchase_order_id", "created_at"], unique=False)

    # Stock Activity gains the same numeric PO/Shipment root linkage where applicable.
    op.add_column("stock_activities", sa.Column("purchase_order_id", sa.BigInteger(), nullable=True))
    op.add_column("stock_activities", sa.Column("shipment_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_stock_activities_purchase_order", "stock_activities", "purchase_orders", ["purchase_order_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_stock_activities_shipment", "stock_activities", "shipments", ["shipment_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_stock_activities_purchase_order_id", "stock_activities", ["purchase_order_id"], unique=False)
    op.create_index("ix_stock_activities_shipment_id", "stock_activities", ["shipment_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_stock_activities_shipment_id", table_name="stock_activities")
    op.drop_index("ix_stock_activities_purchase_order_id", table_name="stock_activities")
    op.drop_constraint("fk_stock_activities_shipment", "stock_activities", type_="foreignkey")
    op.drop_constraint("fk_stock_activities_purchase_order", "stock_activities", type_="foreignkey")
    op.drop_column("stock_activities", "shipment_id")
    op.drop_column("stock_activities", "purchase_order_id")

    op.drop_index("ix_warehouse_receipts_po_created", table_name="warehouse_receipts")
    op.drop_index("ix_warehouse_receipts_shipment_created", table_name="warehouse_receipts")
    op.drop_table("warehouse_receipts")

    op.drop_index("ix_inventory_receipts_dispatch_id", table_name="inventory_receipts")
    op.drop_index("ix_inventory_receipts_shipment_id", table_name="inventory_receipts")
    op.drop_index("ix_inventory_receipts_purchase_order_id", table_name="inventory_receipts")
    op.drop_constraint("fk_inventory_receipts_dispatch", "inventory_receipts", type_="foreignkey")
    op.drop_constraint("fk_inventory_receipts_shipment", "inventory_receipts", type_="foreignkey")
    op.drop_constraint("fk_inventory_receipts_purchase_order", "inventory_receipts", type_="foreignkey")
    op.drop_column("inventory_receipts", "dispatch_id")
    op.drop_column("inventory_receipts", "shipment_id")
    op.drop_column("inventory_receipts", "purchase_order_id")

    op.drop_index("ix_purchase_order_email_attempts_status_created", table_name="purchase_order_email_attempts")
    op.drop_index("ix_purchase_order_email_attempts_po_created", table_name="purchase_order_email_attempts")
    op.drop_table("purchase_order_email_attempts")

    op.drop_index("ix_shipment_activities_created_id", table_name="shipment_activities")
    op.drop_index("ix_shipment_activities_po_created", table_name="shipment_activities")
    op.drop_index("ix_shipment_activities_shipment_created", table_name="shipment_activities")
    op.drop_table("shipment_activities")

    op.drop_index("ix_shipments_created_id", table_name="shipments")
    op.drop_index("ix_shipments_status_eta", table_name="shipments")
    op.drop_index("ix_shipments_po_id", table_name="shipments")
    op.drop_table("shipments")

    op.drop_index("ix_purchase_order_dispatches_created_id", table_name="purchase_order_dispatches")
    op.drop_index("ix_purchase_order_dispatches_dispatch_date", table_name="purchase_order_dispatches")
    op.drop_index("ix_purchase_order_dispatches_line_id", table_name="purchase_order_dispatches")
    op.drop_index("ix_purchase_order_dispatches_po_id", table_name="purchase_order_dispatches")
    op.drop_table("purchase_order_dispatches")

    op.drop_index("ix_purchase_order_lines_item_id", table_name="purchase_order_lines")
    op.drop_index("ix_purchase_order_lines_po_id", table_name="purchase_order_lines")
    op.drop_table("purchase_order_lines")

    op.drop_index("ix_purchase_orders_created_id", table_name="purchase_orders")
    op.drop_index("ix_purchase_orders_status_created", table_name="purchase_orders")
    op.drop_index("ix_purchase_orders_requester_created", table_name="purchase_orders")
    op.drop_table("purchase_orders")
