"""add canonical Warehouse Master and bind Locations / 3D layouts by BIGINT FK

Revision ID: 20260919_0067
Revises: 20260918_0066
Create Date: 2026-09-19

This migration is additive and identity-preserving. Existing Location IDs,
Inventory IDs and Inventory -> location_id links are not recreated or rewritten.
MW/SW are seeded as canonical Warehouse Master records. Only exact legacy
main_location codes MW/SW are backfilled automatically; unmatched legacy values
remain preserved with warehouse_id NULL for explicit manual correction.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260919_0067"
down_revision = "20260918_0066"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "warehouses",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("warehouse_code", sa.String(length=32), nullable=False),
        sa.Column("warehouse_name", sa.String(length=160), nullable=False),
        sa.Column("is_rack_based", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_3d_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("warehouse_code", name="uq_warehouses_warehouse_code"),
        sa.CheckConstraint("warehouse_code = upper(btrim(warehouse_code)) AND warehouse_code <> ''", name="ck_warehouses_code_normalized"),
        sa.CheckConstraint("btrim(warehouse_name) <> ''", name="ck_warehouses_name_not_blank"),
    )
    op.create_index("ix_warehouses_active_code", "warehouses", ["is_active", "warehouse_code"])

    op.execute("""
        INSERT INTO warehouses(warehouse_code, warehouse_name, is_rack_based, is_3d_enabled, is_active, created_at, updated_at)
        VALUES
          ('MW', 'Main Warehouse', true, true, true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
          ('SW', 'Second Warehouse', false, false, true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT (warehouse_code) DO NOTHING
    """)

    # Location identity stays unchanged. warehouse_id is nullable only to preserve
    # unmatched legacy main_location rows; application validation requires it for
    # every new/current operational Location.
    op.add_column("locations", sa.Column("warehouse_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_locations_warehouse_id", "locations", "warehouses", ["warehouse_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_locations_warehouse_id", "locations", ["warehouse_id"])
    op.execute("""
        UPDATE locations l
        SET warehouse_id = w.id
        FROM warehouses w
        WHERE upper(btrim(l.main_location)) = w.warehouse_code
          AND w.warehouse_code IN ('MW','SW')
          AND l.warehouse_id IS NULL
    """)

    # Surface ambiguous legacy codes during migration without guessing or rewriting them.
    op.execute("""
        DO $$
        DECLARE unmatched_count BIGINT;
        BEGIN
          SELECT count(*) INTO unmatched_count FROM locations WHERE is_active IS TRUE AND warehouse_id IS NULL;
          IF unmatched_count > 0 THEN
            RAISE NOTICE 'Warehouse Master migration preserved % active legacy Location row(s) without an exact MW/SW mapping. Review them manually.', unmatched_count;
          END IF;
        END $$;
    """)

    # Rackless Warehouse roots require NULL rack/level; preserve all existing rows.
    op.alter_column("locations", "rack", existing_type=sa.String(length=120), nullable=True)
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    indexes = {row.get("name") for row in inspector.get_indexes("locations")}
    if "uq_locations_main_rack_level" in indexes:
        op.drop_index("uq_locations_main_rack_level", table_name="locations")
    op.create_index(
        "uq_locations_warehouse_rack_level", "locations", ["warehouse_id", sa.text("upper(btrim(rack))"), sa.text("upper(btrim(level))")],
        unique=True, postgresql_where=sa.text("warehouse_id IS NOT NULL AND rack IS NOT NULL AND level IS NOT NULL"),
    )
    op.create_index(
        "uq_locations_rackless_warehouse_root", "locations", ["warehouse_id"], unique=True,
        postgresql_where=sa.text("warehouse_id IS NOT NULL AND rack IS NULL AND level IS NULL"),
    )

    # 3D layout metadata becomes Warehouse-FK scoped without recreating layout IDs.
    op.add_column("warehouse_layouts", sa.Column("warehouse_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_warehouse_layouts_warehouse_id", "warehouse_layouts", "warehouses", ["warehouse_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_warehouse_layouts_warehouse_id", "warehouse_layouts", ["warehouse_id"])
    op.execute("""
        UPDATE warehouse_layouts wl
        SET warehouse_id = w.id
        FROM warehouses w
        WHERE upper(btrim(wl.main_location)) = w.warehouse_code
          AND wl.warehouse_id IS NULL
    """)
    layout_indexes = {row.get("name") for row in sa.inspect(bind).get_indexes("warehouse_layouts")}
    for name in ("uq_warehouse_layouts_one_draft_per_main", "uq_warehouse_layouts_one_published_per_main"):
        if name in layout_indexes:
            op.drop_index(name, table_name="warehouse_layouts")
    op.create_index("ix_warehouse_layouts_warehouse_status_updated", "warehouse_layouts", ["warehouse_id", "status", "updated_at"])
    op.create_index("uq_warehouse_layouts_one_draft_per_warehouse", "warehouse_layouts", ["warehouse_id"], unique=True, postgresql_where=sa.text("status='DRAFT' AND warehouse_id IS NOT NULL"))
    op.create_index("uq_warehouse_layouts_one_published_per_warehouse", "warehouse_layouts", ["warehouse_id"], unique=True, postgresql_where=sa.text("status='PUBLISHED' AND warehouse_id IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("uq_warehouse_layouts_one_published_per_warehouse", table_name="warehouse_layouts")
    op.drop_index("uq_warehouse_layouts_one_draft_per_warehouse", table_name="warehouse_layouts")
    op.drop_index("ix_warehouse_layouts_warehouse_status_updated", table_name="warehouse_layouts")
    op.drop_index("ix_warehouse_layouts_warehouse_id", table_name="warehouse_layouts")
    op.drop_constraint("fk_warehouse_layouts_warehouse_id", "warehouse_layouts", type_="foreignkey")
    op.drop_column("warehouse_layouts", "warehouse_id")
    op.create_index("uq_warehouse_layouts_one_draft_per_main", "warehouse_layouts", ["main_location"], unique=True, postgresql_where=sa.text("status='DRAFT'"))
    op.create_index("uq_warehouse_layouts_one_published_per_main", "warehouse_layouts", ["main_location"], unique=True, postgresql_where=sa.text("status='PUBLISHED'"))

    op.drop_index("uq_locations_rackless_warehouse_root", table_name="locations")
    op.drop_index("uq_locations_warehouse_rack_level", table_name="locations")
    op.drop_index("ix_locations_warehouse_id", table_name="locations")
    op.drop_constraint("fk_locations_warehouse_id", "locations", type_="foreignkey")
    op.drop_column("locations", "warehouse_id")
    op.alter_column("locations", "rack", existing_type=sa.String(length=120), nullable=False)
    op.create_index("uq_locations_main_rack_level", "locations", [sa.text("btrim(main_location)"), sa.text("upper(btrim(rack))"), sa.text("upper(btrim(level))")], unique=True, postgresql_where=sa.text("level IS NOT NULL"))

    op.drop_index("ix_warehouses_active_code", table_name="warehouses")
    op.drop_table("warehouses")
