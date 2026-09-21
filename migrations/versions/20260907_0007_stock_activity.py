"""stock activity operational history

Revision ID: 20260907_0007
Revises: 20260907_0006
Create Date: 2026-09-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20260907_0007"
down_revision: Union[str, Sequence[str], None] = "20260907_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stock_activities",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("activity_ref", sa.String(length=32), nullable=False),
        sa.Column("inventory_receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("activity_type", sa.String(length=32), nullable=False),
        sa.Column("old_quantity", sa.BigInteger(), nullable=True),
        sa.Column("new_quantity", sa.BigInteger(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("performed_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint("btrim(reason) <> ''", name="ck_stock_activities_reason_not_blank"),
        sa.ForeignKeyConstraint(["inventory_receipt_id"], ["inventory_receipts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["performed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("activity_ref", name="uq_stock_activities_ref"),
    )
    op.create_index("ix_stock_activities_created_id", "stock_activities", ["created_at", "id"], unique=False)
    op.create_index("ix_stock_activities_receipt_id", "stock_activities", ["inventory_receipt_id"], unique=False)
    op.create_index("ix_stock_activities_type_created", "stock_activities", ["activity_type", "created_at"], unique=False)
    op.create_index("ix_stock_activities_performed_by", "stock_activities", ["performed_by"], unique=False)

    # Preserve already-existing Phase 3 stock history. The table is new, so
    # backfill prior Inventory edit audit events and prior full removals once,
    # assigning the same global STA serial convention used by the application.
    op.execute(sa.text("""
        DO $$
        DECLARE
            base_value bigint := COALESCE((
                SELECT last_value FROM reference_counters
                WHERE prefix = 'STA' AND business_date = DATE '1970-01-01'
            ), 0);
            edit_count bigint := 0;
            removal_count bigint := 0;
        BEGIN
            WITH source_rows AS (
                SELECT
                    ae.id AS source_id,
                    ir.id AS receipt_id,
                    ae.actor_id,
                    ae.created_at,
                    COALESCE(NULLIF(btrim(ae.metadata->>'edit_reason'), ''), 'Historical Inventory update') AS reason,
                    ae.metadata,
                    row_number() OVER (ORDER BY ae.created_at, ae.id) AS rn
                FROM audit_events ae
                JOIN inventory_receipts ir ON ir.inventory_ref = ae.reference
                WHERE ae.module = 'inventory' AND ae.action = 'inventory_receipt_edited'
            ), inserted AS (
                INSERT INTO stock_activities (
                    activity_ref, inventory_receipt_id, activity_type, old_quantity, new_quantity,
                    reason, performed_by, created_at, metadata
                )
                SELECT
                    'STA-' || lpad((base_value + rn)::text, 6, '0'),
                    receipt_id,
                    'UPDATED',
                    CASE WHEN (metadata #>> '{changes,received_qty,old}') ~ '^[0-9]+$'
                         THEN (metadata #>> '{changes,received_qty,old}')::bigint ELSE NULL END,
                    CASE WHEN (metadata #>> '{changes,received_qty,new}') ~ '^[0-9]+$'
                         THEN (metadata #>> '{changes,received_qty,new}')::bigint ELSE NULL END,
                    reason,
                    actor_id,
                    created_at,
                    jsonb_build_object(
                        'changes', COALESCE(metadata->'changes', '{}'::jsonb),
                        'changed_fields', COALESCE(metadata->'changed_fields', '[]'::jsonb),
                        'backfilled_from_audit_event_id', source_id
                    )
                FROM source_rows
                RETURNING 1
            )
            SELECT count(*) INTO edit_count FROM inserted;

            WITH source_rows AS (
                SELECT
                    r.id AS removal_id,
                    r.inventory_receipt_id,
                    r.quantity_removed,
                    r.reason,
                    r.removed_by,
                    r.removed_at,
                    row_number() OVER (ORDER BY r.removed_at, r.id) AS rn
                FROM inventory_stock_removals r
            ), inserted AS (
                INSERT INTO stock_activities (
                    activity_ref, inventory_receipt_id, activity_type, old_quantity, new_quantity,
                    reason, performed_by, created_at, metadata
                )
                SELECT
                    'STA-' || lpad((base_value + edit_count + rn)::text, 6, '0'),
                    inventory_receipt_id,
                    'REMOVED',
                    quantity_removed,
                    0,
                    reason,
                    removed_by,
                    removed_at,
                    jsonb_build_object(
                        'quantity_removed', quantity_removed,
                        'backfilled_from_stock_removal_id', removal_id,
                        'password_verified', true
                    )
                FROM source_rows
                RETURNING 1
            )
            SELECT count(*) INTO removal_count FROM inserted;

            IF edit_count + removal_count > 0 THEN
                INSERT INTO reference_counters (prefix, business_date, last_value, updated_at)
                VALUES ('STA', DATE '1970-01-01', base_value + edit_count + removal_count, now())
                ON CONFLICT ON CONSTRAINT uq_reference_counter_prefix_date
                DO UPDATE SET
                    last_value = GREATEST(reference_counters.last_value, EXCLUDED.last_value),
                    updated_at = now();
            END IF;
        END $$;
    """))


def downgrade() -> None:
    op.drop_index("ix_stock_activities_performed_by", table_name="stock_activities")
    op.drop_index("ix_stock_activities_type_created", table_name="stock_activities")
    op.drop_index("ix_stock_activities_receipt_id", table_name="stock_activities")
    op.drop_index("ix_stock_activities_created_id", table_name="stock_activities")
    op.drop_table("stock_activities")
    op.execute(sa.text("DELETE FROM reference_counters WHERE prefix='STA' AND business_date=DATE '1970-01-01'"))
