"""Verify raw trace identities against the existing Inventory; no stock recreated."""
from alembic import op
import sqlalchemy as sa

revision='life_0030_raw_inventory'
down_revision='life_0029_inventory_batches'
branch_labels=None
depends_on=None


def upgrade():
    # The 0023 guard used ACTIVE for both genuine flags and the retired raw
    # inspection marker. Keep immutable source identities and the independent
    # finished-product control, while allowing normal raw flag/unflag states.
    # Raw eligibility is an actual Item FK/profile decision, never a ref prefix.
    op.drop_constraint('ck_receipt_raw_optional_dates','inventory_receipts',type_='check')
    op.execute('''CREATE OR REPLACE FUNCTION flow_stock_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE raw_item BOOLEAN;
    BEGIN
      SELECT EXISTS(SELECT 1 FROM flow_item WHERE item_id=NEW.item_id AND kind='RAW') INTO raw_item;
      IF NOT raw_item AND (NEW.mfg_date IS NULL OR NEW.exp_date IS NULL OR NEW.received_qty<>trunc(NEW.received_qty)) THEN
        RAISE EXCEPTION 'Non-raw stock requires batch dates and whole-piece quantities';
      END IF;
      IF TG_OP='UPDATE' THEN
        IF (OLD.inventory_ref LIKE 'RM-%' OR OLD.inventory_ref LIKE 'FG-%' OR
            EXISTS(SELECT 1 FROM flow_raw_lot lot JOIN inventory_receipt_locations p ON p.id=lot.allocation_id
                   WHERE p.receipt_id=OLD.id)) AND
           (OLD.received_qty IS DISTINCT FROM NEW.received_qty OR NEW.item_id IS DISTINCT FROM OLD.item_id OR
            OLD.inventory_ref IS DISTINCT FROM NEW.inventory_ref OR OLD.batch IS DISTINCT FROM NEW.batch OR
            OLD.exp_date IS DISTINCT FROM NEW.exp_date OR OLD.mfg_date IS DISTINCT FROM NEW.mfg_date) THEN
          RAISE EXCEPTION 'Original material/production receipt identity and quantity are immutable; use an authorized Inventory movement';
        END IF;
        IF OLD.inventory_ref LIKE 'FG-%' AND NEW.stock_issue_status<>'ACTIVE' THEN
          RAISE EXCEPTION 'Finished-product stock retains its independent Quarantine and Quality control';
        END IF;
      END IF;
      RETURN NEW;
    END $$''')
    op.execute('DROP TRIGGER flow_stock_guard ON inventory_receipts')
    op.execute('CREATE TRIGGER flow_stock_guard BEFORE INSERT OR UPDATE ON inventory_receipts FOR EACH ROW EXECUTE FUNCTION flow_stock_guard()')
    op.add_column('flow_raw_lot',sa.Column('inventory_verified_at',sa.DateTime(timezone=True),nullable=True))
    op.add_column('flow_raw_lot',sa.Column('inventory_review_reason',sa.Text(),nullable=True))
    op.drop_constraint('ck_flow_lot_quality','flow_raw_lot',type_='check')
    op.create_check_constraint('ck_flow_lot_quality','flow_raw_lot',
        "status IN ('INVENTORY','INSPECTION','QUARANTINE','HOLD','RELEASED','REJECTED')")
    op.drop_constraint('ck_inventory_receipts_sfda_status','inventory_receipts',type_='check')
    op.create_check_constraint('ck_inventory_receipts_sfda_status','inventory_receipts',
        "sfda_status IN ('CLEARED','PENDING','NOT_RECORDED')")
    op.execute(sa.text('CREATE INDEX IF NOT EXISTS ix_flow_raw_lot_inventory_review ON flow_raw_lot (id) WHERE inventory_verified_at IS NULL OR inventory_review_reason IS NOT NULL'))
    from SIERRA_LIFE.app.modules.flow.raw_inventory_reconcile import reconcile_all
    reconcile_all(op.get_bind(),reason='APEX 0319 verified canonical Inventory trace migration')


def downgrade():
    # Neutral verification and audit evidence cannot be downgraded into a
    # fabricated Quality release or into inaccessible stock.
    raise RuntimeError('Raw inventory simplification is an audited forward migration; restore an approved application/database backup to revert.')
