"""phase 5 warehouse receiving and inventory traceability

Revision ID: 20260908_0013
Revises: 20260908_0012
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260908_0013"
down_revision: Union[str, Sequence[str], None] = "20260908_0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Phase 4 already created warehouse_receipts for forward compatibility.
    # Phase 5 activates that table and adds reverse numeric traceability from
    # Inventory / Stock Activity without changing or deleting Phase 1-4 data.
    op.add_column("inventory_receipts", sa.Column("warehouse_receipt_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_inventory_receipts_warehouse_receipt",
        "inventory_receipts",
        "warehouse_receipts",
        ["warehouse_receipt_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_inventory_receipts_warehouse_receipt_id",
        "inventory_receipts",
        ["warehouse_receipt_id"],
        unique=False,
    )

    op.add_column("stock_activities", sa.Column("dispatch_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_stock_activities_dispatch",
        "stock_activities",
        "purchase_order_dispatches",
        ["dispatch_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_stock_activities_dispatch_id",
        "stock_activities",
        ["dispatch_id"],
        unique=False,
    )

    op.add_column("stock_activities", sa.Column("warehouse_receipt_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_stock_activities_warehouse_receipt",
        "stock_activities",
        "warehouse_receipts",
        ["warehouse_receipt_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_stock_activities_warehouse_receipt_id",
        "stock_activities",
        ["warehouse_receipt_id"],
        unique=False,
    )

    # Existing Phase 4 receipt history is backfilled so old linked Inventory and
    # Stock Activity records immediately gain the same Phase 5 traceability.
    op.execute(
        "UPDATE inventory_receipts AS ir "
        "SET warehouse_receipt_id = wr.id "
        "FROM warehouse_receipts AS wr "
        "WHERE wr.inventory_receipt_id = ir.id "
        "AND ir.warehouse_receipt_id IS NULL"
    )
    op.execute(
        "UPDATE stock_activities AS sa "
        "SET dispatch_id = ir.dispatch_id "
        "FROM inventory_receipts AS ir "
        "WHERE ir.id = sa.inventory_receipt_id "
        "AND sa.dispatch_id IS NULL "
        "AND ir.dispatch_id IS NOT NULL"
    )
    op.execute(
        "UPDATE stock_activities AS sa "
        "SET warehouse_receipt_id = wr.id "
        "FROM warehouse_receipts AS wr "
        "WHERE wr.inventory_receipt_id = sa.inventory_receipt_id "
        "AND sa.warehouse_receipt_id IS NULL"
    )

    # Purposeful Warehouse Receipt indexes for large receiving queues/history.
    op.create_index("ix_warehouse_receipts_dispatch_id", "warehouse_receipts", ["dispatch_id"], unique=False)
    op.create_index("ix_warehouse_receipts_created_id", "warehouse_receipts", ["created_at", "id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_warehouse_receipts_created_id", table_name="warehouse_receipts")
    op.drop_index("ix_warehouse_receipts_dispatch_id", table_name="warehouse_receipts")

    op.drop_index("ix_stock_activities_warehouse_receipt_id", table_name="stock_activities")
    op.drop_constraint("fk_stock_activities_warehouse_receipt", "stock_activities", type_="foreignkey")
    op.drop_column("stock_activities", "warehouse_receipt_id")

    op.drop_index("ix_stock_activities_dispatch_id", table_name="stock_activities")
    op.drop_constraint("fk_stock_activities_dispatch", "stock_activities", type_="foreignkey")
    op.drop_column("stock_activities", "dispatch_id")

    op.drop_index("ix_inventory_receipts_warehouse_receipt_id", table_name="inventory_receipts")
    op.drop_constraint("fk_inventory_receipts_warehouse_receipt", "inventory_receipts", type_="foreignkey")
    op.drop_column("inventory_receipts", "warehouse_receipt_id")
