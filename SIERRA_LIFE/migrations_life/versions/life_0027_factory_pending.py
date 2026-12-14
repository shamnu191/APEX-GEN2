"""0314 Quality releases enter the existing Pending Allocation queue.

FACTORY inbound rows reference the original controlled FG inventory receipt.
No existing stock, receipts, batches, placements or releases are moved here.
"""
from alembic import op

revision = 'life_0027_factory_pending'
down_revision = 'life_0026_quarantine_ui'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    op.execute("ALTER TABLE inbound_receipts DROP CONSTRAINT ck_inbound_receipts_source_type")
    op.execute("""ALTER TABLE inbound_receipts ADD CONSTRAINT ck_inbound_receipts_source_type
        CHECK(source_type IN ('PURCHASE','DIRECT','FACTORY'))""")
    op.execute("""ALTER TABLE inbound_receipts ADD CONSTRAINT ck_inbound_factory_lineage_0314
        CHECK(source_type <> 'FACTORY' OR
              (purchase_order_id IS NULL AND shipment_id IS NULL AND dispatch_id IS NULL))""")


def downgrade():
    raise RuntimeError('Preserve released factory stock and placement history with a reviewed forward repair.')
