"""0313 automatic Quarantine entry and optional quality attachments.

Existing receipts, physical positions, decisions and documents are retained.
Only new production uses the split Quarantine/released-position representation.
"""
from alembic import op

revision = 'life_0026_quarantine_ui'
down_revision = 'life_0025_workflow'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    op.execute("""ALTER TABLE flow_batch
        ADD COLUMN managed_quarantine BOOLEAN NOT NULL DEFAULT false,
        ADD COLUMN released_position_id BIGINT REFERENCES inventory_receipt_locations(id),
        ADD CONSTRAINT uq_flow_batch_released_position_0313 UNIQUE(released_position_id),
        ADD CONSTRAINT ck_flow_batch_managed_release_0313
            CHECK(released_position_id IS NULL OR managed_quarantine),
        ADD CONSTRAINT ck_flow_batch_separate_positions_0313
            CHECK(released_position_id IS NULL OR released_position_id <> inventory_position_id),
        ADD CONSTRAINT ck_flow_batch_released_destination_0313
            CHECK(NOT managed_quarantine OR released_qty = 0 OR released_position_id IS NOT NULL)
    """)
    # 0309 created an unnamed check; resolve its actual PostgreSQL name by its
    # exact participating columns. Never drop a test-status or identity guard.
    op.execute("""DO $$
        DECLARE guard RECORD;
        BEGIN
            FOR guard IN SELECT c.conname FROM pg_constraint c
             WHERE c.conrelid='flow_quality_check'::regclass AND c.contype='c'
               AND pg_get_constraintdef(c.oid) LIKE '%evidence_required%'
               AND pg_get_constraintdef(c.oid) LIKE '%document_id%'
               AND pg_get_constraintdef(c.oid) LIKE '%PASSED%'
            LOOP
                EXECUTE format('ALTER TABLE flow_quality_check DROP CONSTRAINT %I', guard.conname);
            END LOOP;
        END $$""")


def downgrade():
    raise RuntimeError('Preserve Quarantine movements, release destinations and Quality history with a reviewed forward repair.')
