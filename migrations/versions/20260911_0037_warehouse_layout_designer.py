"""Add isolated warehouse visual layout draft/publish metadata.

Revision ID: 20260911_0037
Revises: 20260911_0036
Create Date: 2026-09-11
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20260911_0037"
down_revision: Union[str, Sequence[str], None] = "20260911_0036"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade():
    op.create_table(
        "warehouse_layouts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("main_location", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_layout_id", sa.BigInteger(), nullable=True),
        sa.Column("floor_width", sa.Float(), nullable=False, server_default="40"),
        sa.Column("floor_depth", sa.Float(), nullable=False, server_default="70"),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("published_by", sa.BigInteger(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('DRAFT','PUBLISHED','ARCHIVED')", name="ck_warehouse_layouts_status"),
        sa.CheckConstraint("floor_width > 0 AND floor_depth > 0", name="ck_warehouse_layouts_floor_size"),
        sa.ForeignKeyConstraint(["source_layout_id"], ["warehouse_layouts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["published_by"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_warehouse_layouts_main_status_updated", "warehouse_layouts", ["main_location", "status", "updated_at"])
    op.create_index(
        "uq_warehouse_layouts_one_draft_per_main", "warehouse_layouts", ["main_location"], unique=True,
        postgresql_where=sa.text("status = 'DRAFT'"),
    )
    op.create_index(
        "uq_warehouse_layouts_one_published_per_main", "warehouse_layouts", ["main_location"], unique=True,
        postgresql_where=sa.text("status = 'PUBLISHED'"),
    )

    op.create_table(
        "warehouse_layout_objects",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("layout_id", sa.BigInteger(), nullable=False),
        sa.Column("object_type", sa.String(length=24), nullable=False),
        sa.Column("object_key", sa.String(length=180), nullable=False),
        sa.Column("x_position", sa.Float(), nullable=False, server_default="0"),
        sa.Column("y_position", sa.Float(), nullable=False, server_default="0"),
        sa.Column("z_position", sa.Float(), nullable=False, server_default="0"),
        sa.Column("rotation_y", sa.Float(), nullable=False, server_default="0"),
        sa.Column("width", sa.Float(), nullable=False, server_default="1"),
        sa.Column("depth", sa.Float(), nullable=False, server_default="1"),
        sa.Column("height", sa.Float(), nullable=False, server_default="1"),
        sa.Column("label", sa.String(length=255), nullable=True),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "object_type IN ('RACK','WALL','DOOR','LOADING_DOOR','COLUMN','OFFICE','ZONE','LABEL')",
            name="ck_warehouse_layout_objects_type",
        ),
        sa.CheckConstraint("width > 0 AND depth > 0 AND height > 0", name="ck_warehouse_layout_objects_size"),
        sa.ForeignKeyConstraint(["layout_id"], ["warehouse_layouts.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("layout_id", "object_key", name="uq_warehouse_layout_objects_layout_key"),
    )
    op.create_index("ix_warehouse_layout_objects_layout_type", "warehouse_layout_objects", ["layout_id", "object_type"])


def downgrade():
    op.drop_index("ix_warehouse_layout_objects_layout_type", table_name="warehouse_layout_objects")
    op.drop_table("warehouse_layout_objects")
    op.drop_index("uq_warehouse_layouts_one_published_per_main", table_name="warehouse_layouts")
    op.drop_index("uq_warehouse_layouts_one_draft_per_main", table_name="warehouse_layouts")
    op.drop_index("ix_warehouse_layouts_main_status_updated", table_name="warehouse_layouts")
    op.drop_table("warehouse_layouts")
