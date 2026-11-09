"""Add optional optimized product-image reference to Item Master.

Revision ID: 20260911_0038
Revises: 20260911_0037
Create Date: 2026-09-11
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260911_0038"
down_revision: Union[str, Sequence[str], None] = "20260911_0037"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade():
    # Existing Items intentionally remain NULL; no operational relationship changes.
    op.add_column("items", sa.Column("product_image_path", sa.String(length=500), nullable=True))


def downgrade():
    op.drop_column("items", "product_image_path")
