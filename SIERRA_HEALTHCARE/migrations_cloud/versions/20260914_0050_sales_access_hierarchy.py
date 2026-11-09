"""Sales login profiles, access state, and Operations BIGINT sales assignments.

Revision ID: 20260914_0050
Revises: 20260914_0049
"""
from alembic import op
import sqlalchemy as sa

revision = "20260914_0050"
down_revision = "20260914_0049"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("users", sa.Column("access_status", sa.String(length=16), server_default="ACTIVE", nullable=False))
    op.add_column("users", sa.Column("blocked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("blocked_by", sa.BigInteger(), nullable=True))
    op.add_column("users", sa.Column("block_reason", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("removed_by", sa.BigInteger(), nullable=True))
    op.add_column("users", sa.Column("remove_reason", sa.Text(), nullable=True))
    op.create_foreign_key("fk_users_blocked_by", "users", "users", ["blocked_by"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_users_removed_by", "users", "users", ["removed_by"], ["id"], ondelete="SET NULL")
    op.execute("UPDATE users SET access_status = CASE WHEN is_active THEN 'ACTIVE' ELSE 'BLOCKED' END")

    op.create_table(
        "sales_profiles",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("sales_role", sa.String(length=16), nullable=False),
        sa.Column("supervisor_user_id", sa.BigInteger(), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["supervisor_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("user_id", name="uq_sales_profiles_user"),
        sa.CheckConstraint("sales_role IN ('SUPERVISOR','SALESMAN')", name="ck_sales_profiles_role"),
        sa.CheckConstraint("sales_role = 'SUPERVISOR' OR supervisor_user_id IS NOT NULL", name="ck_sales_profiles_salesman_supervisor"),
    )
    op.create_index("ix_sales_profiles_role_active", "sales_profiles", ["sales_role", "active", "user_id"] )
    op.create_index("ix_sales_profiles_supervisor", "sales_profiles", ["supervisor_user_id", "active", "user_id"] )

    op.add_column("operations_order_lines", sa.Column("supervisor_user_id", sa.BigInteger(), nullable=True))
    op.add_column("operations_order_lines", sa.Column("salesman_user_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_operations_lines_supervisor_user", "operations_order_lines", "users", ["supervisor_user_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_operations_lines_salesman_user", "operations_order_lines", "users", ["salesman_user_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_operations_lines_supervisor_user", "operations_order_lines", ["supervisor_user_id", "id"] )
    op.create_index("ix_operations_lines_salesman_user", "operations_order_lines", ["salesman_user_id", "id"] )

def downgrade():
    op.drop_index("ix_operations_lines_salesman_user", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_supervisor_user", table_name="operations_order_lines")
    op.drop_constraint("fk_operations_lines_salesman_user", "operations_order_lines", type_="foreignkey")
    op.drop_constraint("fk_operations_lines_supervisor_user", "operations_order_lines", type_="foreignkey")
    op.drop_column("operations_order_lines", "salesman_user_id")
    op.drop_column("operations_order_lines", "supervisor_user_id")
    op.drop_index("ix_sales_profiles_supervisor", table_name="sales_profiles")
    op.drop_index("ix_sales_profiles_role_active", table_name="sales_profiles")
    op.drop_table("sales_profiles")
    op.drop_constraint("fk_users_removed_by", "users", type_="foreignkey")
    op.drop_constraint("fk_users_blocked_by", "users", type_="foreignkey")
    op.drop_column("users", "remove_reason")
    op.drop_column("users", "removed_by")
    op.drop_column("users", "removed_at")
    op.drop_column("users", "block_reason")
    op.drop_column("users", "blocked_by")
    op.drop_column("users", "blocked_at")
    op.drop_column("users", "access_status")
