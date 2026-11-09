"""multi-product dispatch and shipment lines

Revision ID: 20260909_0022
Revises: 20260909_0021
Create Date: 2026-09-09
"""
from typing import Sequence, Union
import sqlalchemy as sa
from alembic import op

revision: str = "20260909_0022"
down_revision: Union[str, Sequence[str], None] = "20260909_0021"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "purchase_order_dispatch_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("dispatch_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("dispatched_qty", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("dispatched_qty > 0", name="ck_po_dispatch_lines_qty_positive"),
        sa.ForeignKeyConstraint(["dispatch_id"], ["purchase_order_dispatches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["purchase_order_line_id"], ["purchase_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dispatch_id", "purchase_order_line_id", name="uq_po_dispatch_lines_dispatch_po_line"),
    )
    op.create_index("ix_po_dispatch_lines_dispatch_id", "purchase_order_dispatch_lines", ["dispatch_id"])
    op.create_index("ix_po_dispatch_lines_po_line_id", "purchase_order_dispatch_lines", ["purchase_order_line_id"])
    op.create_index("ix_po_dispatch_lines_item_id", "purchase_order_dispatch_lines", ["item_id"])

    # Preserve every historical DSP exactly, represented naturally as one line.
    op.execute(
        "INSERT INTO purchase_order_dispatch_lines "
        "(dispatch_id,purchase_order_line_id,item_id,dispatched_qty,created_at,updated_at) "
        "SELECT d.id,d.purchase_order_line_id,pol.item_id,d.dispatched_qty,d.created_at,d.updated_at "
        "FROM purchase_order_dispatches d JOIN purchase_order_lines pol ON pol.id=d.purchase_order_line_id"
    )

    op.create_table(
        "shipment_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("shipment_id", sa.BigInteger(), nullable=False),
        sa.Column("dispatch_line_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("shipped_qty", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("shipped_qty > 0", name="ck_shipment_lines_qty_positive"),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dispatch_line_id"], ["purchase_order_dispatch_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_line_id"], ["purchase_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dispatch_line_id", name="uq_shipment_lines_dispatch_line"),
        sa.UniqueConstraint("shipment_id", "purchase_order_line_id", name="uq_shipment_lines_shipment_po_line"),
    )
    op.create_index("ix_shipment_lines_shipment_id", "shipment_lines", ["shipment_id"])
    op.create_index("ix_shipment_lines_po_line_id", "shipment_lines", ["purchase_order_line_id"])
    op.create_index("ix_shipment_lines_item_id", "shipment_lines", ["item_id"])

    op.execute(
        "INSERT INTO shipment_lines "
        "(shipment_id,dispatch_line_id,purchase_order_line_id,item_id,shipped_qty,created_at,updated_at) "
        "SELECT s.id,dl.id,dl.purchase_order_line_id,dl.item_id,s.shipped_qty,s.created_at,s.updated_at "
        "FROM shipments s JOIN purchase_order_dispatch_lines dl ON dl.dispatch_id=s.dispatch_id"
    )

    op.add_column("warehouse_receipts", sa.Column("shipment_line_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_warehouse_receipts_shipment_line_id", "warehouse_receipts", "shipment_lines", ["shipment_line_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_warehouse_receipts_shipment_line_created", "warehouse_receipts", ["shipment_line_id", "created_at"])
    # Historical receipts belong to one-line historical Shipments.
    op.execute(
        "UPDATE warehouse_receipts wr SET shipment_line_id=sl.id "
        "FROM shipment_lines sl WHERE sl.shipment_id=wr.shipment_id AND wr.shipment_line_id IS NULL"
    )

def downgrade() -> None:
    op.drop_index("ix_warehouse_receipts_shipment_line_created", table_name="warehouse_receipts")
    op.drop_constraint("fk_warehouse_receipts_shipment_line_id", "warehouse_receipts", type_="foreignkey")
    op.drop_column("warehouse_receipts", "shipment_line_id")
    op.drop_index("ix_shipment_lines_item_id", table_name="shipment_lines")
    op.drop_index("ix_shipment_lines_po_line_id", table_name="shipment_lines")
    op.drop_index("ix_shipment_lines_shipment_id", table_name="shipment_lines")
    op.drop_table("shipment_lines")
    op.drop_index("ix_po_dispatch_lines_item_id", table_name="purchase_order_dispatch_lines")
    op.drop_index("ix_po_dispatch_lines_po_line_id", table_name="purchase_order_dispatch_lines")
    op.drop_index("ix_po_dispatch_lines_dispatch_id", table_name="purchase_order_dispatch_lines")
    op.drop_table("purchase_order_dispatch_lines")
