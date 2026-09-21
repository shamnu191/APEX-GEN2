"""procurement supplier name snapshot for compact PO lists

Revision ID: 20260908_0015
Revises: 20260908_0014
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260908_0015"
down_revision: Union[str, Sequence[str], None] = "20260908_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("purchase_orders", sa.Column("supplier_name_snapshot", sa.String(length=255), nullable=True))
    op.execute(
        "UPDATE purchase_orders AS po "
        "SET supplier_name_snapshot = COALESCE(NULLIF(BTRIM(i.manufacturer), ''), '—') "
        "FROM purchase_order_lines AS pol "
        "JOIN items AS i ON i.id = pol.item_id "
        "WHERE pol.purchase_order_id = po.id AND po.supplier_name_snapshot IS NULL"
    )
    op.execute("UPDATE purchase_orders SET supplier_name_snapshot = '—' WHERE supplier_name_snapshot IS NULL")
    op.alter_column("purchase_orders", "supplier_name_snapshot", existing_type=sa.String(length=255), nullable=False)


def downgrade() -> None:
    op.drop_column("purchase_orders", "supplier_name_snapshot")
