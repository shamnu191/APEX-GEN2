"""Phase 1 completion: relational Multi-PO Dispatch/Shipment support.

Revision ID: 20260909_0025
Revises: 20260909_0024
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "20260909_0025"
down_revision: Union[str, Sequence[str], None] = "20260909_0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing single-PO rows keep their current header FKs. New combined physical
    # movements are represented by a neutral header + exact relational line FKs.
    op.alter_column("purchase_order_dispatches", "purchase_order_id", existing_type=sa.BigInteger(), nullable=True)
    op.alter_column("purchase_order_dispatches", "purchase_order_line_id", existing_type=sa.BigInteger(), nullable=True)
    op.alter_column("shipments", "purchase_order_id", existing_type=sa.BigInteger(), nullable=True)
    op.alter_column("shipments", "item_id", existing_type=sa.BigInteger(), nullable=True)
    op.alter_column("shipment_activities", "purchase_order_id", existing_type=sa.BigInteger(), nullable=True)

    op.add_column("purchase_order_dispatch_lines", sa.Column("purchase_order_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_po_dispatch_lines_purchase_order", "purchase_order_dispatch_lines", "purchase_orders",
        ["purchase_order_id"], ["id"], ondelete="RESTRICT",
    )
    op.execute("""
        UPDATE purchase_order_dispatch_lines dl
        SET purchase_order_id = pol.purchase_order_id
        FROM purchase_order_lines pol
        WHERE pol.id = dl.purchase_order_line_id
          AND dl.purchase_order_id IS NULL
    """)
    op.alter_column("purchase_order_dispatch_lines", "purchase_order_id", existing_type=sa.BigInteger(), nullable=False)
    op.create_index("ix_po_dispatch_lines_po_id", "purchase_order_dispatch_lines", ["purchase_order_id"])

    op.add_column("shipment_lines", sa.Column("purchase_order_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_shipment_lines_purchase_order", "shipment_lines", "purchase_orders",
        ["purchase_order_id"], ["id"], ondelete="RESTRICT",
    )
    op.execute("""
        UPDATE shipment_lines sl
        SET purchase_order_id = pol.purchase_order_id
        FROM purchase_order_lines pol
        WHERE pol.id = sl.purchase_order_line_id
          AND sl.purchase_order_id IS NULL
    """)
    op.alter_column("shipment_lines", "purchase_order_id", existing_type=sa.BigInteger(), nullable=False)
    op.create_index("ix_shipment_lines_po_id", "shipment_lines", ["purchase_order_id"])


def downgrade() -> None:
    # Downgrade is safe only when no Multi-PO neutral headers exist.
    op.drop_index("ix_shipment_lines_po_id", table_name="shipment_lines")
    op.drop_constraint("fk_shipment_lines_purchase_order", "shipment_lines", type_="foreignkey")
    op.drop_column("shipment_lines", "purchase_order_id")
    op.drop_index("ix_po_dispatch_lines_po_id", table_name="purchase_order_dispatch_lines")
    op.drop_constraint("fk_po_dispatch_lines_purchase_order", "purchase_order_dispatch_lines", type_="foreignkey")
    op.drop_column("purchase_order_dispatch_lines", "purchase_order_id")
    op.alter_column("shipment_activities", "purchase_order_id", existing_type=sa.BigInteger(), nullable=False)
    op.alter_column("shipments", "item_id", existing_type=sa.BigInteger(), nullable=False)
    op.alter_column("shipments", "purchase_order_id", existing_type=sa.BigInteger(), nullable=False)
    op.alter_column("purchase_order_dispatches", "purchase_order_line_id", existing_type=sa.BigInteger(), nullable=False)
    op.alter_column("purchase_order_dispatches", "purchase_order_id", existing_type=sa.BigInteger(), nullable=False)
