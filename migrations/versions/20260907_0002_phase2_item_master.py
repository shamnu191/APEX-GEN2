"""phase 2 item master

Revision ID: 20260907_0002
Revises: 20260907_0001
Create Date: 2026-09-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260907_0002"
down_revision: Union[str, Sequence[str], None] = "20260907_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "items",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("item_ref", sa.String(length=32), nullable=False),
        sa.Column("item_code", sa.String(length=100), nullable=False),
        sa.Column("nupco_code", sa.String(length=64), nullable=False),
        sa.Column("item_name", sa.String(length=300), nullable=False),
        sa.Column("manufacturer", sa.String(length=300), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("nupco_code ~ '^[0-9]+$'", name="ck_items_nupco_digits"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("item_ref", name="uq_items_item_ref"),
        sa.UniqueConstraint("item_code", name="uq_items_item_code"),
        sa.UniqueConstraint("nupco_code", name="uq_items_nupco_code"),
    )
    op.create_index("ix_items_created_id", "items", ["created_at", "id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_items_created_id", table_name="items")
    op.drop_table("items")
