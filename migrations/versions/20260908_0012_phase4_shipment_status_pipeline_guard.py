"""phase 4 shipment status pipeline guard

Revision ID: 20260908_0012
Revises: 20260908_0011
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260908_0012"
down_revision: Union[str, Sequence[str], None] = "20260908_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Reassert the status-transition schema contract on deployed Phase 4 databases.
    # This is intentionally idempotent: normal status progression requires no
    # user-entered reason, while edit/cancel reasons remain enforced by services.
    op.execute(
        "ALTER TABLE shipment_activities "
        "DROP CONSTRAINT IF EXISTS ck_shipment_activities_reason_not_blank"
    )
    op.alter_column(
        "shipment_activities",
        "reason",
        existing_type=sa.Text(),
        nullable=True,
    )

    # Reassert the single canonical Phase 4 status vocabulary.
    op.execute("ALTER TABLE shipments DROP CONSTRAINT IF EXISTS ck_shipments_status")
    op.create_check_constraint(
        "ck_shipments_status",
        "shipments",
        "status IN ('DISPATCHED','IN_TRANSIT','ARRIVED_AT_PORT','ARRIVED_AT_WAREHOUSE')",
    )


def downgrade() -> None:
    # Keep downgrade safe for operational status activities that had no user reason.
    op.execute(
        "UPDATE shipment_activities SET reason = 'Status progression confirmed' "
        "WHERE reason IS NULL"
    )
    op.alter_column(
        "shipment_activities",
        "reason",
        existing_type=sa.Text(),
        nullable=False,
    )
    op.create_check_constraint(
        "ck_shipment_activities_reason_not_blank",
        "shipment_activities",
        "btrim(reason) <> ''",
    )
