"""add protected per-warehouse unallocated stock positions

Revision ID: 20261006_0079
Revises: 20261005_0078
Create Date: 2026-10-06

Adds the minimum normalized Location capability required for immediately usable
Warehouse Receipt Good Qty without breaking the canonical Inventory -> location_id
relationship. Existing Location identities and Inventory FKs are preserved.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261006_0079"
down_revision = "20261005_0078"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("locations", sa.Column("location_kind", sa.String(length=20), nullable=False, server_default="PHYSICAL"))
    op.add_column("locations", sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.create_check_constraint(
        "ck_locations_location_kind",
        "locations",
        "location_kind IN ('PHYSICAL','UNALLOCATED')",
    )
    op.create_check_constraint(
        "ck_locations_unallocated_shape",
        "locations",
        "location_kind <> 'UNALLOCATED' OR (rack IS NULL AND level IS NULL AND is_system IS TRUE)",
    )
    op.create_index("ix_locations_kind_warehouse", "locations", ["location_kind", "warehouse_id", "id"])

    # The old rackless-root uniqueness predicate also matched system Unallocated
    # rows because both use NULL Rack/Level. Restrict it to PHYSICAL roots only.
    bind = op.get_bind()
    indexes = {row.get("name") for row in sa.inspect(bind).get_indexes("locations")}
    if "uq_locations_rackless_warehouse_root" in indexes:
        op.drop_index("uq_locations_rackless_warehouse_root", table_name="locations")
    op.create_index(
        "uq_locations_rackless_warehouse_root",
        "locations",
        ["warehouse_id"],
        unique=True,
        postgresql_where=sa.text(
            "warehouse_id IS NOT NULL AND rack IS NULL AND level IS NULL AND location_kind='PHYSICAL'"
        ),
    )
    op.create_index(
        "uq_locations_unallocated_per_warehouse",
        "locations",
        ["warehouse_id"],
        unique=True,
        postgresql_where=sa.text("warehouse_id IS NOT NULL AND location_kind='UNALLOCATED'"),
    )

    # Preserve every existing Location as PHYSICAL, then seed one protected
    # non-spatial position for each active Warehouse. The deterministic LOC-SYS
    # reference is migration-only and does not replace normal reference service
    # generation for user-created records.
    op.execute("UPDATE locations SET location_kind='PHYSICAL', is_system=false")
    op.execute(
        """
        INSERT INTO locations(
            location_ref, warehouse_id, main_location, rack, level,
            location_kind, is_system, is_active, created_at, updated_at
        )
        SELECT
            'LOC-SYS-' || lpad(w.id::text, 10, '0'),
            w.id,
            w.warehouse_code,
            NULL,
            NULL,
            'UNALLOCATED',
            true,
            true,
            CURRENT_TIMESTAMP,
            CURRENT_TIMESTAMP
        FROM warehouses w
        WHERE w.is_active IS TRUE
          AND NOT EXISTS (
              SELECT 1 FROM locations l
              WHERE l.warehouse_id = w.id AND l.location_kind = 'UNALLOCATED'
          )
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM locations WHERE location_kind='UNALLOCATED' AND is_system IS TRUE")
    op.drop_index("uq_locations_unallocated_per_warehouse", table_name="locations")
    op.drop_index("uq_locations_rackless_warehouse_root", table_name="locations")
    op.create_index(
        "uq_locations_rackless_warehouse_root",
        "locations",
        ["warehouse_id"],
        unique=True,
        postgresql_where=sa.text("warehouse_id IS NOT NULL AND rack IS NULL AND level IS NULL"),
    )
    op.drop_index("ix_locations_kind_warehouse", table_name="locations")
    op.drop_constraint("ck_locations_unallocated_shape", "locations", type_="check")
    op.drop_constraint("ck_locations_location_kind", "locations", type_="check")
    op.drop_column("locations", "is_system")
    op.drop_column("locations", "location_kind")
