"""Reviewed migration boundary. Never compare revision numbers numerically."""
import os
from sqlalchemy import text

from .evolution import ASN_REOPEN, ADJUST_ZERO, plan, GL_HISTORY, GL_DELETE, UNIT_REVIEW, _UNIT_GUARD_BODY
from .proof import VERSION


def stage():
    value = os.getenv('APEX_ROLLOUT_STAGE', 'release')
    if value not in ('bridge', 'release'):
        raise ValueError('Unknown APEX_ROLLOUT_STAGE.')
    return value


def expansion_checks(workspace):
    # Identifiers have already passed the literal source policy. Report the
    # specific missing step so an earlier, valid prefix can still be inspected.
    _, changes, fingerprints = plan(workspace)
    checks = []
    for revision in fingerprints:
        tables, columns, indexes = changes[revision]
        required = []
        if revision == ASN_REOPEN[0]:
            required.append('''EXISTS (SELECT FROM pg_constraint
              WHERE conrelid=to_regclass('public.delivery_request_reopenings')
                AND contype='c' AND convalidated AND conname='ck_drq_reopening_new_status'
                AND pg_get_constraintdef(oid) LIKE '%new_status%PENDING_DELIVERY_APPROVAL%PENDING_ASN_BOOKING%')''')
        if revision == ADJUST_ZERO[workspace][0]:
            required.append('''EXISTS (SELECT FROM pg_constraint
                WHERE conrelid=to_regclass('public.stock_adjustment_lines')
                  AND contype='c' AND convalidated AND conname='ck_adjustment_start_quantity'
                  AND pg_get_constraintdef(oid) LIKE '%before_qty >= %'
                  AND pg_get_constraintdef(oid) LIKE '%INCREASE%')
                AND (SELECT count(*) FROM pg_constraint
                  WHERE conrelid=to_regclass('public.stock_adjustment_lines')
                    AND contype='c' AND convalidated
                    AND conname IN ('ck_adjustment_movement','stock_adjustment_lines_check',
                        'stock_adjustment_lines_change_qty_check','stock_adjustment_lines_after_qty_check'))=4
                AND NOT EXISTS (SELECT FROM pg_constraint
                  WHERE conrelid=to_regclass('public.stock_adjustment_lines')
                    AND conname='stock_adjustment_lines_before_qty_check')''')
        if revision == '20261225_0374_warehouse':
            required.append("""(SELECT count(*) FROM pg_constraint WHERE
               (conrelid=to_regclass('public.hc_warehouse_reads') AND conname='uq_warehouse_read'
                OR conrelid=to_regclass('public.hc_expired_imports') AND conname='uq_expired_import_token')
               AND contype='u' AND convalidated)=2""")
        if revision == '20261224_0373_evidence':
            required.append('''EXISTS (SELECT FROM pg_attribute WHERE attrelid=to_regclass('public.items')
              AND attname='nupco_code' AND NOT attnotnull AND NOT attisdropped)
              AND (SELECT count(*) FROM pg_constraint WHERE conrelid=to_regclass('public.apex_doc_files')
              AND conname IN ('fk_doc_product','fk_doc_physical') AND convalidated)=2''')
        if revision == UNIT_REVIEW:
            required.append(f"""EXISTS (SELECT FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
                WHERE t.tgrelid=to_regclass('public.items') AND t.tgname='stock_default'
                AND t.tgenabled IN ('O','A') AND p.oid=to_regprocedure('public.apex_stock_default()')
                AND encode(sha256(convert_to(p.prosrc,'UTF8')),'hex')='{_UNIT_GUARD_BODY}')""")
        if revision == GL_DELETE:
            required.append('''EXISTS (SELECT FROM pg_constraint WHERE conname='hc_gl_history_key_fk'
              AND conrelid=to_regclass('public.hc_gl_link_history') AND convalidated
              AND confrelid=to_regclass('public.hc_gl_record_keys'))''')
            for table, trigger, function in (
                ('healthcare_guarantee_letters','hc_gl_snapshot_immutable','hc_gl_protect_snapshot'),
                ('healthcare_guarantee_letter_lines','hc_gl_lines_immutable','hc_gl_protect_snapshot'),
                ('healthcare_guarantee_letter_stock','hc_gl_stock_immutable','hc_gl_protect_snapshot'),
                ('hc_gl_record_keys','hc_gl_record_verified','hc_check_gl_record')):
                required.append(f'''EXISTS (SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.{table}')
                    AND tgname='{trigger}' AND tgfoid=to_regprocedure('public.{function}()') AND tgenabled IN ('O','A'))''')
            for func, signature in (
                ('hc_gl_deleting(bigint)','a05f123b88bf2df6fbb7de1aa405217cb599a31cac797ea3a6647abe36bac3cf'),
                ('hc_check_gl_record()','3c142615e505e44dc475bee91b98a7a266c9278feed7126918baaebfe98ec5ff'),
                ('hc_gl_protect_snapshot()','09f91fd8840f645661daae8ddaf628342504dbc87dda27b63d5486fded856a66'),
                ('hc_archive_asn_link()','5151d7bb68c5c0afd83856adf0edd060f440309f9de87d14a8f70325aea9d213'),
            ):
                required.append(f'''EXISTS (SELECT FROM pg_proc WHERE oid=to_regprocedure('public.{func}')
                    AND encode(sha256(convert_to(prosrc,'UTF8')),'hex')='{signature}')''')
        if revision == GL_HISTORY:
            for host, trigger, function in (
                ('healthcare_guarantee_letter_asns', 'hc_gl_asns_immutable', 'hc_archive_asn_link'),
                ('healthcare_guarantee_letter_asn_allocations', 'hc_gl_asn_allocations_immutable', 'hc_archive_asn_link'),
                ('hc_gl_link_history', 'hc_gl_verify_deletion', 'hc_require_removed_asn'),
                ('hc_gl_link_history', 'hc_gl_history_immutable', 'hc_gl_protect_snapshot'),
            ):
                required.append(f"""EXISTS (SELECT FROM pg_trigger
                     WHERE tgrelid=to_regclass('public.{host}') AND tgname='{trigger}'
                     AND tgfoid=to_regprocedure('public.{function}()') AND tgenabled IN ('O','A'))""")
        for table in sorted(tables):
            required.append(f"""EXISTS (SELECT FROM pg_attribute a JOIN pg_index i
                ON i.indrelid=a.attrelid AND i.indisprimary AND i.indnkeyatts=1 AND i.indkey[0]=a.attnum
                WHERE a.attrelid=to_regclass('public.{table}') AND a.attname='id'
                AND a.atttypid='bigint'::regtype AND NOT a.attisdropped)""")
            required.append(f"""NOT EXISTS (SELECT FROM pg_constraint fk
                JOIN pg_attribute a ON a.attrelid=fk.conrelid AND a.attnum=ANY(fk.conkey)
                JOIN pg_attribute b ON b.attrelid=fk.confrelid AND b.attnum=ANY(fk.confkey)
                WHERE fk.contype='f' AND fk.conrelid=to_regclass('public.{table}')
                AND b.atttypid='bigint'::regtype AND a.atttypid<>'bigint'::regtype)""")
        for table,col in sorted(columns):
            nullable = '' if table in tables else ' AND NOT attnotnull AND NOT atthasdef'
            required.append(f"""EXISTS (SELECT FROM pg_attribute WHERE attrelid=to_regclass('public.{table}')
                AND attname='{col}' AND NOT attisdropped{nullable})""")
        for index in sorted(indexes):
            required.append(f"""EXISTS (SELECT FROM pg_index WHERE indexrelid=to_regclass('public.{index}')
                AND indisvalid AND indisready)""")
        checks.append(f"CASE WHEN NOT ({' AND '.join(required)}) THEN '{revision}'::text END")
    return 'array_remove(ARRAY[' + ','.join(checks) + ']::text[],NULL)' if checks else 'ARRAY[]::text[]'



