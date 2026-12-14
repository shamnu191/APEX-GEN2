"""Bounded, idempotent reconciliation of raw trace identities, never quantities.

The migration and administrator review command use the same factual checks.
No action here transfers third-party ownership or records a Quality decision.
"""
from hashlib import sha256
import json
from sqlalchemy import text

LEGACY_REASON = 'Controlled raw material lot'

_QUERY = '''
SELECT p.id AS allocation_id,p.receipt_id,p.location_id,p.quantity::text AS base_quantity,
 r.inventory_ref,r.item_id,r.stock_issue_status,r.stock_issue_reason,r.sfda_status,
 r.exp_date,r.created_at::date AS received_on,r.updated_at::text AS receipt_updated,
 p.updated_at::text AS position_updated,r.purchase_order_id,r.purchase_order_line_id,
 lot.id AS lot_id,lot.owner,lot.customer_id,lot.supplier_id,lot.status,
 lot.inventory_verified_at::text AS inventory_verified_at,lot.inventory_review_reason,
 i.supplier_id AS item_supplier_id,po.supplier_id AS po_supplier_id,
 (f.kind='RAW' AND i.is_active AND NOT i.uom_correction_required AND u.is_active) AS profile_ok,
 (l.is_active AND w.is_active AND w.warehouse_code<>'SL-QUARANTINE' AND
   (l.location_kind IN ('PHYSICAL','UNALLOCATED') OR
    (l.location_kind='AISLE' AND l.allocation_eligible AND
     UPPER(BTRIM(COALESCE(l.aisle_purpose,''))) IN ('','TEMPORARY_STORAGE_DESIGNATION')))) AS location_ok,
 ((r.purchase_order_id IS NULL AND r.purchase_order_line_id IS NULL) OR
  (pl.id IS NOT NULL AND pl.purchase_order_id=r.purchase_order_id AND pl.item_id=r.item_id
   AND NOT EXISTS(SELECT 1 FROM life_customer_orders co WHERE co.purchase_order_id=r.purchase_order_id))) AS source_ok,
 EXISTS(SELECT 1 FROM audit_events ae WHERE ae.entity_type='inventory_receipt' AND ae.entity_id=r.id
          AND ae.module='inventory' AND ae.action='inventory_receipt_created') AS ordinary_entry_evidence,
 (EXISTS(SELECT 1 FROM stock_activities sa WHERE sa.inventory_receipt_id=r.id
           AND sa.activity_type='STOCK_ISSUE_FLAGGED') OR
  EXISTS(SELECT 1 FROM audit_events ae WHERE ae.entity_type='inventory_receipt' AND ae.entity_id=r.id
           AND ae.action='stock_issue_flagged')) AS manual_flag_evidence,
 EXISTS(SELECT 1 FROM inventory_stock_removals rm WHERE rm.inventory_receipt_id=r.id) AS removed,
 (r.exp_date < (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Riyadh')::date) AS expired
FROM inventory_receipt_locations p
JOIN inventory_receipts r ON r.id=p.receipt_id
JOIN items i ON i.id=r.item_id
LEFT JOIN flow_item f ON f.item_id=i.id
LEFT JOIN item_measurement_units u ON u.id=i.uom_id
JOIN locations l ON l.id=p.location_id
JOIN warehouses w ON w.id=l.warehouse_id
LEFT JOIN flow_raw_lot lot ON lot.allocation_id=p.id
LEFT JOIN purchase_order_lines pl ON pl.id=r.purchase_order_line_id
LEFT JOIN purchase_orders po ON po.id=pl.purchase_order_id
WHERE (f.kind='RAW' OR lot.id IS NOT NULL) AND p.id>:after_id
  AND (:all_ids OR p.id=ANY(CAST(:ids AS bigint[])))
ORDER BY p.id LIMIT :limit
'''


def inspect_positions(connection, *, ids=None, after_id=0, limit=200):
    limit=max(1,min(int(limit),1000))
    selected=sorted({int(value) for value in ids}) if ids is not None else []
    if any(value<=0 or value>=2**63 for value in selected) or len(selected)>1000:
        raise ValueError('Review at most 1000 valid permanent position IDs per request.')
    return [dict(row) for row in connection.execute(text(_QUERY),dict(
        ids=selected,all_ids=ids is None,after_id=int(after_id),limit=limit)).mappings()]


def decision(row):
    """Return the exact safe trace correction and retained restriction."""
    problem=None
    if not row['profile_ok']:
        problem='Review the actual raw Item identity and active stock UOM.'
    elif not row['source_ok']:
        problem='Receipt and native supplier PO/item identities conflict.'
    elif row['lot_id'] is None and not row['ordinary_entry_evidence']:
        problem='Missing trace has no verified normal Inventory entry evidence.'
    elif row['lot_id'] and (row['owner']!='FACTORY' or row['customer_id'] is not None):
        problem='Third-party ownership retained; authorized ownership review is required.'
    elif not row['location_ok']:
        problem='Location is inactive, not approved storage, or finished-product quarantine.'
    obsolete_marker=(row['stock_issue_status']=='ACTIVE' and row['stock_issue_reason']==LEGACY_REASON
                     and not row['manual_flag_evidence'])
    restrictions=[]
    if row['removed']:
        restrictions.append('removed stock')
    if row['expired']:
        restrictions.append('expired stock')
    if row['sfda_status']=='PENDING':
        restrictions.append('existing regulatory hold')
    if row['status'] in ('HOLD','REJECTED','QUARANTINE'):
        restrictions.append('explicit '+row['status'].lower())
    if row['stock_issue_status']=='ACTIVE' and not obsolete_marker:
        restrictions.append('actual unresolved batch flag')
    status=row['status'] or 'INVENTORY'
    if not problem and status=='INSPECTION' and not restrictions:
        status='INVENTORY'
    # Old inspection is changed only when it was the sole obsolete restriction.
    if not problem and status=='INSPECTION' and restrictions:
        problem='Legacy inspection retained with '+', '.join(restrictions)+'. Review the actual restriction first.'
    safe=not problem
    return dict(safe=safe,status=status,clear_marker=bool(safe and obsolete_marker and not restrictions),
                review_reason=problem,restrictions=restrictions)


