"""user navigation mode preference

Revision ID: 20260927_0072
Revises: 20260921_0071
"""
from alembic import op
import sqlalchemy as sa

revision = "20260927_0072"
down_revision = "20260921_0071"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("navigation_mode", sa.String(length=24), nullable=False, server_default="SIDEBAR"),
    )
    op.create_check_constraint(
        "ck_users_navigation_mode",
        "users",
        "navigation_mode IN ('SIDEBAR','MODULE_LAUNCHER')",
    )


def downgrade():
    op.drop_constraint("ck_users_navigation_mode", "users", type_="check")
    op.drop_column("users", "navigation_mode")
