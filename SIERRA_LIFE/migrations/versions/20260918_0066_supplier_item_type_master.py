"""normalize Supplier contact fields and Item Type master

Revision ID: 20260918_0066
Revises: 20260918_0065
Create Date: 2026-09-18

Reuses the existing canonical suppliers table. Existing Supplier name/email and
Item data are preserved. A single normalized item_types master is introduced
because Item Type was previously only a hardcoded Item text/check constraint.
Legacy Item manufacturer/email/item_type columns remain as compatibility
projections; current relationships become supplier_id and item_type_id.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260918_0066"
down_revision = "20260918_0065"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Extend the existing Supplier identity. Legacy rows may legitimately lack
    # contact fields that did not exist before this migration, so those fields
    # stay nullable for historical records; application validation requires
    # them for new Suppliers and edited Suppliers.
    op.add_column("suppliers", sa.Column("supplier_ref", sa.String(length=32), nullable=True))
    op.add_column("suppliers", sa.Column("rep_name", sa.String(length=255), nullable=True))
    op.add_column("suppliers", sa.Column("contact_number", sa.String(length=100), nullable=True))
    op.add_column("suppliers", sa.Column("address", sa.Text(), nullable=True))
    op.execute("UPDATE suppliers SET supplier_ref = 'SPR-' || lpad(id::text, 6, '0') WHERE supplier_ref IS NULL")
    op.alter_column("suppliers", "supplier_ref", existing_type=sa.String(length=32), nullable=False)
    op.create_unique_constraint("uq_suppliers_supplier_ref", "suppliers", ["supplier_ref"])
    op.create_index("ix_suppliers_supplier_ref", "suppliers", ["supplier_ref"])

    # Item.email was a pre-normalization Supplier contact copy. Keep the legacy
    # column for historical compatibility but stop requiring/storing it for new
    # Items now that suppliers.email is canonical.
    op.alter_column("items", "email", existing_type=sa.String(length=255), nullable=True)

    # Keep the centralized global serial reference counter ahead of all migrated
    # Supplier references so future Supplier creation remains concurrency-safe.
    op.execute("""
        INSERT INTO reference_counters(prefix, business_date, last_value, updated_at)
        SELECT 'SPR', DATE '1970-01-01', COALESCE(MAX(id), 0), CURRENT_TIMESTAMP FROM suppliers
        ON CONFLICT ON CONSTRAINT uq_reference_counter_prefix_date
        DO UPDATE SET last_value = GREATEST(reference_counters.last_value, EXCLUDED.last_value),
                      updated_at = CURRENT_TIMESTAMP
    """)

    # Item Type was previously hardcoded on items.item_type. Normalize the
    # distinct current values into one master, then bind every Item by BIGINT FK.
    op.create_table(
        "item_types",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("code", name="uq_item_types_code"),
    )
    op.create_index("ix_item_types_active_name", "item_types", ["is_active", "name"])

    op.execute("""
        INSERT INTO item_types(code, name, is_active, created_at, updated_at)
        SELECT DISTINCT upper(btrim(item_type)), upper(btrim(item_type)), true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        FROM items
        WHERE item_type IS NOT NULL AND btrim(item_type) <> ''
        ON CONFLICT (code) DO NOTHING
    """)

    # Remove only the obsolete hardcoded value restriction. The normalized FK
    # now owns allowed Item Type identity.
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    checks = {row.get("name") for row in inspector.get_check_constraints("items")}
    if "ck_items_item_type" in checks:
        op.drop_constraint("ck_items_item_type", "items", type_="check")
    op.alter_column("items", "item_type", existing_type=sa.String(length=2), type_=sa.String(length=32), nullable=False)

    op.add_column("items", sa.Column("item_type_id", sa.BigInteger(), nullable=True))
    op.execute("""
        UPDATE items i
        SET item_type_id = t.id
        FROM item_types t
        WHERE t.code = upper(btrim(i.item_type))
    """)
    op.alter_column("items", "item_type_id", existing_type=sa.BigInteger(), nullable=False)
    op.create_foreign_key("fk_items_item_type_id", "items", "item_types", ["item_type_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_items_item_type_id", "items", ["item_type_id"])


def downgrade() -> None:
    op.drop_index("ix_items_item_type_id", table_name="items")
    op.drop_constraint("fk_items_item_type_id", "items", type_="foreignkey")
    op.drop_column("items", "item_type_id")
    # Downgrade legacy column only after mapping non-legacy codes to NA; a
    # downgrade explicitly returns to the historical restricted schema.
    op.execute("UPDATE items SET item_type='NA' WHERE item_type NOT IN ('GF','FL','LP','NA')")
    op.alter_column("items", "item_type", existing_type=sa.String(length=32), type_=sa.String(length=2), nullable=False)
    op.create_check_constraint("ck_items_item_type", "items", "item_type IN ('GF','FL','LP','NA')")
    op.drop_index("ix_item_types_active_name", table_name="item_types")
    op.drop_table("item_types")
    op.execute("""
        UPDATE items i SET email = s.email FROM suppliers s
        WHERE i.supplier_id = s.id AND i.email IS NULL
    """)
    op.alter_column("items", "email", existing_type=sa.String(length=255), nullable=False)
    op.drop_index("ix_suppliers_supplier_ref", table_name="suppliers")
    op.drop_constraint("uq_suppliers_supplier_ref", "suppliers", type_="unique")
    op.drop_column("suppliers", "address")
    op.drop_column("suppliers", "contact_number")
    op.drop_column("suppliers", "rep_name")
    op.drop_column("suppliers", "supplier_ref")
