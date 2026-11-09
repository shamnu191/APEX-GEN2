"""phase 3 inventory multi-location allocations

Revision ID: 20260907_0005
Revises: 20260907_0004
Create Date: 2026-09-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260907_0005"
down_revision: Union[str, Sequence[str], None] = "20260907_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inventory_receipt_locations",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_inventory_receipt_locations_qty_positive"),
        sa.ForeignKeyConstraint(["receipt_id"], ["inventory_receipts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("receipt_id", "location_id", name="uq_inventory_receipt_location_once"),
    )
    op.create_index(
        "ix_inventory_receipt_locations_receipt_id",
        "inventory_receipt_locations",
        ["receipt_id"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_receipt_locations_location_id",
        "inventory_receipt_locations",
        ["location_id"],
        unique=False,
    )

    # Preserve every existing single-location receipt as exactly one allocation row.
    op.execute(sa.text("""
        INSERT INTO inventory_receipt_locations
            (receipt_id, location_id, quantity, created_at, updated_at)
        SELECT id, location_id, received_qty, created_at, updated_at
        FROM inventory_receipts
        WHERE location_id IS NOT NULL
    """))

    # The parent no longer owns one location. All storage assignment lives in the child table.
    op.drop_index("ix_inventory_receipts_location_created", table_name="inventory_receipts")
    op.drop_index("ix_inventory_receipts_location_id", table_name="inventory_receipts")
    op.drop_column("inventory_receipts", "location_id")


def downgrade() -> None:
    # A downgrade can represent only one location on the old schema. Use the first allocation.
    op.add_column("inventory_receipts", sa.Column("location_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "inventory_receipts_location_id_fkey",
        "inventory_receipts",
        "locations",
        ["location_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.execute(sa.text("""
        UPDATE inventory_receipts r
        SET location_id = x.location_id
        FROM (
            SELECT DISTINCT ON (receipt_id) receipt_id, location_id
            FROM inventory_receipt_locations
            ORDER BY receipt_id, id
        ) x
        WHERE x.receipt_id = r.id
    """))
    op.alter_column("inventory_receipts", "location_id", nullable=False)
    op.create_index("ix_inventory_receipts_location_id", "inventory_receipts", ["location_id"], unique=False)
    op.create_index("ix_inventory_receipts_location_created", "inventory_receipts", ["location_id", "created_at"], unique=False)

    op.drop_index("ix_inventory_receipt_locations_location_id", table_name="inventory_receipt_locations")
    op.drop_index("ix_inventory_receipt_locations_receipt_id", table_name="inventory_receipt_locations")
    op.drop_table("inventory_receipt_locations")
