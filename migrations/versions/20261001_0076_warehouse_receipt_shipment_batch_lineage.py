"""warehouse receipt shipment batch lineage

Revision ID: 20261001_0076
Revises: 20261001_0075
Create Date: 2026-10-01

Additive correction only. Existing Shipment/Warehouse/Inventory rows are preserved.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261001_0076"
down_revision = "20261001_0075"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "warehouse_receipts",
        sa.Column("shipment_line_batch_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_warehouse_receipts_shipment_line_batch",
        "warehouse_receipts",
        "shipment_line_batches",
        ["shipment_line_batch_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_warehouse_receipts_shipment_line_batch",
        "warehouse_receipts",
        ["shipment_line_batch_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_warehouse_receipts_shipment_line_batch", table_name="warehouse_receipts")
    op.drop_constraint("fk_warehouse_receipts_shipment_line_batch", "warehouse_receipts", type_="foreignkey")
    op.drop_column("warehouse_receipts", "shipment_line_batch_id")
