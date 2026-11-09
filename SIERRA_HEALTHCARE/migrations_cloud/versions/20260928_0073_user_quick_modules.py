"""user quick module preferences

Revision ID: 20260928_0073
Revises: 20260927_0072
"""
from alembic import op
import sqlalchemy as sa

revision = "20260928_0073"
down_revision = "20260927_0072"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "user_quick_modules",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("module_key", sa.String(length=64), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("position BETWEEN 1 AND 5", name="ck_user_quick_modules_position"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "module_key", name="uq_user_quick_modules_user_key"),
        sa.UniqueConstraint("user_id", "position", name="uq_user_quick_modules_user_position"),
    )
    op.create_index(
        "ix_user_quick_modules_user_position",
        "user_quick_modules",
        ["user_id", "position"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_user_quick_modules_user_position", table_name="user_quick_modules")
    op.drop_table("user_quick_modules")
