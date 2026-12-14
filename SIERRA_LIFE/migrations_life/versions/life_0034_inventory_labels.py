"""0321 local regulatory provenance and verified human-readable actor snapshots."""
from alembic import op
import sqlalchemy as sa

revision = 'life_0034_inventory_labels'
down_revision = 'life_0033_material_refresh'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    op.add_column('users', sa.Column('display_name_snapshot', sa.String(200), nullable=True))
    op.add_column('inventory_receipts', sa.Column('creator_name_snapshot', sa.String(200), nullable=True))
    # Local known names only. Never infer a person from an email or identity: ID.
    op.execute("""UPDATE users u SET display_name_snapshot=COALESCE(
        (SELECT NULLIF(BTRIM(p.display_name),'') FROM sales_profiles p WHERE p.user_id=u.id
           AND p.display_name !~* '^(identity:|retired:|[0-9]+$)'),
        CASE WHEN u.username !~* '^(identity:|retired:|[0-9]+$)' THEN NULLIF(BTRIM(u.username),'') END)""")
    op.execute('''UPDATE inventory_receipts r SET creator_name_snapshot=u.display_name_snapshot
                  FROM users u WHERE u.id=r.created_by AND u.display_name_snapshot IS NOT NULL''')
    op.drop_constraint('ck_inventory_receipts_sfda_status', 'inventory_receipts', type_='check')
    op.create_check_constraint('ck_inventory_receipts_sfda_status', 'inventory_receipts',
        "sfda_status IN ('CLEARED','PENDING','NOT_RECORDED','NOT_APPLICABLE')")
    # The previous neutral value is proven normal inventory by the actual RAW
    # profile, verified local trace and original receipt activity. Actual PENDING
    # is corrected only if its original audited creation explicitly recorded a
    # neutral status and there is no later SFDA decision. Ambiguity stays held.
    op.execute('''WITH eligible AS MATERIALIZED (
       SELECT r.id,r.inventory_ref,r.sfda_status FROM inventory_receipts r
       JOIN flow_item i ON i.item_id=r.item_id AND i.kind='RAW'
       WHERE r.sfda_status IN ('NOT_RECORDED','PENDING')
         AND r.shipment_id IS NULL AND r.dispatch_id IS NULL AND r.warehouse_receipt_id IS NULL
         AND EXISTS(SELECT 1 FROM inventory_receipt_locations p JOIN flow_raw_lot l ON l.allocation_id=p.id
           WHERE p.receipt_id=r.id AND l.owner='FACTORY' AND l.customer_id IS NULL
             AND l.status='INVENTORY' AND l.inventory_verified_at IS NOT NULL AND l.inventory_review_reason IS NULL)
         AND (r.sfda_status='NOT_RECORDED' OR (
           EXISTS(SELECT 1 FROM audit_events a WHERE a.entity_type='inventory_receipt' AND a.entity_id=r.id
             AND a.action='inventory_receipt_created' AND a.metadata->>'sfda_status' IN ('NOT_RECORDED','NOT_APPLICABLE'))
           AND NOT EXISTS(SELECT 1 FROM stock_activities a WHERE a.inventory_receipt_id=r.id
               AND (a.activity_type LIKE 'SFDA%' OR a.metadata ? 'new_sfda_status'))
           AND NOT EXISTS(SELECT 1 FROM audit_events a WHERE a.entity_type='inventory_receipt' AND a.entity_id=r.id
               AND a.action <> 'inventory_receipt_created' AND (a.action LIKE '%sfda%' OR a.metadata ? 'new_sfda_status'))))
       ), changed AS (
       UPDATE inventory_receipts r SET sfda_status='NOT_APPLICABLE',updated_at=CURRENT_TIMESTAMP
       FROM eligible e WHERE r.id=e.id RETURNING r.id,r.inventory_ref,e.sfda_status AS previous
       ) INSERT INTO audit_events(module,action,summary,entity_type,entity_id,reference,metadata,created_at)
         SELECT 'inventory','regulatory_provenance_corrected',
           'Verified normal raw inventory uses Not applicable; no regulatory clearance was recorded.',
           'inventory_receipt',id,inventory_ref,
           jsonb_build_object('workspace','life','migration','life_0034_inventory_labels',
             'previous_sfda_status',previous,'new_sfda_status','NOT_APPLICABLE',
             'reason','Verified RAW profile and normal Inventory receipt provenance; genuine or ambiguous holds preserved'),
           CURRENT_TIMESTAMP FROM changed''')


def downgrade():
    raise RuntimeError('Identity snapshots and audited regulatory provenance require a reviewed forward correction.')
