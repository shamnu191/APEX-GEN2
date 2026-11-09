"""Add per-user APEX appearance theme preference.

Revision ID: 20261001_0077
Revises: 20261001_0076
"""
from alembic import op
import sqlalchemy as sa

revision = "20261001_0077"
down_revision = "20261001_0076"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("appearance_theme", sa.String(length=12), nullable=False, server_default="LIGHT"),
    )
    op.create_check_constraint(
        "ck_users_appearance_theme",
        "users",
        "appearance_theme IN ('LIGHT','DARK')",
    )


def downgrade():
    op.drop_constraint("ck_users_appearance_theme", "users", type_="check")
    op.drop_column("users", "appearance_theme")