def snapshot(rows):
    safe_rows=[dict(row) for row in rows]
    return sha256(json.dumps(safe_rows,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()


def apply_rows(connection, rows, *, actor_id=None, reason):
    """Caller owns its local transaction. Existing quantities are never written."""
    updates=[]; creates=[]; audits=[]; clear_receipts={}; affected=set()
    for row in rows:
        action=decision(row)
        prior={'status':row['status'],'flag':row['stock_issue_status'],
               'verified_at':row['inventory_verified_at'],'review_reason':row['inventory_review_reason']}
        if row['lot_id'] is None:
            if not action['safe']:
                continue
            creates.append(dict(allocation_id=row['allocation_id'],
                supplier_id=row['po_supplier_id'] or row['item_supplier_id'],received_on=row['received_on']))
            changed=True
        else:
            changed=(action['status']!=row['status'] or action['review_reason']!=row['inventory_review_reason']
                     or (action['safe'] and not row['inventory_verified_at'])
                     or (not action['safe'] and row['inventory_verified_at'] is not None))
            if changed:
                updates.append(dict(lot_id=row['lot_id'],status=action['status'],safe=action['safe'],
                    review_reason=action['review_reason']))
        if action['clear_marker']:
            clear_receipts[row['receipt_id']]=row
            changed=True
        if changed:
            affected.add(row['item_id'])
            after={'status':action['status'],'flag':'CLEAR' if action['clear_marker'] else row['stock_issue_status'],
                'canonical_position_verified':action['safe'],'review_reason':action['review_reason']}
            audits.append(dict(actor_id=actor_id,entity_id=row['allocation_id'],reference=row['inventory_ref'],
                summary='Canonical raw Inventory trace reviewed; physical quantities and ownership unchanged.',
                metadata=json.dumps(dict(reason=reason,receipt_id=str(row['receipt_id']),
                    allocation_id=str(row['allocation_id']),prior=prior,after=after,
                    retained_restrictions=action['restrictions']),default=str)))
    if creates:
        connection.execute(text('''INSERT INTO flow_raw_lot
            (allocation_id,supplier_id,customer_id,owner,received_on,status,inventory_verified_at,notes)
            VALUES(:allocation_id,:supplier_id,NULL,'FACTORY',:received_on,'INVENTORY',CURRENT_TIMESTAMP,
                   'Verified normal Inventory source; no quantity created')
            ON CONFLICT(allocation_id) DO NOTHING'''),creates)
    if updates:
        connection.execute(text('''UPDATE flow_raw_lot SET status=:status,
            inventory_verified_at=CASE WHEN :safe THEN COALESCE(inventory_verified_at,CURRENT_TIMESTAMP) ELSE NULL END,
            inventory_review_reason=:review_reason WHERE id=:lot_id'''),updates)
    if clear_receipts:
        connection.execute(text('''UPDATE inventory_receipts SET stock_issue_status='CLEAR',
            stock_issue_reason=NULL,updated_at=CURRENT_TIMESTAMP
            WHERE id=ANY(CAST(:ids AS bigint[])) AND stock_issue_status='ACTIVE'
              AND stock_issue_reason=:reason'''),dict(ids=sorted(clear_receipts),reason=LEGACY_REASON))
    if audits:
        connection.execute(text('''INSERT INTO audit_events
            (created_at,actor_id,module,entity_type,entity_id,reference,action,summary,metadata)
            VALUES(CURRENT_TIMESTAMP,:actor_id,'inventory','inventory_receipt_location',:entity_id,
                   :reference,'raw_inventory_reconciled',:summary,CAST(:metadata AS jsonb))'''),audits)
    return dict(changed_positions=len(audits),created_trace_ids=len(creates),
                cleared_obsolete_markers=len(clear_receipts),affected_item_ids=sorted(affected))


def reconcile_all(connection, *, reason):
    """Deployment-only additive pass, bounded pages and existing indexed keys."""
    connection.execute(text('SELECT pg_advisory_xact_lock(309110)'))
    after=0; counts=dict(changed_positions=0,created_trace_ids=0,cleared_obsolete_markers=0,review_required=0)
    while True:
        rows=inspect_positions(connection,after_id=after,limit=500)
        if not rows:
            return counts
        result=apply_rows(connection,rows,reason=reason)
        for key in ('changed_positions','created_trace_ids','cleared_obsolete_markers'):
            counts[key]+=result[key]
        counts['review_required']+=sum(not decision(row)['safe'] for row in rows)
        after=rows[-1]['allocation_id']
