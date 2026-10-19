"""Allow several verified inbound batch lots per historical Warehouse Receipt.

Revision ID: 20261019_0088
Revises: 20261018_0087

This is a constraint relaxation for the admin-only historical recovery tool.
No data is deleted or rewritten by upgrade().
"""
from alembic import op
import sqlalchemy as sa

revision = "20261019_0088"
down_revision = "20261018_0087"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("uq_inbound_receipt_batches_warehouse_receipt", "inbound_receipt_batches", type_="unique")
    op.create_unique_constraint(
        "uq_inbound_receipt_batches_wr_lot_identity", "inbound_receipt_batches",
        ["warehouse_receipt_id", "batch", "mfg_date", "exp_date"],
    )


def downgrade():
    # Do not silently delete any recovered multi-batch lineage to force a downgrade.
    conn = op.get_bind()
    has_multiple = conn.execute(sa.text("""
        SELECT 1 FROM inbound_receipt_batches
        WHERE warehouse_receipt_id IS NOT NULL
        GROUP BY warehouse_receipt_id HAVING COUNT(*) > 1 LIMIT 1
    """)).first()
    if has_multiple:
        raise RuntimeError("Cannot downgrade: a Warehouse Receipt has multiple linked batches. Preserve the data.")
    op.drop_constraint("uq_inbound_receipt_batches_wr_lot_identity", "inbound_receipt_batches", type_="unique")
    op.create_unique_constraint(
        "uq_inbound_receipt_batches_warehouse_receipt", "inbound_receipt_batches", ["warehouse_receipt_id"]
    )
