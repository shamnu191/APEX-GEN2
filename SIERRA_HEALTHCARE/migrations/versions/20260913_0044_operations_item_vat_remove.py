"""operations item master link, vat rate and safe line removal

Revision ID: 20260913_0044
Revises: 20260913_0043
Create Date: 2026-09-13
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260913_0044"
down_revision: Union[str, Sequence[str], None] = "20260913_0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("operations_order_lines", sa.Column("item_id", sa.BigInteger(), nullable=True))
    op.add_column("operations_order_lines", sa.Column("vat_rate", sa.SmallInteger(), nullable=True))
    op.add_column("operations_order_lines", sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column("operations_order_lines", sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("operations_order_lines", sa.Column("removed_by", sa.BigInteger(), nullable=True))
    op.add_column("operations_order_lines", sa.Column("removal_reason", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_operations_lines_item_id_items",
        "operations_order_lines", "items", ["item_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_operations_lines_removed_by_users",
        "operations_order_lines", "users", ["removed_by"], ["id"], ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_operations_lines_vat_rate", "operations_order_lines", "vat_rate IS NULL OR vat_rate IN (0, 15)"
    )
    op.create_index("ix_operations_lines_item_id", "operations_order_lines", ["item_id"])
    op.create_index("ix_operations_lines_active", "operations_order_lines", ["is_active", "id"])

    # Existing rows are linked only when the unique Item Code matches exactly.
    # Unmatched legacy rows remain intentionally unlinked rather than guessed.
    op.execute("""
        UPDATE operations_order_lines AS line
           SET item_id = item.id
          FROM items AS item
         WHERE line.item_id IS NULL
           AND line.item_code IS NOT NULL
           AND line.item_code = item.item_code
    """)

    # Backfill VAT only when the stored Decimal relationship is unambiguous.
    op.execute("""
        UPDATE operations_order_lines
           SET vat_rate = CASE
               WHEN price_wo_vat IS NOT NULL AND price_w_vat IS NOT NULL
                    AND abs(price_w_vat - price_wo_vat) <= 0.001 THEN 0
               WHEN price_wo_vat IS NOT NULL AND price_w_vat IS NOT NULL
                    AND abs(price_w_vat - round(price_wo_vat * 1.15, 3)) <= 0.001 THEN 15
               ELSE NULL
           END
         WHERE vat_rate IS NULL
    """)


def downgrade() -> None:
    op.drop_index("ix_operations_lines_active", table_name="operations_order_lines")
    op.drop_index("ix_operations_lines_item_id", table_name="operations_order_lines")
    op.drop_constraint("ck_operations_lines_vat_rate", "operations_order_lines", type_="check")
    op.drop_constraint("fk_operations_lines_removed_by_users", "operations_order_lines", type_="foreignkey")
    op.drop_constraint("fk_operations_lines_item_id_items", "operations_order_lines", type_="foreignkey")
    op.drop_column("operations_order_lines", "removal_reason")
    op.drop_column("operations_order_lines", "removed_by")
    op.drop_column("operations_order_lines", "removed_at")
    op.drop_column("operations_order_lines", "is_active")
    op.drop_column("operations_order_lines", "vat_rate")
    op.drop_column("operations_order_lines", "item_id")
