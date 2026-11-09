"""invoice payment date and normalized shipment line batches

Revision ID: 20261001_0075
Revises: 20260930_0074
Create Date: 2026-10-01

Additive follow-up only. Existing Invoice/Shipment/Procurement tables are preserved.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261001_0075"
down_revision = "20260930_0074"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("invoices", sa.Column("payment_date", sa.Date(), nullable=True))
    op.create_index("ix_invoices_payment_date", "invoices", ["payment_date", "id"])
    op.create_table(
        "shipment_line_batches",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("shipment_line_id", sa.BigInteger(), nullable=False),
        sa.Column("batch_number", sa.String(length=128), nullable=False),
        sa.Column("mfg_date", sa.Date(), nullable=False),
        sa.Column("exp_date", sa.Date(), nullable=False),
        sa.Column("qty", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("qty > 0", name="ck_shipment_line_batches_qty_positive"),
        sa.CheckConstraint("exp_date > mfg_date", name="ck_shipment_line_batches_dates"),
        sa.ForeignKeyConstraint(["shipment_line_id"], ["shipment_lines.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_shipment_line_batches_line_id", "shipment_line_batches", ["shipment_line_id", "id"])


def downgrade() -> None:
    op.drop_index("ix_shipment_line_batches_line_id", table_name="shipment_line_batches")
    op.drop_table("shipment_line_batches")
    op.drop_index("ix_invoices_payment_date", table_name="invoices")
    op.drop_column("invoices", "payment_date")
