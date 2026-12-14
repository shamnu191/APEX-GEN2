"""0319 canonical Inventory flags and exact, retry-safe partial removal events."""
from alembic import op
import sqlalchemy as sa

revision = 'life_0032_inventory_actions'
down_revision = 'life_0031_demand_bom'
branch_labels = depends_on = None


def upgrade():
    if op.get_bind().scalar(sa.text("SELECT workspace FROM apex_database_identity WHERE id=1")) != 'life':
        raise RuntimeError('Inventory action migration requires the existing Sierra Life database identity.')
    op.execute("SET LOCAL lock_timeout='8s'")
    op.execute("ALTER TABLE inventory_receipts ADD COLUMN stock_issue_is_control BOOLEAN NOT NULL DEFAULT FALSE")
    # Only the exact existing factory receipt/position/batch relationship may
    # identify the old internal control marker. Unknown ACTIVE rows stay flagged.
    op.execute("""UPDATE inventory_receipts r SET stock_issue_is_control=TRUE
      FROM inventory_receipt_locations p JOIN flow_batch b ON b.inventory_position_id=p.id
      WHERE p.receipt_id=r.id AND r.inventory_ref='FG-'||b.id::text
        AND r.item_id=b.item_id AND r.batch=b.batch_number
        AND r.received_qty=b.produced_qty
        AND r.mfg_date IS NOT DISTINCT FROM b.mfg_date
        AND r.exp_date IS NOT DISTINCT FROM b.exp_date
        AND r.stock_issue_status='ACTIVE'
        AND r.stock_issue_reason='Factory-controlled lot. Use Quarantine & Quality / Finished Goods.'
        AND NOT EXISTS(SELECT 1 FROM stock_activities a WHERE a.inventory_receipt_id=r.id
                       AND a.activity_type='STOCK_ISSUE_FLAGGED')""")
    op.execute("ALTER TABLE inventory_receipts ADD CONSTRAINT ck_inventory_receipts_system_control_0319 CHECK(NOT stock_issue_is_control OR stock_issue_status='ACTIVE')")
    op.execute("ALTER TABLE stock_activities ALTER COLUMN internal_quantity TYPE NUMERIC(29,9) USING internal_quantity::numeric")
    op.execute("ALTER TABLE stock_activities ADD COLUMN action_key VARCHAR(64), ADD COLUMN balance_allocation_id BIGINT REFERENCES inventory_receipt_locations(id) ON DELETE RESTRICT")
    op.execute("ALTER TABLE stock_activities ADD CONSTRAINT uq_stock_activity_action_key_0319 UNIQUE(action_key)")
    op.execute("ALTER TABLE stock_activities ADD CONSTRAINT ck_stock_activity_removal_shape_0319 CHECK(balance_allocation_id IS NULL OR (activity_type IN ('REMOVED','RAW_ISSUE','RAW_RETURN') AND internal_quantity IS NULL AND ((COALESCE(quantity_out,0)>0 AND COALESCE(quantity_in,0)=0) OR (COALESCE(quantity_in,0)>0 AND COALESCE(quantity_out,0)=0)) AND (activity_type!='REMOVED' OR action_key IS NOT NULL)))")
    op.execute("CREATE INDEX ix_stock_activity_removal_position_0319 ON stock_activities(balance_allocation_id) INCLUDE(quantity_in,quantity_out,activity_type) WHERE balance_allocation_id IS NOT NULL")
    op.execute("""CREATE FUNCTION apex_stock_removal_guard_0319() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE source_receipt BIGINT; source_item BIGINT;
    BEGIN
      IF TG_OP='DELETE' THEN
        IF OLD.balance_allocation_id IS NOT NULL THEN RAISE EXCEPTION 'Canonical stock activity cannot be deleted'; END IF;
        RETURN OLD;
      END IF;
      IF TG_OP='UPDATE' AND OLD.balance_allocation_id IS NOT NULL THEN
        IF NEW.balance_allocation_id IS DISTINCT FROM OLD.balance_allocation_id OR
           NEW.inventory_receipt_id IS DISTINCT FROM OLD.inventory_receipt_id OR NEW.item_id IS DISTINCT FROM OLD.item_id OR
           NEW.quantity_out IS DISTINCT FROM OLD.quantity_out OR NEW.quantity_in IS DISTINCT FROM OLD.quantity_in OR
           NEW.activity_type IS DISTINCT FROM OLD.activity_type OR NEW.action_key IS DISTINCT FROM OLD.action_key THEN
          RAISE EXCEPTION 'Recorded stock removal is immutable; use a reviewed forward correction';
        END IF;
      END IF;
      IF NEW.balance_allocation_id IS NOT NULL THEN
        SELECT p.receipt_id,r.item_id INTO source_receipt,source_item FROM inventory_receipt_locations p JOIN inventory_receipts r ON r.id=p.receipt_id WHERE p.id=NEW.balance_allocation_id FOR KEY SHARE OF p,r;
        IF source_receipt IS DISTINCT FROM NEW.inventory_receipt_id OR source_item IS DISTINCT FROM NEW.item_id THEN
          RAISE EXCEPTION 'Removal position does not belong to the recorded receipt';
        END IF;
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("CREATE TRIGGER apex_stock_removal_guard_0319 BEFORE INSERT OR UPDATE OR DELETE ON stock_activities FOR EACH ROW EXECUTE FUNCTION apex_stock_removal_guard_0319()")


def downgrade():
    raise RuntimeError('Keep stock identities, flags and removal history; use a reviewed forward migration.')
