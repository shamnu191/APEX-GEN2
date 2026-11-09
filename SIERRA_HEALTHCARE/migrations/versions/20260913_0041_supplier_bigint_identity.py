"""Add canonical BIGINT Supplier identity for Procurement.

Revision ID: 20260913_0041
Revises: 20260912_0040
Create Date: 2026-09-13

The previous build grouped Suppliers by mutable name/email snapshots. This
migration adds one normalized Supplier master and binds Items and Purchase
Orders to supplier_id while preserving all historical snapshot columns.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260913_0041"
down_revision: Union[str, Sequence[str], None] = "20260912_0040"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "suppliers",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("identity_key", sa.String(length=300), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("identity_key", name="uq_suppliers_identity_key"),
    )
    op.create_index("ix_suppliers_active_name", "suppliers", ["is_active", "name"])
    op.create_index("ix_suppliers_email", "suppliers", ["email"])

    op.add_column("items", sa.Column("supplier_id", sa.BigInteger(), nullable=True))
    op.add_column("purchase_orders", sa.Column("supplier_id", sa.BigInteger(), nullable=True))

    # Existing Item Master is the authoritative current contact source in the
    # pre-migration build. Collapse identical Supplier names case-insensitively
    # so historical/current email differences cannot manufacture identities.
    # The most recently updated Item supplies the current display name/email.
    op.execute(
        """
        INSERT INTO suppliers (identity_key, name, email, is_active, created_at, updated_at)
        SELECT supplier_key, manufacturer, email, true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        FROM (
            SELECT
                lower(btrim(manufacturer)) AS supplier_key,
                btrim(manufacturer) AS manufacturer,
                lower(btrim(email)) AS email,
                row_number() OVER (
                    PARTITION BY lower(btrim(manufacturer))
                    ORDER BY updated_at DESC NULLS LAST, id DESC
                ) AS rn
            FROM items
            WHERE btrim(manufacturer) <> '' AND btrim(email) <> ''
        ) ranked
        WHERE rn = 1
        """
    )
    op.execute(
        """
        UPDATE items AS i
        SET supplier_id = s.id
        FROM suppliers AS s
        WHERE s.identity_key = lower(btrim(i.manufacturer))
        """
    )

    # Prefer the current Supplier identity of the PO's relational Item lines.
    # Existing PO creation rules already require one Supplier per PO. If legacy
    # data is inconsistent, the snapshot fallback below preserves the PO rather
    # than dropping history.
    op.execute(
        """
        WITH po_supplier AS (
            SELECT pol.purchase_order_id, min(i.supplier_id) AS supplier_id,
                   count(DISTINCT i.supplier_id) AS supplier_count
            FROM purchase_order_lines pol
            JOIN items i ON i.id = pol.item_id
            WHERE i.supplier_id IS NOT NULL
            GROUP BY pol.purchase_order_id
        )
        UPDATE purchase_orders po
        SET supplier_id = ps.supplier_id
        FROM po_supplier ps
        WHERE ps.purchase_order_id = po.id AND ps.supplier_count = 1
        """
    )

    # Add fallback Supplier identities only for legacy POs that cannot be linked
    # unambiguously through their Item lines. Group by name, never by email.
    op.execute(
        """
        INSERT INTO suppliers (identity_key, name, email, is_active, created_at, updated_at)
        SELECT DISTINCT ON (lower(btrim(po.supplier_name_snapshot)))
               lower(btrim(po.supplier_name_snapshot)),
               btrim(po.supplier_name_snapshot),
               lower(btrim(po.supplier_email_snapshot)),
               true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        FROM purchase_orders po
        WHERE po.supplier_id IS NULL
          AND btrim(po.supplier_name_snapshot) <> ''
          AND NOT EXISTS (
              SELECT 1 FROM suppliers s
              WHERE s.identity_key = lower(btrim(po.supplier_name_snapshot))
          )
        ORDER BY lower(btrim(po.supplier_name_snapshot)), po.updated_at DESC NULLS LAST, po.id DESC
        """
    )
    op.execute(
        """
        UPDATE purchase_orders po
        SET supplier_id = s.id
        FROM suppliers s
        WHERE po.supplier_id IS NULL
          AND s.identity_key = lower(btrim(po.supplier_name_snapshot))
        """
    )

    # Defensive legacy fallback for blank supplier names. This should be empty
    # in valid production data, but keeps migration atomic and history-preserving.
    op.execute(
        """
        INSERT INTO suppliers (identity_key, name, email, is_active, created_at, updated_at)
        SELECT 'legacy-po-' || po.id::text,
               COALESCE(NULLIF(btrim(po.supplier_name_snapshot), ''), 'Legacy Supplier ' || po.id::text),
               lower(btrim(po.supplier_email_snapshot)),
               true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        FROM purchase_orders po
        WHERE po.supplier_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE purchase_orders po
        SET supplier_id = s.id
        FROM suppliers s
        WHERE po.supplier_id IS NULL AND s.identity_key = 'legacy-po-' || po.id::text
        """
    )

    # Defensive fallback for malformed legacy Item rows. Normal ERP validation
    # requires Manufacturer/Email, so this should ordinarily insert nothing.
    op.execute(
        """
        INSERT INTO suppliers (identity_key, name, email, is_active, created_at, updated_at)
        SELECT 'legacy-item-' || i.id::text,
               COALESCE(NULLIF(btrim(i.manufacturer), ''), 'Legacy Supplier ' || i.id::text),
               COALESCE(NULLIF(lower(btrim(i.email)), ''), 'unknown-' || i.id::text || '@invalid.local'),
               true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        FROM items i
        WHERE i.supplier_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE items i
        SET supplier_id = s.id
        FROM suppliers s
        WHERE i.supplier_id IS NULL AND s.identity_key = 'legacy-item-' || i.id::text
        """
    )

    # Item rows are expected to have valid Manufacturer/Email by existing schema.
    # Keep nullable only during backfill, then enforce exact BIGINT lineage.
    op.alter_column("items", "supplier_id", existing_type=sa.BigInteger(), nullable=False)
    op.alter_column("purchase_orders", "supplier_id", existing_type=sa.BigInteger(), nullable=False)
    op.create_foreign_key("fk_items_supplier_id", "items", "suppliers", ["supplier_id"], ["id"], ondelete="RESTRICT")
    op.create_foreign_key("fk_purchase_orders_supplier_id", "purchase_orders", "suppliers", ["supplier_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_items_supplier_id", "items", ["supplier_id"])
    op.create_index("ix_purchase_orders_supplier_id", "purchase_orders", ["supplier_id"])


def downgrade() -> None:
    op.drop_index("ix_purchase_orders_supplier_id", table_name="purchase_orders")
    op.drop_index("ix_items_supplier_id", table_name="items")
    op.drop_constraint("fk_purchase_orders_supplier_id", "purchase_orders", type_="foreignkey")
    op.drop_constraint("fk_items_supplier_id", "items", type_="foreignkey")
    op.drop_column("purchase_orders", "supplier_id")
    op.drop_column("items", "supplier_id")
    op.drop_index("ix_suppliers_email", table_name="suppliers")
    op.drop_index("ix_suppliers_active_name", table_name="suppliers")
    op.drop_table("suppliers")
