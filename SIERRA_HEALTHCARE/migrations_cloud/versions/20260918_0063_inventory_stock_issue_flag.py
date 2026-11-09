"""add controlled stock issue flag to existing Inventory receipt lineage

Revision ID: 20260918_0063
Revises: 20260918_0062

No standalone batch/quarantine table is created. The issue state belongs to the
existing canonical InventoryReceipt stock lot so all location splits inherit it.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260918_0063"
down_revision = "20260918_0062"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("inventory_receipts", sa.Column("stock_issue_status", sa.String(length=16), nullable=True))
    op.add_column("inventory_receipts", sa.Column("stock_issue_reason", sa.Text(), nullable=True))
    op.execute("UPDATE inventory_receipts SET stock_issue_status = 'CLEAR' WHERE stock_issue_status IS NULL")
    op.alter_column("inventory_receipts", "stock_issue_status", existing_type=sa.String(length=16), nullable=False, server_default="CLEAR")
    op.create_check_constraint(
        "ck_inventory_receipts_stock_issue_status",
        "inventory_receipts",
        "stock_issue_status IN ('CLEAR','ACTIVE','RESOLVED')",
    )
    op.create_index("ix_inventory_receipts_stock_issue_status", "inventory_receipts", ["stock_issue_status"], unique=False)


def downgrade():
    op.drop_index("ix_inventory_receipts_stock_issue_status", table_name="inventory_receipts")
    op.drop_constraint("ck_inventory_receipts_stock_issue_status", "inventory_receipts", type_="check")
    op.drop_column("inventory_receipts", "stock_issue_reason")
    op.drop_column("inventory_receipts", "stock_issue_status")
