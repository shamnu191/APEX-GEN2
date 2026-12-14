"""0319 preserve committed BOM identities before refreshing remaining demand."""
from alembic import op

revision = 'life_0031_demand_bom'
down_revision = 'life_0030_raw_inventory'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    op.execute("ALTER TABLE flow_slot_part ADD COLUMN bom_id BIGINT REFERENCES flow_bom(id)")
    op.execute("ALTER TABLE flow_batch_allocation ADD COLUMN bom_id BIGINT REFERENCES flow_bom(id)")
    # The retained Work recipe is the historical source for old slots. A modern
    # ProductionOrder has a stronger explicit immutable snapshot and takes
    # precedence. Unknown historical identity stays NULL for reviewed handling.
    op.execute("""UPDATE flow_slot_part p SET bom_id=COALESCE(
        (SELECT o.bom_id FROM flow_production_order o WHERE o.slot_id=p.slot_id),w.bom_id)
        FROM flow_work w WHERE w.id=p.work_id""")
    op.execute("""UPDATE flow_batch_allocation a SET bom_id=COALESCE(
        (SELECT o.bom_id FROM flow_production_order o WHERE o.id=b.production_order_id),
        (SELECT p.bom_id FROM flow_slot_part p WHERE p.slot_id=b.slot_id AND p.work_id=a.work_id),
        w.bom_id)
        FROM flow_batch b, flow_work w WHERE b.id=a.batch_id AND w.id=a.work_id""")
    op.execute("CREATE INDEX ix_flow_slot_part_bom_id ON flow_slot_part(bom_id)")
    op.execute("CREATE INDEX ix_flow_batch_allocation_bom_id ON flow_batch_allocation(bom_id)")


def downgrade():
    raise RuntimeError('Retain committed BOM provenance; use a reviewed forward correction.')
