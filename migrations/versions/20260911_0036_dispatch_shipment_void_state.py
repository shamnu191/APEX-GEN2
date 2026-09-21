"""Add safe void/deactivation metadata for Dispatch and Shipment.

Revision ID: 20260911_0036
Revises: 20260911_0035
Create Date: 2026-09-11
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260911_0036"
down_revision: Union[str, Sequence[str], None] = "20260911_0035"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade():
    op.add_column("purchase_order_dispatches", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("purchase_order_dispatches", sa.Column("void_reason", sa.Text(), nullable=True))
    op.add_column("purchase_order_dispatches", sa.Column("voided_by", sa.BigInteger(), nullable=True))
    op.add_column("purchase_order_dispatches", sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_purchase_order_dispatches_voided_by_users",
        "purchase_order_dispatches", "users", ["voided_by"], ["id"], ondelete="SET NULL",
    )

    op.add_column("shipments", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("shipments", sa.Column("void_reason", sa.Text(), nullable=True))
    op.add_column("shipments", sa.Column("voided_by", sa.BigInteger(), nullable=True))
    op.add_column("shipments", sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_shipments_voided_by_users",
        "shipments", "users", ["voided_by"], ["id"], ondelete="SET NULL",
    )


def downgrade():
    op.drop_constraint("fk_shipments_voided_by_users", "shipments", type_="foreignkey")
    op.drop_column("shipments", "voided_at")
    op.drop_column("shipments", "voided_by")
    op.drop_column("shipments", "void_reason")
    op.drop_column("shipments", "is_active")

    op.drop_constraint("fk_purchase_order_dispatches_voided_by_users", "purchase_order_dispatches", type_="foreignkey")
    op.drop_column("purchase_order_dispatches", "voided_at")
    op.drop_column("purchase_order_dispatches", "voided_by")
    op.drop_column("purchase_order_dispatches", "void_reason")
    op.drop_column("purchase_order_dispatches", "is_active")
