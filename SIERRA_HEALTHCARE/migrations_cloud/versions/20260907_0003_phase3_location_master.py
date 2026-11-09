"""phase 3 location master

Revision ID: 20260907_0003
Revises: 20260907_0002
Create Date: 2026-09-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260907_0003"
down_revision: Union[str, Sequence[str], None] = "20260907_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "locations",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("location_ref", sa.String(length=32), nullable=False),
        sa.Column("main_location", sa.String(length=200), nullable=False),
        sa.Column("rack", sa.String(length=120), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("btrim(main_location) <> ''", name="ck_locations_main_location_not_blank"),
        sa.CheckConstraint("btrim(rack) <> ''", name="ck_locations_rack_not_blank"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("location_ref", name="uq_locations_location_ref"),
        sa.UniqueConstraint("rack", name="uq_locations_rack"),
    )
    op.create_index("ix_locations_created_id", "locations", ["created_at", "id"], unique=False)
    op.create_index("ix_locations_main_location", "locations", ["main_location"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_locations_main_location", table_name="locations")
    op.drop_index("ix_locations_created_id", table_name="locations")
    op.drop_table("locations")
