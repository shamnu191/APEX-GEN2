"""warehouse receiving shipment quantity and final status wording

Revision ID: 20260908_0016
Revises: 20260908_0015
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260908_0016"
down_revision: Union[str, Sequence[str], None] = "20260908_0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No table/relationship restructure. Extend only the existing canonical
    # Shipment status constraint so Warehouse Receipt can replace the fourth
    # timeline label after full Shipment accounting.
    op.execute("ALTER TABLE shipments DROP CONSTRAINT IF EXISTS ck_shipments_status")
    op.create_check_constraint(
        "ck_shipments_status",
        "shipments",
        "status IN ('DISPATCHED','IN_TRANSIT','ARRIVED_AT_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')",
    )


def downgrade() -> None:
    # Return fully received Shipments to the previous final canonical value
    # before restoring the old constraint. Receipt/history rows remain intact.
    op.execute(
        "UPDATE shipments SET status='ARRIVED_AT_WAREHOUSE' "
        "WHERE status='RECEIVED_IN_WAREHOUSE'"
    )
    op.execute("ALTER TABLE shipments DROP CONSTRAINT IF EXISTS ck_shipments_status")
    op.create_check_constraint(
        "ck_shipments_status",
        "shipments",
        "status IN ('DISPATCHED','IN_TRANSIT','ARRIVED_AT_PORT','ARRIVED_AT_WAREHOUSE')",
    )
