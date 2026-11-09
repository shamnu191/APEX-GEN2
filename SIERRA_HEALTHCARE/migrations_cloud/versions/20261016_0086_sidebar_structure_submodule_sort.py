"""Per-user sidebar structure and optional submodule presentation order.

Revision ID: 20261016_0086
Revises: 20261015_0085
"""
from alembic import op
import sqlalchemy as sa
revision = "20261016_0086"
down_revision = "20261015_0085"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("users", sa.Column("sidebar_structure_mode", sa.String(length=16), nullable=False, server_default="MAIN_ONLY"))
    op.create_check_constraint("ck_users_sidebar_structure_mode", "users", "sidebar_structure_mode IN ('MAIN_ONLY','EXPANDABLE')")
    op.add_column("navigation_submodule_overrides", sa.Column("sort_order_override", sa.Integer(), nullable=True))

def downgrade():
    op.drop_column("navigation_submodule_overrides", "sort_order_override")
    op.drop_constraint("ck_users_sidebar_structure_mode", "users", type_="check")
    op.drop_column("users", "sidebar_structure_mode")
