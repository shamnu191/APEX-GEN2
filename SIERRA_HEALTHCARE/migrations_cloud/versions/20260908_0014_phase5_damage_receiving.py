"""phase 5 damage receiving and quantity accounting

Revision ID: 20260908_0014
Revises: 20260908_0013
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260908_0014"
down_revision: Union[str, Sequence[str], None] = "20260908_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep warehouse_receipts.received_qty as the backward-compatible
    # accounted quantity (accepted + damaged). Add accepted quantity and lot
    # fields so an all-damaged receipt can still retain receiving details even
    # when no usable Inventory row is created.
    op.add_column("warehouse_receipts", sa.Column("accepted_qty", sa.BigInteger(), nullable=True))
    op.add_column("warehouse_receipts", sa.Column("batch", sa.String(length=128), nullable=True))
    op.add_column("warehouse_receipts", sa.Column("mfg_date", sa.Date(), nullable=True))
    op.add_column("warehouse_receipts", sa.Column("exp_date", sa.Date(), nullable=True))

    op.execute(
        "UPDATE warehouse_receipts AS wr "
        "SET accepted_qty = wr.received_qty, "
        "    batch = ir.batch, mfg_date = ir.mfg_date, exp_date = ir.exp_date "
        "FROM inventory_receipts AS ir "
        "WHERE ir.id = wr.inventory_receipt_id"
    )
    # Defensive fallback for any pre-Phase-5 historical row whose linked INV
    # was already unavailable. These values preserve upgradeability and can be
    # corrected later through an audited receiving correction workflow.
    op.execute("UPDATE warehouse_receipts SET accepted_qty = received_qty WHERE accepted_qty IS NULL")
    op.execute("UPDATE warehouse_receipts SET batch = 'HISTORICAL' WHERE batch IS NULL")
    op.execute("UPDATE warehouse_receipts SET mfg_date = DATE '1900-01-01' WHERE mfg_date IS NULL")
    op.execute("UPDATE warehouse_receipts SET exp_date = DATE '2999-12-31' WHERE exp_date IS NULL")

    op.alter_column("warehouse_receipts", "accepted_qty", existing_type=sa.BigInteger(), nullable=False)
    op.alter_column("warehouse_receipts", "batch", existing_type=sa.String(length=128), nullable=False)
    op.alter_column("warehouse_receipts", "mfg_date", existing_type=sa.Date(), nullable=False)
    op.alter_column("warehouse_receipts", "exp_date", existing_type=sa.Date(), nullable=False)
    op.alter_column("warehouse_receipts", "inventory_receipt_id", existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint(
        "ck_warehouse_receipts_accepted_nonnegative",
        "warehouse_receipts",
        "accepted_qty >= 0",
    )
    op.create_check_constraint(
        "ck_warehouse_receipts_accepted_within_accounted",
        "warehouse_receipts",
        "accepted_qty <= received_qty",
    )
    op.create_check_constraint(
        "ck_warehouse_receipts_lot_dates",
        "warehouse_receipts",
        "exp_date > mfg_date",
    )

    op.create_table(
        "warehouse_damage_reports",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("damage_ref", sa.String(length=32), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=False),
        sa.Column("dispatch_id", sa.BigInteger(), nullable=False),
        sa.Column("shipment_id", sa.BigInteger(), nullable=False),
        sa.Column("warehouse_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("damage_qty", sa.BigInteger(), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=False),
        sa.Column("reported_by", sa.BigInteger(), nullable=True),
        sa.Column("reported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dispatch_id"], ["purchase_order_dispatches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["warehouse_receipt_id"], ["warehouse_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reported_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("damage_ref", name="uq_warehouse_damage_reports_ref"),
        sa.UniqueConstraint("warehouse_receipt_id", name="uq_warehouse_damage_reports_receipt"),
        sa.CheckConstraint("damage_qty > 0", name="ck_warehouse_damage_reports_qty_positive"),
        sa.CheckConstraint("btrim(remarks) <> ''", name="ck_warehouse_damage_reports_remarks_not_blank"),
    )
    op.create_index("ix_warehouse_damage_reports_po_created", "warehouse_damage_reports", ["purchase_order_id", "created_at"], unique=False)
    op.create_index("ix_warehouse_damage_reports_dispatch_id", "warehouse_damage_reports", ["dispatch_id"], unique=False)
    op.create_index("ix_warehouse_damage_reports_shipment_id", "warehouse_damage_reports", ["shipment_id"], unique=False)
    op.create_index("ix_warehouse_damage_reports_receipt_id", "warehouse_damage_reports", ["warehouse_receipt_id"], unique=False)
    op.create_index("ix_warehouse_damage_reports_item_id", "warehouse_damage_reports", ["item_id"], unique=False)
    op.create_index("ix_warehouse_damage_reports_created_id", "warehouse_damage_reports", ["created_at", "id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_warehouse_damage_reports_created_id", table_name="warehouse_damage_reports")
    op.drop_index("ix_warehouse_damage_reports_item_id", table_name="warehouse_damage_reports")
    op.drop_index("ix_warehouse_damage_reports_receipt_id", table_name="warehouse_damage_reports")
    op.drop_index("ix_warehouse_damage_reports_shipment_id", table_name="warehouse_damage_reports")
    op.drop_index("ix_warehouse_damage_reports_dispatch_id", table_name="warehouse_damage_reports")
    op.drop_index("ix_warehouse_damage_reports_po_created", table_name="warehouse_damage_reports")
    op.drop_table("warehouse_damage_reports")

    op.drop_constraint("ck_warehouse_receipts_lot_dates", "warehouse_receipts", type_="check")
    op.drop_constraint("ck_warehouse_receipts_accepted_within_accounted", "warehouse_receipts", type_="check")
    op.drop_constraint("ck_warehouse_receipts_accepted_nonnegative", "warehouse_receipts", type_="check")
    # Downgrade to the Phase 5.0 contract is possible only when every receipt
    # still has an Inventory row (damage-only receipts intentionally do not).
    op.alter_column("warehouse_receipts", "inventory_receipt_id", existing_type=sa.BigInteger(), nullable=False)
    op.drop_column("warehouse_receipts", "exp_date")
    op.drop_column("warehouse_receipts", "mfg_date")
    op.drop_column("warehouse_receipts", "batch")
    op.drop_column("warehouse_receipts", "accepted_qty")
