"""Restore only blank Life item references, using the immutable original mapping."""
from alembic import op

revision = 'life_0043_refs'
down_revision = 'life_0042_raw'
branch_labels = depends_on = None


def upgrade():
    # 0040 has already assigned every root sequence. An out-of-band import
    # may have bypassed the trigger. Never assign a new number in this repair.
    op.execute("SET LOCAL lock_timeout='8s'")
    op.execute("""
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM flow_work WHERE nullif(btrim(item_line_reference),'') IS NULL) THEN
        -- DDL and updates are transactional. An exclusive lock keeps other
        -- writers out until the protection is restored, including on rollback.
        LOCK TABLE flow_work IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE flow_work DISABLE TRIGGER protect_flow_item_reference;
        UPDATE flow_work AS w
           SET item_line_reference = p.po_ref || '-' || root.item_sequence::text, reference_pending = true
          FROM flow_work AS root
          JOIN purchase_orders p ON p.id = root.po_id
          JOIN purchase_order_lines pl ON pl.purchase_order_id = p.id AND pl.id = root.po_line_id
         WHERE nullif(btrim(w.item_line_reference),'') IS NULL
           AND w.po_id = root.po_id AND w.item_id = root.item_id
           AND root.po_line_id = w.item_root_line_id AND root.po_line_id = root.item_root_line_id
           AND w.item_sequence = root.item_sequence
           AND (nullif(btrim(root.item_line_reference),'') IS NULL OR
                root.item_line_reference = p.po_ref || '-' || root.item_sequence::text);
        ALTER TABLE flow_work ENABLE TRIGGER protect_flow_item_reference;
        IF EXISTS (SELECT 1 FROM flow_work WHERE nullif(btrim(item_line_reference),'') IS NULL) THEN
          RAISE EXCEPTION 'A missing Life reference has an inconsistent original mapping';
        END IF;
      END IF;
    END $$""")


def downgrade():
    raise RuntimeError('Permanent Life references require a forward upgrade.')
