"""Shipment warehouse-arrival and physical receipt/allocation correction.

Revision ID: 20260910_0026
Revises: 20260909_0025

Compatibility-safe changes only:
- physical Warehouse Receipt no longer requires lot metadata
- inbound receipt lines can point to their physical Warehouse Receipt projection

Batch/MFG/EXP continue to live in normalized inbound_receipt_batches and are
created later from Pending Allocation. Existing legacy RCV rows remain valid.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260910_0026"
down_revision: Union[str, Sequence[str], None] = "20260909_0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("inbound_receipt_lines", sa.Column("warehouse_receipt_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_inbound_receipt_lines_warehouse_receipt",
        "inbound_receipt_lines",
        "warehouse_receipts",
        ["warehouse_receipt_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_inbound_receipt_lines_warehouse_receipt",
        "inbound_receipt_lines",
        ["warehouse_receipt_id"],
    )

    # New physical receipt rows deliberately have no lot identity. Historical
    # rows retain their existing batch/date values unchanged.
    op.drop_constraint("ck_warehouse_receipts_lot_dates", "warehouse_receipts", type_="check")
    op.alter_column("warehouse_receipts", "batch", existing_type=sa.String(length=128), nullable=True)
    op.alter_column("warehouse_receipts", "mfg_date", existing_type=sa.Date(), nullable=True)
    op.alter_column("warehouse_receipts", "exp_date", existing_type=sa.Date(), nullable=True)
    op.create_check_constraint(
        "ck_warehouse_receipts_lot_dates",
        "warehouse_receipts",
        "((batch IS NULL AND mfg_date IS NULL AND exp_date IS NULL) OR "
        "(batch IS NOT NULL AND mfg_date IS NOT NULL AND exp_date IS NOT NULL AND exp_date > mfg_date))",
    )


def downgrade() -> None:
    # New lot-less RCV rows cannot satisfy the historical NOT NULL schema.
    # Populate a non-stock compatibility marker only for downgrade safety.
    op.execute(
        "UPDATE warehouse_receipts SET batch='PENDING-BATCH', "
        "mfg_date=COALESCE(mfg_date, created_at::date - INTERVAL '1 day'), "
        "exp_date=COALESCE(exp_date, created_at::date + INTERVAL '1 day') "
        "WHERE batch IS NULL OR mfg_date IS NULL OR exp_date IS NULL"
    )
    op.drop_constraint("ck_warehouse_receipts_lot_dates", "warehouse_receipts", type_="check")
    op.alter_column("warehouse_receipts", "exp_date", existing_type=sa.Date(), nullable=False)
    op.alter_column("warehouse_receipts", "mfg_date", existing_type=sa.Date(), nullable=False)
    op.alter_column("warehouse_receipts", "batch", existing_type=sa.String(length=128), nullable=False)
    op.create_check_constraint("ck_warehouse_receipts_lot_dates", "warehouse_receipts", "exp_date > mfg_date")

    op.drop_index("ix_inbound_receipt_lines_warehouse_receipt", table_name="inbound_receipt_lines")
    op.drop_constraint("fk_inbound_receipt_lines_warehouse_receipt", "inbound_receipt_lines", type_="foreignkey")
    op.drop_column("inbound_receipt_lines", "warehouse_receipt_id")
