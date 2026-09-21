"""integer inventory quantities and secure stock removal

Revision ID: 20260907_0006
Revises: 20260907_0005
Create Date: 2026-09-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260907_0006"
down_revision: Union[str, Sequence[str], None] = "20260907_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Never round historical inventory quantities silently. Abort the migration if
    # any existing parent or allocation row contains a fractional value.
    op.execute(sa.text("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM inventory_receipts
                WHERE received_qty <> trunc(received_qty)
            ) THEN
                RAISE EXCEPTION 'Inventory quantity migration blocked: inventory_receipts contains fractional received_qty values. Resolve them explicitly before upgrading.';
            END IF;
            IF EXISTS (
                SELECT 1 FROM inventory_receipt_locations
                WHERE quantity <> trunc(quantity)
            ) THEN
                RAISE EXCEPTION 'Inventory quantity migration blocked: inventory_receipt_locations contains fractional quantity values. Resolve them explicitly before upgrading.';
            END IF;
        END $$;
    """))

    op.alter_column(
        "inventory_receipts",
        "received_qty",
        existing_type=sa.Numeric(precision=18, scale=4),
        type_=sa.BigInteger(),
        postgresql_using="received_qty::bigint",
        existing_nullable=False,
    )
    op.alter_column(
        "inventory_receipt_locations",
        "quantity",
        existing_type=sa.Numeric(precision=18, scale=4),
        type_=sa.BigInteger(),
        postgresql_using="quantity::bigint",
        existing_nullable=False,
    )

    op.create_table(
        "inventory_stock_removals",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("removal_ref", sa.String(length=32), nullable=False),
        sa.Column("inventory_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("quantity_removed", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("removed_by", sa.BigInteger(), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity_removed > 0", name="ck_inventory_stock_removals_qty_positive"),
        sa.CheckConstraint("btrim(reason) <> ''", name="ck_inventory_stock_removals_reason_not_blank"),
        sa.ForeignKeyConstraint(["inventory_receipt_id"], ["inventory_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["removed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("removal_ref", name="uq_inventory_stock_removals_ref"),
        # Phase 3 supports full removal only. This constraint also prevents two
        # concurrent users from removing the same receipt twice.
        sa.UniqueConstraint("inventory_receipt_id", name="uq_inventory_stock_removals_receipt"),
    )
    op.create_index(
        "ix_inventory_stock_removals_removed_at_id",
        "inventory_stock_removals",
        ["removed_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_stock_removals_removed_by",
        "inventory_stock_removals",
        ["removed_by"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_inventory_stock_removals_removed_by", table_name="inventory_stock_removals")
    op.drop_index("ix_inventory_stock_removals_removed_at_id", table_name="inventory_stock_removals")
    op.drop_table("inventory_stock_removals")

    op.alter_column(
        "inventory_receipt_locations",
        "quantity",
        existing_type=sa.BigInteger(),
        type_=sa.Numeric(precision=18, scale=4),
        postgresql_using="quantity::numeric(18,4)",
        existing_nullable=False,
    )
    op.alter_column(
        "inventory_receipts",
        "received_qty",
        existing_type=sa.BigInteger(),
        type_=sa.Numeric(precision=18, scale=4),
        postgresql_using="received_qty::numeric(18,4)",
        existing_nullable=False,
    )
