"""Add isolated 3D warehouse visual-position mappings.

Revision ID: 20260911_0034
Revises: 20260911_0033

This table maps one visual 3D storage position to one existing exact Location
Master BIGINT id. It stores NO Inventory/Item/Batch/quantity data.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260911_0034"
down_revision: Union[str, Sequence[str], None] = "20260911_0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "warehouse_storage_positions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("position_code", sa.String(length=24), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("btrim(position_code) <> ''", name="ck_warehouse_storage_positions_code_not_blank"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_warehouse_storage_positions_created_id",
        "warehouse_storage_positions",
        ["created_at", "id"],
        unique=False,
    )
    op.create_index(
        "uq_warehouse_storage_positions_active_code",
        "warehouse_storage_positions",
        ["position_code"],
        unique=True,
        postgresql_where=sa.text("active"),
    )
    op.create_index(
        "uq_warehouse_storage_positions_active_location",
        "warehouse_storage_positions",
        ["location_id"],
        unique=True,
        postgresql_where=sa.text("active"),
    )


def downgrade() -> None:
    op.drop_index("uq_warehouse_storage_positions_active_location", table_name="warehouse_storage_positions")
    op.drop_index("uq_warehouse_storage_positions_active_code", table_name="warehouse_storage_positions")
    op.drop_index("ix_warehouse_storage_positions_created_id", table_name="warehouse_storage_positions")
    op.drop_table("warehouse_storage_positions")
