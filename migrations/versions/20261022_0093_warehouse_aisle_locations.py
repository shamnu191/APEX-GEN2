"""Canonical, warehouse-scoped aisle Locations linked to existing 3D layout objects.

Revision ID: 20261022_0093
Revises: 20261022_0092
All prior migration identities and data remain unchanged. This does not create stock.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261022_0093"
down_revision = "20261022_0092"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("locations", sa.Column("aisle_name", sa.String(length=200), nullable=True))
    op.add_column("locations", sa.Column("aisle_key", sa.String(length=180), nullable=True))
    op.add_column("locations", sa.Column("aisle_purpose", sa.String(length=48), nullable=True))
    op.add_column("locations", sa.Column("allocation_eligible", sa.Boolean(), nullable=False, server_default=sa.false()))
    # Broaden the existing enum-like check; existing PHYSICAL/UNALLOCATED rows are untouched.
    op.drop_constraint("ck_locations_location_kind", "locations", type_="check")
    op.create_check_constraint("ck_locations_location_kind", "locations", "location_kind IN ('PHYSICAL','UNALLOCATED','AISLE')")
    op.create_check_constraint("ck_locations_aisle_shape", "locations", "location_kind <> 'AISLE' OR (warehouse_id IS NOT NULL AND rack IS NULL AND level IS NULL AND aisle_name IS NOT NULL AND aisle_key IS NOT NULL AND is_system IS TRUE)")
    op.create_check_constraint("ck_locations_aisle_eligibility", "locations", "location_kind <> 'AISLE' OR (NOT allocation_eligible OR is_active)")
    op.create_index("uq_locations_aisle_key_per_warehouse", "locations", ["warehouse_id", "aisle_key"], unique=True, postgresql_where=sa.text("location_kind = 'AISLE'"))
    op.create_index("uq_locations_aisle_name_per_warehouse", "locations", ["warehouse_id", sa.text("lower(btrim(aisle_name))")], unique=True, postgresql_where=sa.text("location_kind = 'AISLE'"))
    op.add_column("warehouse_layout_objects", sa.Column("location_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_warehouse_layout_objects_location_id", "warehouse_layout_objects", "locations", ["location_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_warehouse_layout_objects_location_id", "warehouse_layout_objects", ["location_id"])


def downgrade():
    raise RuntimeError("Aisle Locations can hold canonical stock and historical movement lineage. Automatic downgrade is prohibited; recover using an approved backup.")
