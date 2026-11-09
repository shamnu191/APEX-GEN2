"""allow global multi-PO Delivery Request headers

Revision ID: 20260914_0053
Revises: 20260914_0052
"""
from alembic import op
import sqlalchemy as sa

revision = "20260914_0053"
down_revision = "20260914_0052"
branch_labels = None
depends_on = None


def upgrade():
    # Earlier versions required one header-level Procurement/Operations order.
    # Global Request for Delivery submissions may span multiple Operations POs;
    # exact lineage is retained on delivery_request_lines.operations_entry_id.
    op.drop_constraint("ck_delivery_requests_has_source_root", "delivery_requests", type_="check")


def downgrade():
    conn = op.get_bind()
    global_count = conn.execute(sa.text(
        "SELECT COUNT(*) FROM delivery_requests "
        "WHERE source_order_id IS NULL AND operations_order_id IS NULL"
    )).scalar_one()
    if global_count:
        raise RuntimeError(
            "Cannot downgrade 0053 while global multi-PO Delivery Requests exist."
        )
    op.create_check_constraint(
        "ck_delivery_requests_has_source_root",
        "delivery_requests",
        "source_order_id IS NOT NULL OR operations_order_id IS NOT NULL",
    )
