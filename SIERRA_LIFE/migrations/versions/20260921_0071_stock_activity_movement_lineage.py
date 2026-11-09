"""extend canonical stock activity with normalized movement lineage

Revision ID: 20260921_0071
Revises: 20260920_0070
Create Date: 2026-09-21
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260921_0071"
down_revision: Union[str, Sequence[str], None] = "20260920_0070"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("stock_activities", sa.Column("item_id", sa.BigInteger(), nullable=True))
    op.add_column("stock_activities", sa.Column("source_reference", sa.String(length=64), nullable=True))
    op.add_column("stock_activities", sa.Column("from_location_id", sa.BigInteger(), nullable=True))
    op.add_column("stock_activities", sa.Column("to_location_id", sa.BigInteger(), nullable=True))
    op.add_column("stock_activities", sa.Column("quantity_in", sa.BigInteger(), nullable=True))
    op.add_column("stock_activities", sa.Column("quantity_out", sa.BigInteger(), nullable=True))
    op.add_column("stock_activities", sa.Column("transfer_out_id", sa.BigInteger(), nullable=True))
    op.add_column("stock_activities", sa.Column("transfer_return_id", sa.BigInteger(), nullable=True))

    op.execute(sa.text("""
        UPDATE stock_activities sa
        SET item_id = ir.item_id
        FROM inventory_receipts ir
        WHERE ir.id = sa.inventory_receipt_id
    """))
    op.alter_column("stock_activities", "item_id", existing_type=sa.BigInteger(), nullable=False)

    op.execute(sa.text("""
        UPDATE stock_activities
        SET source_reference = COALESCE(
            NULLIF(metadata->>'return_ref', ''),
            NULLIF(metadata->>'transfer_ref', ''),
            NULLIF(metadata->>'direct_receipt_ref', ''),
            NULLIF(metadata->>'inbound_receipt_ref', ''),
            NULLIF(metadata->>'warehouse_receipt_ref', ''),
            NULLIF(metadata->>'damage_report_ref', ''),
            NULLIF(metadata->>'removal_ref', '')
        )
    """))

    op.create_foreign_key("fk_stock_activities_item", "stock_activities", "items", ["item_id"], ["id"], ondelete="RESTRICT")
    op.create_foreign_key("fk_stock_activities_from_location", "stock_activities", "locations", ["from_location_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_stock_activities_to_location", "stock_activities", "locations", ["to_location_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_stock_activities_transfer_out", "stock_activities", "transfer_outs", ["transfer_out_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_stock_activities_transfer_return", "stock_activities", "transfer_out_returns", ["transfer_return_id"], ["id"], ondelete="SET NULL")

    op.create_check_constraint("ck_stock_activities_qty_in_positive", "stock_activities", "quantity_in IS NULL OR quantity_in > 0")
    op.create_check_constraint("ck_stock_activities_qty_out_positive", "stock_activities", "quantity_out IS NULL OR quantity_out > 0")
    op.create_check_constraint("ck_stock_activities_one_direction", "stock_activities", "NOT (quantity_in IS NOT NULL AND quantity_out IS NOT NULL)")

    op.create_index("ix_stock_activities_item", "stock_activities", ["item_id"], unique=False)
    op.create_index("ix_stock_activities_source_reference", "stock_activities", ["source_reference"], unique=False)
    op.create_index("ix_stock_activities_from_location", "stock_activities", ["from_location_id"], unique=False)
    op.create_index("ix_stock_activities_to_location", "stock_activities", ["to_location_id"], unique=False)
    op.create_index("ix_stock_activities_transfer_out", "stock_activities", ["transfer_out_id"], unique=False)
    op.create_index("ix_stock_activities_transfer_return", "stock_activities", ["transfer_return_id"], unique=False)

    # Backfill only physical movement semantics already truthfully represented by
    # canonical Stock Activity rows. Status-only events remain directionless.
    op.execute(sa.text("""
        UPDATE stock_activities
        SET quantity_in = CASE
                WHEN activity_type IN ('RECEIVED','TRANSFER_RETURN') THEN
                    NULLIF(GREATEST(
                        COALESCE(CASE WHEN (metadata->>'quantity') ~ '^[0-9]+$' THEN (metadata->>'quantity')::bigint END, 0),
                        COALESCE(new_quantity, 0) - COALESCE(old_quantity, 0),
                        CASE WHEN activity_type = 'RECEIVED' THEN COALESCE(new_quantity, 0) ELSE 0 END
                    ), 0)
                WHEN activity_type = 'UPDATED' AND new_quantity IS NOT NULL AND old_quantity IS NOT NULL AND new_quantity > old_quantity
                    THEN new_quantity - old_quantity
                ELSE NULL
            END,
            quantity_out = CASE
                WHEN activity_type = 'TRANSFER_OUT' THEN
                    NULLIF(GREATEST(
                        COALESCE(CASE WHEN (metadata->>'quantity') ~ '^[0-9]+$' THEN (metadata->>'quantity')::bigint END, 0),
                        COALESCE(old_quantity, 0) - COALESCE(new_quantity, 0)
                    ), 0)
                WHEN activity_type = 'REMOVED' THEN
                    NULLIF(GREATEST(
                        COALESCE(CASE WHEN (metadata->>'quantity_removed') ~ '^[0-9]+$' THEN (metadata->>'quantity_removed')::bigint END, 0),
                        COALESCE(old_quantity, 0) - COALESCE(new_quantity, 0),
                        COALESCE(old_quantity, 0)
                    ), 0)
                WHEN activity_type = 'UPDATED' AND new_quantity IS NOT NULL AND old_quantity IS NOT NULL AND new_quantity < old_quantity
                    THEN old_quantity - new_quantity
                ELSE NULL
            END
    """))

    op.execute(sa.text("""
        UPDATE stock_activities sa
        SET from_location_id = (sa.metadata->>'location_id')::bigint
        WHERE sa.activity_type IN ('TRANSFER_OUT','REMOVED')
          AND (sa.metadata->>'location_id') ~ '^[0-9]+$'
          AND EXISTS (SELECT 1 FROM locations l WHERE l.id = (sa.metadata->>'location_id')::bigint)
    """))
    op.execute(sa.text("""
        UPDATE stock_activities sa
        SET to_location_id = (sa.metadata->>'location_id')::bigint
        WHERE sa.activity_type = 'TRANSFER_RETURN'
          AND (sa.metadata->>'location_id') ~ '^[0-9]+$'
          AND EXISTS (SELECT 1 FROM locations l WHERE l.id = (sa.metadata->>'location_id')::bigint)
    """))
    op.execute(sa.text("""
        UPDATE stock_activities sa
        SET transfer_out_id = (sa.metadata->>'transfer_out_id')::bigint
        WHERE (sa.metadata->>'transfer_out_id') ~ '^[0-9]+$'
          AND EXISTS (SELECT 1 FROM transfer_outs t WHERE t.id = (sa.metadata->>'transfer_out_id')::bigint)
    """))
    op.execute(sa.text("""
        UPDATE stock_activities sa
        SET transfer_return_id = (sa.metadata->>'transfer_return_id')::bigint
        WHERE (sa.metadata->>'transfer_return_id') ~ '^[0-9]+$'
          AND EXISTS (SELECT 1 FROM transfer_out_returns r WHERE r.id = (sa.metadata->>'transfer_return_id')::bigint)
    """))


def downgrade() -> None:
    op.drop_index("ix_stock_activities_transfer_return", table_name="stock_activities")
    op.drop_index("ix_stock_activities_transfer_out", table_name="stock_activities")
    op.drop_index("ix_stock_activities_to_location", table_name="stock_activities")
    op.drop_index("ix_stock_activities_from_location", table_name="stock_activities")
    op.drop_index("ix_stock_activities_source_reference", table_name="stock_activities")
    op.drop_index("ix_stock_activities_item", table_name="stock_activities")
    op.drop_constraint("ck_stock_activities_one_direction", "stock_activities", type_="check")
    op.drop_constraint("ck_stock_activities_qty_out_positive", "stock_activities", type_="check")
    op.drop_constraint("ck_stock_activities_qty_in_positive", "stock_activities", type_="check")
    op.drop_constraint("fk_stock_activities_transfer_return", "stock_activities", type_="foreignkey")
    op.drop_constraint("fk_stock_activities_transfer_out", "stock_activities", type_="foreignkey")
    op.drop_constraint("fk_stock_activities_to_location", "stock_activities", type_="foreignkey")
    op.drop_constraint("fk_stock_activities_from_location", "stock_activities", type_="foreignkey")
    op.drop_constraint("fk_stock_activities_item", "stock_activities", type_="foreignkey")
    op.drop_column("stock_activities", "transfer_return_id")
    op.drop_column("stock_activities", "transfer_out_id")
    op.drop_column("stock_activities", "quantity_out")
    op.drop_column("stock_activities", "quantity_in")
    op.drop_column("stock_activities", "to_location_id")
    op.drop_column("stock_activities", "from_location_id")
    op.drop_column("stock_activities", "source_reference")
    op.drop_column("stock_activities", "item_id")
