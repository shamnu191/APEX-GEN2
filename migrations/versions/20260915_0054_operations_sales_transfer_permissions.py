"""Operations Sales transfer history and Sales Delivery Request access backfill.

Revision ID: 20260915_0054
Revises: 20260914_0053
"""
from alembic import op
import sqlalchemy as sa

revision = "20260915_0054"
down_revision = "20260914_0053"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "operations_sales_transfers",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("operations_entry_id", sa.BigInteger(), nullable=False),
        sa.Column("from_salesman_user_id", sa.BigInteger(), nullable=False),
        sa.Column("to_salesman_user_id", sa.BigInteger(), nullable=False),
        sa.Column("requested_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["operations_entry_id"], ["operations_order_lines.id"], name="fk_ops_sales_transfer_entry", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["from_salesman_user_id"], ["users.id"], name="fk_ops_sales_transfer_from_user", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["to_salesman_user_id"], ["users.id"], name="fk_ops_sales_transfer_to_user", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["requested_by_user_id"], ["users.id"], name="fk_ops_sales_transfer_actor", ondelete="SET NULL"),
    )
    op.create_index("ix_ops_sales_transfers_entry_created", "operations_sales_transfers", ["operations_entry_id", "created_at", "id"])
    op.create_index("ix_ops_sales_transfers_to_salesman", "operations_sales_transfers", ["to_salesman_user_id", "created_at", "id"])

    # Delivery Request was introduced after some Sales accounts already existed.
    # Sales users who already have Order Tracking access receive the requester
    # creation/status capability without changing any unrelated permission.
    op.execute(sa.text("""
        INSERT INTO user_module_permissions
            (user_id, permission_key, can_view, can_edit, created_at, updated_at)
        SELECT sp.user_id, 'operations_delivery_request', TRUE, TRUE, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        FROM sales_profiles sp
        JOIN user_module_permissions otp
          ON otp.user_id = sp.user_id
         AND otp.permission_key = 'operations_order_tracking'
        WHERE otp.can_view = TRUE OR otp.can_edit = TRUE
        ON CONFLICT (user_id, permission_key)
        DO UPDATE SET
            can_view = TRUE,
            can_edit = TRUE,
            updated_at = CURRENT_TIMESTAMP
    """))


def downgrade():
    op.drop_index("ix_ops_sales_transfers_to_salesman", table_name="operations_sales_transfers")
    op.drop_index("ix_ops_sales_transfers_entry_created", table_name="operations_sales_transfers")
    op.drop_table("operations_sales_transfers")
    # Permission backfill is intentionally retained on downgrade because prior
    # per-user values cannot be reconstructed safely without overwriting Admin
    # choices made after this migration.
