"""Add per-line readiness events and main-module presentation ordering.

Revision ID: 20261019_0088
Revises: 20261018_0087
No existing shipment, receipt, inventory, or PO line is modified.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261019_0088"
down_revision = "20261018_0087"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("purchase_order_ready_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("purchase_order_line_id", sa.BigInteger(), sa.ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("ready_qty_delta", sa.BigInteger(), nullable=False),
        sa.Column("request_key", sa.String(length=64), nullable=False),
        sa.UniqueConstraint("request_key", name="uq_po_ready_request_key"),
        sa.Column("legacy_dispatched_baseline", sa.BigInteger(), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=False),
        sa.Column("created_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ready_qty_delta != 0", name="ck_po_ready_delta_nonzero"),
        sa.CheckConstraint("legacy_dispatched_baseline >= 0", name="ck_po_ready_baseline_nonnegative"),
    )
    op.create_index("ix_po_ready_line_created", "purchase_order_ready_events", ["purchase_order_line_id", "created_at", "id"])
    op.add_column("navigation_main_module_overrides", sa.Column("sort_order_override", sa.Integer(), nullable=True))

def downgrade():
    op.drop_column("navigation_main_module_overrides", "sort_order_override")
    op.drop_index("ix_po_ready_line_created", table_name="purchase_order_ready_events")
    op.drop_table("purchase_order_ready_events")
