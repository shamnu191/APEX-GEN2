"""Restore exact production lot links without replaying QA or warehouse moves."""
from alembic import op
import sqlalchemy as sa

revision = 'life_0048_qa_0334'
down_revision = 'life_0047_sync'
branch_labels = depends_on = None


def upgrade():
    # Production completion and QA use the same transaction fence. A displayed
    # status is never evidence for an inventory write. Most affected records
    # already have positions and are recovered solely by the register query.
    db = op.get_bind()
    db.execute(sa.text("SELECT pg_advisory_xact_lock(309110)"))
    db.execute(sa.text("""
    DO $repair$
    DECLARE
        lot record;
        receipt bigint;
        position_id bigint;
        serial_value bigint;
        label text;
    BEGIN
        FOR lot IN
            SELECT b.*, 'FG-' || b.id AS ref,
                   COALESCE((SELECT sum(a.dispatched_qty) FROM flow_batch_allocation a
                             WHERE a.batch_id=b.id), 0) AS shipped
              FROM flow_batch b
             WHERE b.status='COMPLETED' AND NOT b.is_run AND b.produced_qty>0
               AND b.inventory_position_id IS NULL AND b.quarantine_at IS NOT NULL
               AND (b.production_order_id IS NOT NULL OR b.slot_id IS NOT NULL)
             ORDER BY b.id FOR UPDATE OF b
        LOOP
            -- The immutable lot reference and every physical identity must
            -- agree, including the original source and any released balance.
            SELECT r.id, p.id INTO receipt, position_id
              FROM inventory_receipts r
              JOIN inventory_receipt_locations p ON p.receipt_id=r.id
             WHERE r.inventory_ref=lot.ref AND r.item_id=lot.item_id
               AND r.batch=lot.batch_number AND r.mfg_date=lot.mfg_date AND r.exp_date=lot.exp_date
               AND r.received_qty=lot.produced_qty AND r.stock_issue_is_control
               AND r.stock_issue_status='ACTIVE' AND r.sfda_status='CLEARED'
               AND p.location_id=lot.location_id
               AND p.quantity=lot.produced_qty -
                   CASE WHEN lot.managed_quarantine THEN lot.released_qty ELSE lot.shipped END
               AND NOT EXISTS (SELECT 1 FROM inventory_stock_removals WHERE inventory_receipt_id=r.id)
               AND NOT EXISTS (SELECT 1 FROM flow_batch x WHERE x.inventory_position_id=p.id OR x.released_position_id=p.id)
               AND (SELECT sum(s.quantity) FROM inventory_receipt_locations s WHERE s.receipt_id=r.id)
                   =lot.produced_qty-lot.shipped
               AND (lot.released_position_id IS NULL OR EXISTS (
                   SELECT 1 FROM inventory_receipt_locations d
                    WHERE d.id=lot.released_position_id AND d.receipt_id=r.id AND d.id<>p.id))
               FOR UPDATE OF r,p;
            label := 'Original quarantine position restored';
            IF position_id IS NULL THEN
                -- Only a provably unposted, wholly untouched completion at
                -- the protected quarantine location may create inventory.
                -- Never refill a removed lot, a partial release, an approval
                -- or a conflicting receipt. Leave ambiguous rows blocked.
                IF NOT lot.managed_quarantine OR lot.held OR lot.released_qty<>0
                   OR lot.rejected_qty<>0 OR lot.released_position_id IS NOT NULL
                   OR lot.shipped<>0 OR lot.completion_id IS NULL
                   OR EXISTS (SELECT 1 FROM inventory_receipts r WHERE r.inventory_ref=lot.ref
                              OR (r.item_id=lot.item_id AND upper(btrim(r.batch))=upper(btrim(lot.batch_number))))
                   OR EXISTS (SELECT 1 FROM stock_activities s WHERE s.source_reference=lot.ref
                              OR (s.item_id=lot.item_id AND s.metadata->>'batch_id'=lot.id::text))
                   OR EXISTS (SELECT 1 FROM flow_quality_approval WHERE batch_id=lot.id)
                   OR EXISTS (SELECT 1 FROM flow_quality_decision WHERE batch_id=lot.id)
                   OR EXISTS (SELECT 1 FROM flow_quality_check WHERE batch_id=lot.id AND status<>'PENDING')
                   OR NOT EXISTS (SELECT 1 FROM locations l JOIN warehouses w ON w.id=l.warehouse_id
                          WHERE l.id=lot.location_id AND l.location_ref='FG-QUARANTINE'
                            AND l.location_kind='WAREHOUSE_HOLDING' AND l.is_system AND l.is_active
                            AND w.warehouse_code='SL-QUARANTINE' AND w.is_active
                            AND w.description='APEX_FACTORY_QUARANTINE_V1')
                   OR NOT EXISTS (
                       SELECT 1 FROM flow_production_completion c
                         JOIN flow_production_order o ON o.id=c.order_id
                         JOIN flow_work w ON w.id=o.work_id
                         JOIN flow_batch_allocation a ON a.batch_id=lot.id AND a.work_id=w.id
                        WHERE c.id=lot.completion_id AND o.id=lot.production_order_id
                          AND o.status IN ('RUNNING','COMPLETED') AND w.item_id=lot.item_id
                          AND o.line_id=lot.line_id AND w.line_id=o.line_id
                          AND a.schedule_id=o.schedule_id AND a.bom_id=o.bom_id
                          AND a.produced_qty=lot.produced_qty AND a.released_qty=0 AND a.rejected_qty=0
                          AND NOT EXISTS (SELECT 1 FROM flow_batch_allocation f WHERE f.batch_id=lot.id AND f.id<>a.id)
                          AND c.qty=(SELECT sum(x.produced_qty) FROM flow_batch x WHERE x.completion_id=c.id)
                          AND o.produced_qty=(SELECT sum(y.qty) FROM flow_production_completion y WHERE y.order_id=o.id))
                THEN
                    CONTINUE;
                END IF;
                INSERT INTO inventory_receipts
                    (inventory_ref,item_id,batch,received_qty,mfg_date,exp_date,sfda_status,
                     stock_issue_status,stock_issue_is_control,stock_issue_reason,created_at,updated_at)
                VALUES (lot.ref,lot.item_id,lot.batch_number,lot.produced_qty,lot.mfg_date,lot.exp_date,
                        'CLEARED','ACTIVE',true,'Factory-controlled lot. Use Quarantine & Quality / Finished Goods.',now(),now())
                RETURNING id INTO receipt;
                INSERT INTO inventory_receipt_locations (receipt_id,location_id,quantity,created_at,updated_at)
                VALUES (receipt,lot.location_id,lot.produced_qty,now(),now()) RETURNING id INTO position_id;
                INSERT INTO reference_counters(prefix,business_date,last_value,updated_at)
                VALUES ('STA',DATE '1970-01-01',1,now())
                ON CONFLICT (prefix,business_date) DO UPDATE
                    SET last_value=reference_counters.last_value+1, updated_at=now()
                RETURNING last_value INTO serial_value;
                label := 'Unposted production completion recovered into quarantine';
                INSERT INTO stock_activities
                    (activity_ref,inventory_receipt_id,item_id,activity_type,source_reference,reason,old_quantity,
                     new_quantity,quantity_in,to_location_id,metadata,created_at)
                VALUES ('STA-'||lpad(serial_value::text,greatest(6,length(serial_value::text)),'0'),
                        receipt,lot.item_id,'FG_RECEIPT',lot.ref,label,0,lot.produced_qty,lot.produced_qty,
                        lot.location_id,jsonb_build_object('batch_id',lot.id::text,'batch',lot.batch_number,
                        'migration','life_0048_qa_0334'),now());
                INSERT INTO flow_quality_check(batch_id,definition_id,name,status,evidence_required)
                    SELECT lot.id,t.id,t.name,'PENDING',false FROM flow_check_definition t
                    WHERE t.active AND t.item_id=lot.item_id AND NOT EXISTS (
                        SELECT 1 FROM flow_quality_check q WHERE q.batch_id=lot.id AND (q.definition_id=t.id OR q.name=t.name));
            END IF;
            -- Update only the missing link. No QA invalidation triggers,
            -- inferred customer links, source quantities or approvals change.
            UPDATE flow_batch SET inventory_position_id=position_id, revision=revision+1
             WHERE id=lot.id AND inventory_position_id IS NULL;
            INSERT INTO audit_events (created_at,module,entity_type,entity_id,reference,action,summary,metadata)
            VALUES (now(),'flow_quality','flow_batch',lot.id,lot.ref,'quarantine_recovery_0334',label,
                    jsonb_build_object('inventory_position_id',position_id::text,'receipt_id',receipt::text,
                        'production_order_id',lot.production_order_id::text,'batch',lot.batch_number));
        END LOOP;
    END $repair$
    """))


def downgrade():
    raise RuntimeError('Preserve the original production and warehouse history. Use a reviewed forward migration.')
