"""user customizable smart home dashboard

Revision ID: 20261005_0078
Revises: 20261001_0077
Create Date: 2026-10-05

Additive preference-only schema. Canonical ERP business data remains in the existing tables.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261005_0078"
down_revision = "20261001_0077"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "user_dashboard_layouts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_user_dashboard_layouts_user"),
    )
    op.create_index("ix_user_dashboard_layouts_user", "user_dashboard_layouts", ["user_id"])
    op.create_table(
        "user_dashboard_widgets",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("layout_id", sa.BigInteger(), nullable=False),
        sa.Column("widget_key", sa.String(length=80), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("size_key", sa.String(length=12), server_default="MEDIUM", nullable=False),
        sa.Column("chart_type", sa.String(length=24), nullable=True),
        sa.Column("date_range_key", sa.String(length=32), nullable=True),
        sa.Column("top_n", sa.Integer(), nullable=True),
        sa.Column("warehouse_id", sa.BigInteger(), nullable=True),
        sa.Column("supplier_id", sa.BigInteger(), nullable=True),
        sa.Column("item_type_id", sa.BigInteger(), nullable=True),
        sa.Column("item_id", sa.BigInteger(), nullable=True),
        sa.Column("sales_rep_user_id", sa.BigInteger(), nullable=True),
        sa.Column("status_key", sa.String(length=64), nullable=True),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("position BETWEEN 1 AND 13", name="ck_user_dashboard_widgets_position"),
        sa.CheckConstraint("size_key IN ('SMALL','MEDIUM','LARGE','FULL')", name="ck_user_dashboard_widgets_size"),
        sa.CheckConstraint("top_n IS NULL OR top_n IN (5,10,15,20)", name="ck_user_dashboard_widgets_top_n"),
        sa.ForeignKeyConstraint(["layout_id"], ["user_dashboard_layouts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["warehouse_id"], ["warehouses.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["supplier_id"], ["suppliers.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["item_type_id"], ["item_types.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["sales_rep_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("layout_id", "position", name="uq_user_dashboard_widgets_layout_position"),
    )
    op.create_index("ix_user_dashboard_widgets_layout_position", "user_dashboard_widgets", ["layout_id", "position"])
    op.create_index("ix_user_dashboard_widgets_widget_key", "user_dashboard_widgets", ["widget_key"])


def downgrade():
    op.drop_index("ix_user_dashboard_widgets_widget_key", table_name="user_dashboard_widgets")
    op.drop_index("ix_user_dashboard_widgets_layout_position", table_name="user_dashboard_widgets")
    op.drop_table("user_dashboard_widgets")
    op.drop_index("ix_user_dashboard_layouts_user", table_name="user_dashboard_layouts")
    op.drop_table("user_dashboard_layouts")
