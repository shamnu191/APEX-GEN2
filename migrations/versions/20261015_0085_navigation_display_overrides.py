"""Add navigation presentation overrides without changing any ERP business table.

Revision ID: 20261015_0085
Revises: 20261015_0084
"""
from alembic import op
import sqlalchemy as sa

revision = "20261015_0085"
down_revision = "20261015_0084"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("navigation_main_module_overrides",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("module_key", sa.String(length=100), nullable=False),
        sa.Column("display_name_override", sa.String(length=90), nullable=True),
        sa.Column("updated_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("module_key", name="uq_navigation_main_override_key"))
    op.create_table("navigation_submodule_overrides",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("submodule_key", sa.String(length=180), nullable=False),
        sa.Column("display_name_override", sa.String(length=90)),
        sa.Column("parent_module_key_override", sa.String(length=100)),
        sa.Column("updated_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("submodule_key", name="uq_navigation_sub_override_key"))

def downgrade():
    op.drop_table("navigation_submodule_overrides")
    op.drop_table("navigation_main_module_overrides")
