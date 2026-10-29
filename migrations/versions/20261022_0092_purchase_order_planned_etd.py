"""Add nullable Order-level Planned ETD to the canonical Purchase Order.

Revision ID: 20261022_0092
Revises: 20261022_0091
No data backfill, default, Shipment changes, or prior migration edits.
New Order Requests already create PurchaseOrder directly in this application.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261022_0092"
down_revision = "20261022_0091"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("purchase_orders", sa.Column("planned_etd", sa.Date(), nullable=True))


def downgrade():
    raise RuntimeError("Order Planned ETD history must be preserved. Automated downgrade is disabled; use an approved backup recovery procedure.")
