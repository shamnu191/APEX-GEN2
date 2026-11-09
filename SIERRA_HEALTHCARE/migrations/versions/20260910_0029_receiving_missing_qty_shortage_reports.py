"""Receiving Missing Qty and Warehouse Shortage Report.

Revision ID: 20260910_0029
Revises: 20260910_0028

Safe additive receiving correction only:
- Damage remains optional and defaults to zero at the application layer.
- Physical receipt accounting becomes Good + Damage + Missing.
- Missing Qty is persisted separately from Damage and never becomes Inventory.
- A normalized Warehouse shortage history records Purchase and Direct shortages.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260910_0029"
down_revision: Union[str, Sequence[str], None] = "20260910_0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "warehouse_receipts",
        sa.Column("missing_qty", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
    )
    op.create_check_constraint(
        "ck_warehouse_receipts_missing_nonnegative",
        "warehouse_receipts",
        "missing_qty >= 0",
    )
    op.create_check_constraint(
        "ck_warehouse_receipts_good_missing_within_accounted",
        "warehouse_receipts",
        "accepted_qty + missing_qty <= received_qty",
    )

    op.add_column(
        "inbound_receipt_lines",
        sa.Column("missing_qty", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
    )
    op.create_check_constraint(
        "ck_inbound_receipt_lines_missing_nonnegative",
        "inbound_receipt_lines",
        "missing_qty >= 0",
    )
    op.drop_constraint("ck_inbound_receipt_lines_accounting", "inbound_receipt_lines", type_="check")
    op.create_check_constraint(
        "ck_inbound_receipt_lines_accounting",
        "inbound_receipt_lines",
        "received_qty = good_qty + damage_qty + missing_qty",
    )

    op.create_table(
        "warehouse_shortage_reports",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("shortage_ref", sa.String(length=32), nullable=False),
        sa.Column("source_type", sa.String(length=20), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=True),
        sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=True),
        sa.Column("dispatch_id", sa.BigInteger(), nullable=True),
        sa.Column("shipment_id", sa.BigInteger(), nullable=True),
        sa.Column("shipment_line_id", sa.BigInteger(), nullable=True),
        sa.Column("warehouse_receipt_id", sa.BigInteger(), nullable=True),
        sa.Column("inbound_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("inbound_receipt_line_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("expected_qty", sa.BigInteger(), nullable=False),
        sa.Column("good_qty", sa.BigInteger(), nullable=False),
        sa.Column("damage_qty", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("missing_qty", sa.BigInteger(), nullable=False),
        sa.Column("recorded_by", sa.BigInteger(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("source_type IN ('PURCHASE','DIRECT')", name="ck_warehouse_shortage_reports_source_type"),
        sa.CheckConstraint("expected_qty > 0", name="ck_warehouse_shortage_reports_expected_positive"),
        sa.CheckConstraint("good_qty >= 0", name="ck_warehouse_shortage_reports_good_nonnegative"),
        sa.CheckConstraint("damage_qty >= 0", name="ck_warehouse_shortage_reports_damage_nonnegative"),
        sa.CheckConstraint("missing_qty > 0", name="ck_warehouse_shortage_reports_missing_positive"),
        sa.CheckConstraint("good_qty + damage_qty + missing_qty <= expected_qty", name="ck_warehouse_shortage_reports_accounting"),
        sa.CheckConstraint(
            "(source_type = 'PURCHASE' AND warehouse_receipt_id IS NOT NULL AND shipment_id IS NOT NULL AND shipment_line_id IS NOT NULL AND dispatch_id IS NOT NULL AND purchase_order_id IS NOT NULL AND purchase_order_line_id IS NOT NULL) "
            "OR (source_type = 'DIRECT' AND warehouse_receipt_id IS NULL AND shipment_id IS NULL AND shipment_line_id IS NULL AND dispatch_id IS NULL AND purchase_order_id IS NULL AND purchase_order_line_id IS NULL)",
            name="ck_warehouse_shortage_reports_source_roots",
        ),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_line_id"], ["purchase_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dispatch_id"], ["purchase_order_dispatches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["shipment_line_id"], ["shipment_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["warehouse_receipt_id"], ["warehouse_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inbound_receipt_id"], ["inbound_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inbound_receipt_line_id"], ["inbound_receipt_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["recorded_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("shortage_ref", name="uq_warehouse_shortage_reports_ref"),
        sa.UniqueConstraint("warehouse_receipt_id", name="uq_warehouse_shortage_reports_receipt"),
        sa.UniqueConstraint("inbound_receipt_line_id", name="uq_warehouse_shortage_reports_inbound_line"),
    )
    op.create_index("ix_warehouse_shortage_reports_source_created", "warehouse_shortage_reports", ["source_type", "created_at", "id"])
    op.create_index("ix_warehouse_shortage_reports_po_created", "warehouse_shortage_reports", ["purchase_order_id", "created_at"])
    op.create_index("ix_warehouse_shortage_reports_shipment_line", "warehouse_shortage_reports", ["shipment_line_id"])
    op.create_index("ix_warehouse_shortage_reports_inbound_line", "warehouse_shortage_reports", ["inbound_receipt_line_id"])
    op.create_index("ix_warehouse_shortage_reports_item_created", "warehouse_shortage_reports", ["item_id", "created_at"])
    op.create_index("ix_warehouse_shortage_reports_created_id", "warehouse_shortage_reports", ["created_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_warehouse_shortage_reports_created_id", table_name="warehouse_shortage_reports")
    op.drop_index("ix_warehouse_shortage_reports_item_created", table_name="warehouse_shortage_reports")
    op.drop_index("ix_warehouse_shortage_reports_inbound_line", table_name="warehouse_shortage_reports")
    op.drop_index("ix_warehouse_shortage_reports_shipment_line", table_name="warehouse_shortage_reports")
    op.drop_index("ix_warehouse_shortage_reports_po_created", table_name="warehouse_shortage_reports")
    op.drop_index("ix_warehouse_shortage_reports_source_created", table_name="warehouse_shortage_reports")
    op.drop_table("warehouse_shortage_reports")

    # Preserve physical-accounting totals when downgrading to the old model by
    # folding Missing into the legacy Damage bucket before removing the column.
    op.execute("UPDATE inbound_receipt_lines SET damage_qty = damage_qty + missing_qty WHERE missing_qty > 0")
    op.drop_constraint("ck_inbound_receipt_lines_accounting", "inbound_receipt_lines", type_="check")
    op.drop_constraint("ck_inbound_receipt_lines_missing_nonnegative", "inbound_receipt_lines", type_="check")
    op.drop_column("inbound_receipt_lines", "missing_qty")
    op.create_check_constraint(
        "ck_inbound_receipt_lines_accounting",
        "inbound_receipt_lines",
        "received_qty = good_qty + damage_qty",
    )

    op.drop_constraint("ck_warehouse_receipts_good_missing_within_accounted", "warehouse_receipts", type_="check")
    op.drop_constraint("ck_warehouse_receipts_missing_nonnegative", "warehouse_receipts", type_="check")
    op.drop_column("warehouse_receipts", "missing_qty")
