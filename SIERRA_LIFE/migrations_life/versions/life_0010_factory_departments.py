"""Explicit Life department routing and scoped Factory response permissions.

No historical line is assigned or renumbered. An administrator configures
product ownership and team access, then explicitly routes unassigned old lines.
"""
from alembic import op
import sqlalchemy as sa

revision = "life_0010_factory_departments"
down_revision = "life_0009_central_scope"
branch_labels = None
depends_on = None


def _actor(name):
    return sa.Column(name, sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


def upgrade():
    # The Life migration environment verifies apex_database_identity before
    # executing any revision; this migration adds only local BIGINT relations.
    op.execute("""
    DO $$ BEGIN
      IF (SELECT workspace FROM apex_database_identity WHERE id=1) IS DISTINCT FROM 'life' THEN
        RAISE EXCEPTION 'Factory department migration belongs to life';
      END IF;
    END $$;
    """)
    op.create_table("factory_item_departments",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("department_code", sa.String(24), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        _actor("created_by"), _actor("updated_by"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("item_id", name="uq_factory_item_department_item"),
        sa.CheckConstraint("department_code IN ('BAKERY','LIQUID_FORMULA','POWDER')", name="ck_factory_item_department_code"),
        sa.CheckConstraint("version > 0", name="ck_factory_item_department_version"))
    op.create_index("ix_factory_item_department_code", "factory_item_departments", ["department_code", "item_id"])
    op.create_table("factory_line_departments",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("purchase_order_line_id", sa.BigInteger(), sa.ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("department_code", sa.String(24), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        _actor("created_by"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("purchase_order_line_id", name="uq_factory_line_department_line"),
        sa.CheckConstraint("department_code IN ('BAKERY','LIQUID_FORMULA','POWDER')", name="ck_factory_line_department_code"),
        sa.CheckConstraint("version > 0", name="ck_factory_line_department_version"))
    op.create_index("ix_factory_line_department_code", "factory_line_departments", ["department_code", "purchase_order_line_id"])
    op.create_table("factory_department_access",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("department_code", sa.String(24), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        _actor("created_by"), _actor("updated_by"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "department_code", name="uq_factory_department_access_user_code"),
        sa.CheckConstraint("department_code IN ('BAKERY','LIQUID_FORMULA','POWDER')", name="ck_factory_department_access_code"),
        sa.CheckConstraint("version > 0", name="ck_factory_department_access_version"))
    op.create_index("ix_factory_department_access_active", "factory_department_access", ["department_code", "is_active", "user_id"])


def downgrade():
    raise RuntimeError("Factory department history requires a separately reviewed forward correction; downgrade is disabled.")
