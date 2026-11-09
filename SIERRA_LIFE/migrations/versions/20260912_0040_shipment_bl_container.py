"""Add Shipment BL and Container identifiers.

Revision ID: 20260912_0040
Revises: 20260912_0039
Create Date: 2026-09-12

BL/Container are Shipment-header attributes. Historical Shipments remain valid
with NULL values; application services require BL No for all newly-created
Dispatch/Shipment records after this migration.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260912_0040"
down_revision: Union[str, Sequence[str], None] = "20260912_0039"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("shipments", sa.Column("bl_number", sa.String(length=100), nullable=True))
    op.add_column("shipments", sa.Column("container_number", sa.String(length=80), nullable=True))

    # New operational searches use lower(value) LIKE 'prefix%'. PostgreSQL's
    # text_pattern_ops functional indexes make that prefix search indexable while
    # preserving the original display value/casing in the Shipment row.
    op.execute(
        "CREATE INDEX ix_shipments_bl_number_lower_pattern "
        "ON shipments (lower(bl_number) text_pattern_ops)"
    )
    op.execute(
        "CREATE INDEX ix_shipments_container_number_lower_pattern "
        "ON shipments (lower(container_number) text_pattern_ops)"
    )


def downgrade() -> None:
    op.drop_index("ix_shipments_container_number_lower_pattern", table_name="shipments")
    op.drop_index("ix_shipments_bl_number_lower_pattern", table_name="shipments")
    op.drop_column("shipments", "container_number")
    op.drop_column("shipments", "bl_number")
