"""admin user management and normalized page permissions

Revision ID: 20260913_0042
Revises: 20260913_0041
Create Date: 2026-09-13
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260913_0042"
down_revision: Union[str, Sequence[str], None] = "20260913_0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("must_change_password", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("users", sa.Column("auth_version", sa.Integer(), server_default=sa.text("1"), nullable=False))
    # New accounts must opt into Admin explicitly; existing rows keep their values.
    op.alter_column("users", "is_admin", existing_type=sa.Boolean(), server_default=sa.text("false"), existing_nullable=False)

    # Existing authentication is username-based. Preserve existing username values
    # while preventing future case/whitespace-equivalent duplicates in PostgreSQL.
    op.execute("CREATE UNIQUE INDEX uq_users_username_normalized ON users (lower(btrim(username)))")

    op.create_table(
        "user_module_permissions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("permission_key", sa.String(length=96), nullable=False),
        sa.Column("can_view", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("can_edit", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("NOT can_edit OR can_view", name="ck_user_module_permissions_edit_implies_view"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "permission_key", name="uq_user_module_permissions_user_key"),
    )
    op.create_index("ix_user_module_permissions_user", "user_module_permissions", ["user_id"])
    op.create_index("ix_user_module_permissions_key", "user_module_permissions", ["permission_key"])


def downgrade() -> None:
    op.drop_index("ix_user_module_permissions_key", table_name="user_module_permissions")
    op.drop_index("ix_user_module_permissions_user", table_name="user_module_permissions")
    op.drop_table("user_module_permissions")
    op.drop_index("uq_users_username_normalized", table_name="users")
    op.alter_column("users", "is_admin", existing_type=sa.Boolean(), server_default=sa.text("true"), existing_nullable=False)
    op.drop_column("users", "auth_version")
    op.drop_column("users", "must_change_password")
