"""User-owned border-docked Quick Modules, empty until explicitly saved.

Additive tables only: existing users, launcher choices, business data and all
intercompany state remain unchanged. No default shortcuts are inserted.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261207_0279_quick_modules"
down_revision = "20261207_0278_header_evidence"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "user_quick_module_preferences",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("workspace_key", sa.String(16), nullable=False, server_default="healthcare"),
        sa.Column("side", sa.String(5), nullable=False, server_default="right"),
        sa.Column("vertical_position", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("shortcuts_version", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("position_version", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "workspace_key", name="uq_quick_module_preferences_owner"),
        sa.CheckConstraint("workspace_key = 'healthcare'", name="ck_quick_module_preferences_workspace"),
        sa.CheckConstraint("side IN ('left', 'right')", name="ck_quick_module_preferences_side"),
        sa.CheckConstraint("vertical_position BETWEEN 0 AND 1", name="ck_quick_module_preferences_vertical"),
        sa.CheckConstraint("shortcuts_version >= 0 AND position_version >= 0", name="ck_quick_module_preferences_versions"),
    )
    op.create_table(
        "user_quick_module_shortcuts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("preference_id", sa.BigInteger(), sa.ForeignKey("user_quick_module_preferences.id", ondelete="CASCADE"), nullable=False),
        sa.Column("submodule_key", sa.String(180), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("preference_id", "submodule_key", name="uq_quick_module_shortcuts_key"),
        sa.UniqueConstraint("preference_id", "position", name="uq_quick_module_shortcuts_position",
                            deferrable=True, initially="DEFERRED"),
        sa.CheckConstraint("position >= 0", name="ck_quick_module_shortcuts_position"),
    )


def downgrade():
    raise RuntimeError("User Quick Modules preferences are retained. Use the previous compatible application without dropping saved preferences.")
