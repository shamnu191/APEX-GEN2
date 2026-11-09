"""Add idempotent Warehouse Holding reservation-release history only.

Revision ID: 20261022_0091
Revises: 20261022_0090 (supports both authentic original variants)
Version B is reconciled transactionally before action tables are added.
No stock posting or edits to migration 0090. Original B records are retained.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261022_0091"
down_revision = "20261022_0090"
branch_labels = None
depends_on = None


def upgrade():
    # This unapplied migration is the first common successor of the two 0090
    # implementations. Reconcile the verified B schema; fail closed on unknown
    # or mixed schemas. Never stamp, reset, or change physical stock quantities.
    from alembic import context
    if not context.is_offline_mode():
        import importlib.util
        from pathlib import Path
        path = Path(__file__).resolve().parents[1] / "holding_0090_compat.py"
        spec = importlib.util.spec_from_file_location("holding_0090_compat", path)
        compat = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(compat)
        compat.ensure_current_holding_schema(op.get_bind())
    op.create_table(
        "warehouse_holding_actions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("holding_id", sa.BigInteger(), sa.ForeignKey("warehouse_stock_holdings.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("idempotency_key", sa.String(36), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("transfer_out_id", sa.BigInteger(), sa.ForeignKey("transfer_outs.id", ondelete="RESTRICT")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("actor_id", "idempotency_key", name="uq_whha_actor_request"),
        sa.CheckConstraint("kind IN ('CREATE','RELEASE','CANCEL','TRANSFER')", name="ck_whha_kind"),
        sa.CheckConstraint("btrim(reason) <> ''", name="ck_whha_reason"),
    )
    op.create_index("ix_whha_holding_date", "warehouse_holding_actions", ["holding_id", "created_at", "id"])
    op.create_table(
        "warehouse_holding_action_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("action_id", sa.BigInteger(), sa.ForeignKey("warehouse_holding_actions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("holding_line_id", sa.BigInteger(), sa.ForeignKey("warehouse_stock_holding_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("holding_position_id", sa.BigInteger(), sa.ForeignKey("warehouse_stock_holding_positions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("inventory_receipt_id", sa.BigInteger(), sa.ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("inventory_allocation_id", sa.BigInteger(), sa.ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("held_before_qty", sa.BigInteger(), nullable=False),
        sa.Column("held_after_qty", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("action_id", "holding_position_id", name="uq_whhal_action_position"),
        sa.CheckConstraint("quantity > 0 AND held_before_qty >= quantity AND held_after_qty = held_before_qty - quantity", name="ck_whhal_balance"),
    )
    op.create_index("ix_whhal_line_action", "warehouse_holding_action_lines", ["holding_line_id", "action_id"])


def downgrade():
    # Release history is business audit data. No destructive reverse operation.
    raise RuntimeError("Warehouse Holding action history must be preserved. Automated downgrade is disabled; use an approved backup recovery procedure.")
