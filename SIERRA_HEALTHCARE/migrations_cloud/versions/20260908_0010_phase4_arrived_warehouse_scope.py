"""phase 4 shipment scope ends at arrived at warehouse

Revision ID: 20260908_0010
Revises: 20260908_0009
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260908_0010"
down_revision: Union[str, Sequence[str], None] = "20260908_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Phase 4 now ends when the physical shipment arrives at the warehouse.
    # Historical warehouse_receipts/inventory links are intentionally preserved;
    # this migration only normalizes active shipment/PO workflow status.
    op.add_column("shipments", sa.Column("actual_warehouse_arrival_date", sa.Date(), nullable=True))
    op.execute(
        "UPDATE shipments SET actual_warehouse_arrival_date = warehouse_transfer_date "
        "WHERE actual_warehouse_arrival_date IS NULL AND warehouse_transfer_date IS NOT NULL"
    )
    # The old transfer field is superseded by the precise actual-arrival field.
    # Its historical value has been copied above before removal.
    op.drop_column("shipments", "warehouse_transfer_date")

    op.drop_constraint("ck_shipments_status", "shipments", type_="check")
    op.execute(
        "UPDATE shipments SET status = 'ARRIVED_AT_WAREHOUSE' "
        "WHERE status IN ('TRANSFERRED_TO_WAREHOUSE','RECEIVED')"
    )
    op.create_check_constraint(
        "ck_shipments_status",
        "shipments",
        "status IN ('DISPATCHED','IN_TRANSIT','ARRIVED_AT_PORT','ARRIVED_AT_WAREHOUSE')",
    )

    op.drop_constraint("ck_purchase_orders_status", "purchase_orders", type_="check")
    # Legacy Phase 4 receiving states are normalized without deleting any linked
    # receipt/inventory history. No new receiving is created by Phase 4 after this revision.
    op.execute("UPDATE purchase_orders SET status = 'ARRIVED_AT_WAREHOUSE' WHERE status = 'COMPLETED'")
    op.execute("UPDATE purchase_orders SET status = 'PARTIALLY_ARRIVED' WHERE status = 'PARTIALLY_RECEIVED'")
    op.create_check_constraint(
        "ck_purchase_orders_status",
        "purchase_orders",
        "status IN ('DRAFT','EMAIL_FAILED','OPEN','CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','ARRIVED_AT_WAREHOUSE')",
    )


def downgrade() -> None:
    op.add_column("shipments", sa.Column("warehouse_transfer_date", sa.Date(), nullable=True))
    op.execute(
        "UPDATE shipments SET warehouse_transfer_date = actual_warehouse_arrival_date "
        "WHERE actual_warehouse_arrival_date IS NOT NULL"
    )

    op.drop_constraint("ck_purchase_orders_status", "purchase_orders", type_="check")
    op.execute("UPDATE purchase_orders SET status = 'ARRIVED_AT_PORT' WHERE status = 'ARRIVED_AT_WAREHOUSE'")
    op.create_check_constraint(
        "ck_purchase_orders_status",
        "purchase_orders",
        "status IN ('DRAFT','EMAIL_FAILED','OPEN','CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','PARTIALLY_RECEIVED','COMPLETED')",
    )

    op.drop_constraint("ck_shipments_status", "shipments", type_="check")
    op.execute("UPDATE shipments SET status = 'TRANSFERRED_TO_WAREHOUSE' WHERE status = 'ARRIVED_AT_WAREHOUSE'")
    op.create_check_constraint(
        "ck_shipments_status",
        "shipments",
        "status IN ('DISPATCHED','IN_TRANSIT','ARRIVED_AT_PORT','TRANSFERRED_TO_WAREHOUSE','RECEIVED')",
    )
    op.drop_column("shipments", "actual_warehouse_arrival_date")
