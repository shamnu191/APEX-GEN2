"""Add Item Type to the centralized Item Master.

Revision ID: 20260911_0032
Revises: 20260910_0031

Small additive migration only:
- Existing Item rows are backfilled to NA.
- New application-created/imported Items must explicitly use GF/FL/LP.
- No Item/Inventory/PO data is duplicated or rebuilt.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260911_0032"
down_revision: Union[str, Sequence[str], None] = "20260910_0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Temporary default backfills every existing row deterministically to NA.
    op.add_column(
        "items",
        sa.Column("item_type", sa.String(length=2), nullable=True, server_default=sa.text("'NA'")),
    )
    op.execute("UPDATE items SET item_type = 'NA' WHERE item_type IS NULL")
    op.alter_column("items", "item_type", existing_type=sa.String(length=2), nullable=False, server_default=None)
    op.create_check_constraint("ck_items_item_type", "items", "item_type IN ('GF','FL','LP','NA')")


def downgrade() -> None:
    op.drop_constraint("ck_items_item_type", "items", type_="check")
    op.drop_column("items", "item_type")
