"""add SFDA clearance status to existing shipment/receipt/inventory lineage

Revision ID: 20260918_0062
Revises: 20260918_0061

No standalone SFDA table is created. Historical usable warehouse/inventory stock
is backfilled as CLEARED to preserve existing operational behavior.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260918_0062"
down_revision = "20260918_0061"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("shipments", sa.Column("sfda_status", sa.String(length=16), nullable=True))
    op.create_check_constraint("ck_shipments_sfda_status", "shipments", "sfda_status IS NULL OR sfda_status IN ('CLEARED','PENDING')")

    op.add_column("warehouse_receipts", sa.Column("sfda_status", sa.String(length=16), nullable=True))
    op.execute("UPDATE warehouse_receipts SET sfda_status = 'CLEARED' WHERE sfda_status IS NULL")
    op.alter_column("warehouse_receipts", "sfda_status", existing_type=sa.String(length=16), nullable=False)
    op.create_check_constraint("ck_warehouse_receipts_sfda_status", "warehouse_receipts", "sfda_status IN ('CLEARED','PENDING')")

    op.add_column("inventory_receipts", sa.Column("sfda_status", sa.String(length=16), nullable=True))
    op.execute("UPDATE inventory_receipts SET sfda_status = 'CLEARED' WHERE sfda_status IS NULL")
    op.alter_column("inventory_receipts", "sfda_status", existing_type=sa.String(length=16), nullable=False)
    op.create_check_constraint("ck_inventory_receipts_sfda_status", "inventory_receipts", "sfda_status IN ('CLEARED','PENDING')")
    op.create_index("ix_inventory_receipts_sfda_status", "inventory_receipts", ["sfda_status"], unique=False)


def downgrade():
    op.drop_index("ix_inventory_receipts_sfda_status", table_name="inventory_receipts")
    op.drop_constraint("ck_inventory_receipts_sfda_status", "inventory_receipts", type_="check")
    op.drop_column("inventory_receipts", "sfda_status")
    op.drop_constraint("ck_warehouse_receipts_sfda_status", "warehouse_receipts", type_="check")
    op.drop_column("warehouse_receipts", "sfda_status")
    op.drop_constraint("ck_shipments_sfda_status", "shipments", type_="check")
    op.drop_column("shipments", "sfda_status")
