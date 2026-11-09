"""add normalized invoice header and lines

Revision ID: 20260930_0074
Revises: 20260928_0073
Create Date: 2026-09-30

Additive Invoice module migration.  Existing Procurement, Operations, Item, User,
and Inventory tables remain authoritative and are not recreated.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260930_0074"
down_revision = "20260928_0073"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "invoices",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("invoice_number", sa.String(length=160), nullable=False),
        sa.Column("invoice_number_norm", sa.String(length=160), nullable=False),
        sa.Column("receipt", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("asn_number", sa.String(length=160), nullable=True),
        sa.Column("gr_number", sa.String(length=160), nullable=True),
        sa.Column("sus_number", sa.String(length=160), nullable=True),
        sa.Column("paid", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="ACTIVE", nullable=False),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("cancelled_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("invoice_number_norm = upper(btrim(invoice_number))", name="ck_invoices_number_norm"),
        sa.CheckConstraint("status IN ('ACTIVE','CANCELLED')", name="ck_invoices_status"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["cancelled_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("invoice_number_norm", name="uq_invoices_number_norm"),
    )
    op.create_index("ix_invoices_created_id", "invoices", ["created_at", "id"])
    op.create_index("ix_invoices_status_created", "invoices", ["status", "created_at", "id"])
    op.create_index("ix_invoices_paid_created", "invoices", ["paid", "created_at", "id"])
    op.create_index("ix_invoices_receipt_created", "invoices", ["receipt", "created_at", "id"])

    op.create_table(
        "invoice_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("invoice_id", sa.BigInteger(), nullable=False),
        sa.Column("operations_order_id", sa.BigInteger(), nullable=False),
        sa.Column("operations_order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_order_id", sa.BigInteger(), nullable=True),
        sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=True),
        sa.Column("invoice_qty", sa.BigInteger(), nullable=False),
        sa.Column("unit_price", sa.Numeric(18, 3), nullable=False),
        sa.Column("line_value", sa.Numeric(22, 3), nullable=False),
        sa.Column("tender_snapshot", sa.String(length=180), nullable=True),
        sa.Column("hospital_store_snapshot", sa.String(length=300), nullable=True),
        sa.Column("sales_rep_user_id", sa.BigInteger(), nullable=True),
        sa.Column("sales_rep_name_snapshot", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("invoice_qty > 0", name="ck_invoice_lines_qty_positive"),
        sa.CheckConstraint("unit_price >= 0", name="ck_invoice_lines_unit_price_nonnegative"),
        sa.CheckConstraint("line_value >= 0", name="ck_invoice_lines_value_nonnegative"),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["operations_order_id"], ["operations_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["operations_order_line_id"], ["operations_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_line_id"], ["purchase_order_lines.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["sales_rep_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_invoice_lines_invoice", "invoice_lines", ["invoice_id", "id"])
    op.create_index("ix_invoice_lines_operations_order", "invoice_lines", ["operations_order_id", "id"])
    op.create_index("ix_invoice_lines_operations_line", "invoice_lines", ["operations_order_line_id", "id"])
    op.create_index("ix_invoice_lines_item", "invoice_lines", ["item_id", "id"])
    op.create_index("ix_invoice_lines_sales_rep", "invoice_lines", ["sales_rep_user_id", "id"])
    op.create_index("ix_invoice_lines_procurement_po", "invoice_lines", ["purchase_order_id", "id"])
    op.create_index("ix_invoice_lines_procurement_line", "invoice_lines", ["purchase_order_line_id", "id"])


def downgrade() -> None:
    op.drop_index("ix_invoice_lines_procurement_line", table_name="invoice_lines")
    op.drop_index("ix_invoice_lines_procurement_po", table_name="invoice_lines")
    op.drop_index("ix_invoice_lines_sales_rep", table_name="invoice_lines")
    op.drop_index("ix_invoice_lines_item", table_name="invoice_lines")
    op.drop_index("ix_invoice_lines_operations_line", table_name="invoice_lines")
    op.drop_index("ix_invoice_lines_operations_order", table_name="invoice_lines")
    op.drop_index("ix_invoice_lines_invoice", table_name="invoice_lines")
    op.drop_table("invoice_lines")
    op.drop_index("ix_invoices_receipt_created", table_name="invoices")
    op.drop_index("ix_invoices_paid_created", table_name="invoices")
    op.drop_index("ix_invoices_status_created", table_name="invoices")
    op.drop_index("ix_invoices_created_id", table_name="invoices")
    op.drop_table("invoices")