def capabilities(workspace):
    """One statement snapshot, including the transactional DDL and version row."""
    version = VERSION[workspace]
    opposite = VERSION['life' if workspace=='healthcare' else 'healthcare']
    expected = [('notifications', 'apex_action_signal_0337'), ('users', 'apex_account_signal_0337'),
                ('stock_adjustment_lines', 'apx_adjustment_post_0337')]
    if workspace == 'healthcare':
        expected += [('customer_factory_delivery_request','apex_customer_signal_0337'),
                     ('delivery_action_refresh','apex_refresh_signal_0337'),
                     ('delivery_requests','apex_delivery_signal_0337'),
                     ('operations_bookings','apex_booking_signal_0337'),
                     ('operations_batch_allocations','apex_allocation_signal_0337')]
    else:
        expected += [('flow_delivery_request','apex_dispatch_signal_0337'),
                     ('flow_delivery_fulfillment','apex_fulfill_signal_0337')]
    # All identifiers and values in the statement are fixed application constants.
    required = [('stock_adjustment_requests','remarks','text')]
    if workspace == 'healthcare':
        required += [('delivery_requests','celiac_hospital_id','bigint'),
                     ('delivery_requests','celiac_internal_po','varchar'),
                     ('celiac_hospitals','area_id','bigint'),
                     ('celiac_request_po_lines','delivery_request_id','bigint'),
                     ('celiac_request_po_lines','operations_entry_id','bigint'),
                     ('celiac_request_po_lines','item_id','bigint'),
                     ('damage_sample_requests','approver_id','bigint'),
                     ('damage_sample_requests','serial_number','text'),
                     ('damage_sample_lines','stock_activity_id','bigint'),
                     ('damage_sample_lines','position_id','bigint')]
    attributes = ','.join(f"('public.{table}','{column}','{kind}')" for table,column,kind in required)
    trigger_ok = ("EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid=to_regclass('public.damage_sample_lines') "
                  "AND tgname='apx_damage_sample_post_0344' AND tgenabled IN ('O','A'))"
                  if workspace == 'healthcare' else 'TRUE')
    note_check = ("EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid=to_regclass('public.customer_delivery_coverages') AND tgname='apx_celiac_event_0345' AND tgenabled IN ('O','A')) AND EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid=to_regclass('public.delivery_requests') AND attname='celiac_note_id' AND atttypid='bigint'::regtype AND NOT attisdropped) AND " + " AND ".join("to_regclass('public." + table + "') IS NOT NULL" for table in ('celiac_notes','celiac_note_invoices','celiac_note_lines','celiac_note_events','celiac_note_quantities')) if workspace=='healthcare' else 'TRUE')
    if workspace=='healthcare':
        note_check += """ AND EXISTS (SELECT FROM pg_constraint WHERE conrelid=to_regclass('public.delivery_requests')
          AND conname='ck_delivery_requests_celiac_fields' AND convalidated
          AND pg_get_constraintdef(oid) LIKE '%celiac_note_id%')
          AND EXISTS (SELECT FROM pg_index WHERE indexrelid=to_regclass('public.uq_celiac_attachment') AND indisvalid AND indisunique)
          AND EXISTS (SELECT FROM pg_proc WHERE oid=to_regprocedure('public.apex_celiac_box_required()')
                      AND prosrc LIKE '%celiac_note_id%')"""
    signals = ','.join(f"('public.{table}','{trigger}')" for table,trigger in expected)
    return text(f"""
    SELECT current_database() AS dbname, workspace, instance_id::text AS identity,
      (SELECT array_agg(version_num) FROM public.{version}) AS heads,
      to_regclass('public.{opposite}') IS NULL AS exclusive_history,
      obj_description('public.{version}'::regclass,'pg_class') AS evidence,
      {expansion_checks(workspace)} AS missing_expansions,
      (SELECT instance_id::text FROM public.intercompany_peers WHERE workspace=:opposite) AS peer,
      (SELECT count(*) FROM public.intercompany_peers) AS peers,
      to_regprocedure('public.apx_ledger_0327(bigint[])') IS NOT NULL
        AND to_regclass('public.intercompany_outbox') IS NOT NULL
        AND to_regclass('public.intercompany_inbox') IS NOT NULL
        AND to_regclass('public.stock_position_balances') IS NOT NULL
        AND EXISTS(SELECT 1 FROM pg_attribute WHERE attrelid='public.notifications'::regclass
          AND attname='action_pending' AND NOT attisdropped)
        AND to_regclass('public.stock_adjustment_requests') IS NOT NULL
        AND to_regclass('public.stock_adjustment_lines') IS NOT NULL
        AND (SELECT count(*) FROM pg_attribute WHERE attrelid=to_regclass('public.stock_adjustment_lines')
             AND attname IN ('adjustment_id','position_id','stock_activity_id','change_qty','after_qty')
             AND atttypid=CASE WHEN attname IN ('change_qty','after_qty') THEN '{'numeric' if workspace == 'life' else 'bigint'}'::regtype ELSE 'bigint'::regtype END AND NOT attisdropped)=5
        AND EXISTS(SELECT 1 FROM pg_proc WHERE oid=to_regprocedure('public.apx_ledger_0327(bigint[])')
                   AND prosrc LIKE '%STOCK_ADJUSTMENT%')
        AND NOT EXISTS (SELECT 1 FROM (VALUES {signals}) AS s(tbl,trg)
          WHERE NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid=to_regclass(s.tbl)
            AND tgname=s.trg AND tgenabled IN ('O','A'))) AS base_ok,
      {trigger_ok} AND NOT EXISTS (
          SELECT FROM (VALUES {attributes}) AS m(tbl, col, typ)
           WHERE NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid=to_regclass(m.tbl)
             AND attname=m.col AND atttypid=m.typ::regtype AND NOT attisdropped)
      ) AS prior_ok, {note_check} AS new_ok
    FROM public.apex_database_identity WHERE id=1 AND (SELECT count(*) FROM public.apex_database_identity)=1
    """).bindparams(opposite='life' if workspace=='healthcare' else 'healthcare')
