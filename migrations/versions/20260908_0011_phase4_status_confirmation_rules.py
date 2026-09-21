"""phase 4 shipment status confirmation rules

Revision ID: 20260908_0011
Revises: 20260908_0010
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260908_0011"
down_revision: Union[str, Sequence[str], None] = "20260908_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Normal shipment status progression is an operational confirmation, not an edit.
    # Status activities therefore may legitimately have no reason, while edit/cancel
    # workflows continue to enforce reasons in their service layer.
    op.drop_constraint("ck_shipment_activities_reason_not_blank", "shipment_activities", type_="check")
    op.alter_column(
        "shipment_activities",
        "reason",
        existing_type=sa.Text(),
        nullable=True,
    )


def downgrade() -> None:
    # Preserve downgrade safety by filling only NULL operational-status reasons with
    # a neutral historical label before restoring the old NOT NULL/check contract.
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
