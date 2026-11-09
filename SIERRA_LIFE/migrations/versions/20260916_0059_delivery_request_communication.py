"""Persist Warehouse reply remarks separately from requester remarks.

Revision ID: 20260916_0059
Revises: 20260916_0058
"""
from alembic import op
import sqlalchemy as sa

revision = "20260916_0059"
down_revision = "20260916_0058"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("delivery_request_offers", sa.Column("warehouse_reply_remarks", sa.Text(), nullable=True))
    op.alter_column(
        "operations_sales_transfers",
        "from_salesman_user_id",
        existing_type=sa.BigInteger(),
        nullable=True,
    )

def downgrade():
    # Rows created from a Supervisor-owned unassigned Line have no prior Salesman.
    # A downgrade must restore the legacy NOT NULL shape; use the target Salesman
    # only for downgrade compatibility without affecting normal upgrade history.
    op.execute(sa.text(
        "UPDATE operations_sales_transfers "
        "SET from_salesman_user_id = to_salesman_user_id "
        "WHERE from_salesman_user_id IS NULL"
    ))
    op.alter_column(
        "operations_sales_transfers",
        "from_salesman_user_id",
        existing_type=sa.BigInteger(),
        nullable=False,
    )
    op.drop_column("delivery_request_offers", "warehouse_reply_remarks")
