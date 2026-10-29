"""Physical Holding position lineage, optional Staff Sales access and shell preference.

No physical stock or Holding quantity is changed by this migration. Legacy
reconciliation is an explicit, separately audited operation after a dry run.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261025_0097"
down_revision = "20261024_0096"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("staff_access", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("users", sa.Column("sidebar_collapsed", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("sidebar_preference_version", sa.BigInteger(), nullable=False, server_default="0"))
    op.add_column("sales_profiles", sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    # Preserve the existing Staff/Sales category for old logins; new dual users
    # remain Staff and gain a single linked Sales Profile. No permission changes.
    op.execute("UPDATE users SET staff_access = FALSE WHERE is_admin IS FALSE AND EXISTS (SELECT 1 FROM sales_profiles s WHERE s.user_id = users.id)")
    op.drop_constraint("ck_locations_location_kind", "locations", type_="check")
    op.create_check_constraint("ck_locations_location_kind", "locations", "location_kind IN ('PHYSICAL','UNALLOCATED','AISLE','WAREHOUSE_HOLDING')")
    op.create_check_constraint("ck_locations_holding_shape", "locations", "location_kind <> 'WAREHOUSE_HOLDING' OR (warehouse_id IS NOT NULL AND rack IS NULL AND level IS NULL AND aisle_name IS NULL AND aisle_key IS NULL AND is_system IS TRUE AND allocation_eligible IS FALSE)")
    op.create_index("uq_locations_holding_per_warehouse", "locations", ["warehouse_id"], unique=True,
                    postgresql_where=sa.text("location_kind = 'WAREHOUSE_HOLDING'"))
    for col in ("from_inventory_allocation_id", "to_inventory_allocation_id"):
        op.add_column("stock_activities", sa.Column(col, sa.BigInteger(), nullable=True))
        op.create_foreign_key("fk_stock_0097_" + col, "stock_activities", "inventory_receipt_locations", [col], ["id"], ondelete="RESTRICT")
    op.add_column("stock_activities", sa.Column("internal_quantity", sa.BigInteger(), nullable=True))
    op.create_check_constraint("ck_stock_internal_movement_shape", "stock_activities", "(internal_quantity IS NULL AND from_inventory_allocation_id IS NULL AND to_inventory_allocation_id IS NULL) OR (internal_quantity IS NOT NULL AND internal_quantity > 0 AND from_inventory_allocation_id IS NOT NULL AND to_inventory_allocation_id IS NOT NULL AND from_inventory_allocation_id <> to_inventory_allocation_id AND from_location_id IS NOT NULL AND to_location_id IS NOT NULL AND quantity_in IS NULL AND quantity_out IS NULL)")
    op.create_index("ix_stock_internal_from", "stock_activities", ["from_inventory_allocation_id"])
    op.create_index("ix_stock_internal_to", "stock_activities", ["to_inventory_allocation_id"])
    op.add_column("transfer_out_returns", sa.Column("idempotency_key", sa.String(36), nullable=True))
    op.add_column("transfer_out_returns", sa.Column("request_hash", sa.String(64), nullable=True))
    op.create_unique_constraint("uq_trr_actor_request", "transfer_out_returns", ["created_by", "idempotency_key"])
    op.add_column("warehouse_stock_holding_positions", sa.Column("physical_moved_at", sa.DateTime(timezone=True)))
    for table, column, target in (
        ("warehouse_stock_holding_positions", "movement_activity_id", "stock_activities"),
        ("warehouse_stock_holding_positions", "return_location_id", "locations"),
        ("warehouse_holding_action_lines", "movement_activity_id", "stock_activities"),
        ("warehouse_holding_action_lines", "destination_allocation_id", "inventory_receipt_locations"),
        ("warehouse_holding_action_lines", "destination_location_id", "locations"),
    ):
        op.add_column(table, sa.Column(column, sa.BigInteger(), nullable=True))
        op.create_foreign_key("fk_0097_" + ("pos_" if table.endswith("positions") else "act_") + column,
                              table, target, [column], ["id"], ondelete="RESTRICT")
    # A legacy business line may already span several source shelves. Each
    # source keeps its Position ID/history when stock converges at Holding.
    op.drop_constraint("uq_whhp_line_position", "warehouse_stock_holding_positions", type_="unique")
    op.create_index("uq_whhp_legacy_line_position", "warehouse_stock_holding_positions", ["holding_line_id", "inventory_allocation_id"], unique=True,
                    postgresql_where=sa.text("physical_moved_at IS NULL"))
    op.create_index("uq_whhp_physical_line_source", "warehouse_stock_holding_positions", ["holding_line_id", "inventory_allocation_id", "return_location_id"], unique=True,
                    postgresql_where=sa.text("physical_moved_at IS NOT NULL"))
    op.create_index("ix_whhp_physical_pending", "warehouse_stock_holding_positions", ["holding_line_id", "id"],
                    postgresql_where=sa.text("physical_moved_at IS NULL AND allocated_qty > 0"))


def downgrade():
    # Removing the schema after stock has moved would make current balances
    # inaccessible. Do not silently destroy canonical physical/audit lineage.
    raise RuntimeError("0097 has no destructive downgrade. Restore a verified backup or use a reviewed forward migration.")
