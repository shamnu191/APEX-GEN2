"""Shipment handover and Direct physical receipt damage linkage.

Revision ID: 20260910_0028
Revises: 20260910_0027

Safe additive/compatibility changes only:
- existing warehouse_damage_reports can also represent Direct Receipt damage
- Direct damage links to the normalized inbound_receipt_line instead of fake PO/Shipment roots
- historical purchase damage rows keep their existing PO/Dispatch/Shipment/RCV relationships
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260910_0028"
down_revision: Union[str, Sequence[str], None] = "20260910_0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("warehouse_damage_reports", "purchase_order_id", existing_type=sa.BigInteger(), nullable=True)
    op.alter_column("warehouse_damage_reports", "dispatch_id", existing_type=sa.BigInteger(), nullable=True)
    op.alter_column("warehouse_damage_reports", "shipment_id", existing_type=sa.BigInteger(), nullable=True)
    op.alter_column("warehouse_damage_reports", "warehouse_receipt_id", existing_type=sa.BigInteger(), nullable=True)
    op.add_column("warehouse_damage_reports", sa.Column("inbound_receipt_line_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_warehouse_damage_reports_inbound_line",
        "warehouse_damage_reports",
        "inbound_receipt_lines",
        ["inbound_receipt_line_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_warehouse_damage_reports_inbound_line",
        "warehouse_damage_reports",
        ["inbound_receipt_line_id"],
    )
    op.create_index(
        "ix_warehouse_damage_reports_inbound_line",
        "warehouse_damage_reports",
        ["inbound_receipt_line_id"],
    )
    op.create_check_constraint(
        "ck_warehouse_damage_reports_source_link",
        "warehouse_damage_reports",
        "warehouse_receipt_id IS NOT NULL OR inbound_receipt_line_id IS NOT NULL",
    )


def downgrade() -> None:
    # Direct damage rows have no legitimate PO/Shipment root and cannot be forced
    # into the historical purchase-only schema. Remove only those Direct-source
    # damage rows before restoring the old NOT NULL columns.
    op.execute(
        "DELETE FROM warehouse_damage_reports "
        "WHERE warehouse_receipt_id IS NULL AND inbound_receipt_line_id IS NOT NULL"
    )
    op.drop_constraint("ck_warehouse_damage_reports_source_link", "warehouse_damage_reports", type_="check")
    op.drop_index("ix_warehouse_damage_reports_inbound_line", table_name="warehouse_damage_reports")
    op.drop_constraint("uq_warehouse_damage_reports_inbound_line", "warehouse_damage_reports", type_="unique")
    op.drop_constraint("fk_warehouse_damage_reports_inbound_line", "warehouse_damage_reports", type_="foreignkey")
    op.drop_column("warehouse_damage_reports", "inbound_receipt_line_id")
    op.alter_column("warehouse_damage_reports", "warehouse_receipt_id", existing_type=sa.BigInteger(), nullable=False)
    op.alter_column("warehouse_damage_reports", "shipment_id", existing_type=sa.BigInteger(), nullable=False)
    op.alter_column("warehouse_damage_reports", "dispatch_id", existing_type=sa.BigInteger(), nullable=False)
    op.alter_column("warehouse_damage_reports", "purchase_order_id", existing_type=sa.BigInteger(), nullable=False)
