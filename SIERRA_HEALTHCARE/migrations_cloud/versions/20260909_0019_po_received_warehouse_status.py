"""sync PO rollup with received in warehouse shipment state

Revision ID: 20260909_0019
Revises: 20260909_0018
Create Date: 2026-09-09
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260909_0019"
down_revision: Union[str, Sequence[str], None] = "20260909_0018"
branch_labels = None
depends_on = None


_STATUS_WITH_RECEIVED = (
    "status IN ('DRAFT','EMAIL_FAILED','OPEN','WAITING_SUPPLIER_REVIEW',"
    "'SUPPLIER_CONFIRMED','SUPPLIER_PARTIALLY_CONFIRMED','SUPPLIER_NOT_CONFIRMED',"
    "'CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED',"
    "'FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT',"
    "'ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')"
)
_STATUS_BEFORE_RECEIVED = (
    "status IN ('DRAFT','EMAIL_FAILED','OPEN','WAITING_SUPPLIER_REVIEW',"
    "'SUPPLIER_CONFIRMED','SUPPLIER_PARTIALLY_CONFIRMED','SUPPLIER_NOT_CONFIRMED',"
    "'CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED',"
    "'FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT',"
    "'ARRIVED_AT_WAREHOUSE')"
)


def upgrade() -> None:
    op.execute("ALTER TABLE purchase_orders DROP CONSTRAINT IF EXISTS ck_purchase_orders_status")
    op.create_check_constraint("ck_purchase_orders_status", "purchase_orders", _STATUS_WITH_RECEIVED)

    # Synchronize only POs whose entire dispatched/effective Shipment quantity is
    # already in the canonical final Shipment state. This does not add a new
    # Shipment stage; it only corrects the stored PO rollup used by main lists.
    op.execute(
        "UPDATE purchase_orders AS po SET status='RECEIVED_IN_WAREHOUSE' "
        "WHERE po.status='ARRIVED_AT_WAREHOUSE' "
        "AND EXISTS (SELECT 1 FROM shipments s WHERE s.purchase_order_id=po.id) "
        "AND NOT EXISTS (SELECT 1 FROM shipments s WHERE s.purchase_order_id=po.id AND s.status <> 'RECEIVED_IN_WAREHOUSE')"
    )


def downgrade() -> None:
    op.execute("UPDATE purchase_orders SET status='ARRIVED_AT_WAREHOUSE' WHERE status='RECEIVED_IN_WAREHOUSE'")
    op.execute("ALTER TABLE purchase_orders DROP CONSTRAINT IF EXISTS ck_purchase_orders_status")
    op.create_check_constraint("ck_purchase_orders_status", "purchase_orders", _STATUS_BEFORE_RECEIVED)
