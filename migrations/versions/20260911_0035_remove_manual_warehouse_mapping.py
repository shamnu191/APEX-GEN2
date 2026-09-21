"""Remove obsolete manual 3D Location mapping table.

Revision ID: 20260911_0035
Revises: 20260911_0034

Rack + Level in Location Master are the real physical warehouse position, so the
manual visual-position -> Location mapping table introduced by 0034 is no longer
part of the runtime architecture. It contains no Inventory or operational stock.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260911_0035"
down_revision: Union[str, Sequence[str], None] = "20260911_0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("warehouse_storage_positions")


def downgrade() -> None:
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
    op.create_index("ix_warehouse_storage_positions_created_id", "warehouse_storage_positions", ["created_at", "id"], unique=False)
    op.create_index("uq_warehouse_storage_positions_active_code", "warehouse_storage_positions", ["position_code"], unique=True, postgresql_where=sa.text("active"))
    op.create_index("uq_warehouse_storage_positions_active_location", "warehouse_storage_positions", ["location_id"], unique=True, postgresql_where=sa.text("active"))
