"""Forward-migration PostgreSQL guards for retired physical stock sources.

These functions install no data and never execute a reset. Database-level
source guards complement application validation: a writer which read before
the reset cannot wait for its lock and then repost the old physical stock.
"""
import re
from sqlalchemy import inspect, text

from .constants import RESET_LOCK_KEY

SOURCE_TABLES = (
    "inventory_receipts", "inventory_receipt_locations", "inventory_stock_removals", "stock_activities",
    "inbound_receipts", "inbound_receipt_lines", "inbound_receipt_batches", "warehouse_receipts",
    "transfer_out_lines", "transfer_out_return_lines", "transfer_out_return_locations",
    "operations_batch_allocation_lines", "warehouse_stock_holding_lines", "warehouse_stock_holding_positions",
    "delivery_request_offer_allocation_lines", "auto_allocation_draft_batches",
)
PERMANENT_TABLES = ("inventory_reset_runs", "inventory_reset_backups", "inventory_reset_retired_sources", "admin_inventory_removal_runs")
SOURCE_TRIGGER = "trg_inventory_retired_source_0197"
PERMANENT_TRIGGER = "trg_inventory_reset_evidence_0197"


_EVIDENCE_SQL = """
    CREATE OR REPLACE FUNCTION public.apex_running_inventory_reset(expected_mode text DEFAULT NULL)
    RETURNS bigint LANGUAGE plpgsql VOLATILE AS $$
    DECLARE requested bigint; found_id bigint;
    BEGIN
      BEGIN requested := nullif(current_setting('apex.reset_run_id', true), '')::bigint;
      EXCEPTION WHEN invalid_text_representation THEN RETURN NULL; END;
      IF requested IS NULL THEN RETURN NULL; END IF;
      SELECT id INTO found_id FROM public.inventory_reset_runs WHERE id=requested
        AND workspace='healthcare' AND status='RUNNING'
        AND (expected_mode IS NULL OR mode=expected_mode);
      RETURN found_id;
    END $$;

    CREATE OR REPLACE FUNCTION public.apex_running_item_removal()
    RETURNS bigint LANGUAGE plpgsql VOLATILE AS $$
    DECLARE requested bigint; found_id bigint;
    BEGIN
      BEGIN requested := nullif(current_setting('apex.item_removal_run_id', true), '')::bigint;
      EXCEPTION WHEN invalid_text_representation THEN RETURN NULL; END;
      IF requested IS NULL THEN RETURN NULL; END IF;
      SELECT id INTO found_id FROM public.admin_inventory_removal_runs WHERE id=requested
        AND workspace='healthcare' AND status='RUNNING'
        AND before_snapshot->>'scope'='HEALTHCARE_SELECTED_ITEMS_V1';
      RETURN found_id;
    END $$;

    CREATE OR REPLACE FUNCTION public.apex_guard_reset_evidence()
    RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'Permanent Healthcare reset evidence cannot be deleted.' USING ERRCODE='23514';
      END IF;
      IF TG_TABLE_NAME='admin_inventory_removal_runs' THEN
        IF to_jsonb(OLD)->>'status' <> 'RUNNING' OR to_jsonb(NEW)->>'status' <> 'COMPLETED'
            OR (to_jsonb(NEW) - ARRAY['status','completed_at','result'])
               IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['status','completed_at','result'])
            OR (to_jsonb(OLD)->>'id')::bigint IS DISTINCT FROM public.apex_running_item_removal() THEN
          RAISE EXCEPTION 'Permanent Admin item removal evidence is immutable.' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME <> 'inventory_reset_runs' OR to_jsonb(OLD)->>'status' <> 'RUNNING'
          OR to_jsonb(NEW)->>'status' NOT IN ('COMPLETED','FAILED')
          OR (to_jsonb(NEW) - ARRAY['status','stage','completed_at','summary','verification','failure_reason'])
             IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['status','stage','completed_at','summary','verification','failure_reason']) THEN
        RAISE EXCEPTION 'Permanent Healthcare reset evidence is immutable.' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$;
    """

_SOURCE_SQL = f"""
    CREATE OR REPLACE FUNCTION public.apex_guard_inventory_retired_source()
    RETURNS trigger LANGUAGE plpgsql VOLATILE AS $$
    DECLARE obj jsonb; prior jsonb; root_id bigint; line_id bigint;
      allocation_id bigint; parent_id bigint; run_id bigint; full_run bigint;
      old_closed bigint; new_closed bigint; column_name text; v_source bigint;
      is_reset_activity boolean; is_item_removal boolean; is_legacy_removal boolean;
      root_item bigint; root_location bigint; item_run bigint;
    BEGIN
      PERFORM pg_advisory_xact_lock_shared({RESET_LOCK_KEY});
      full_run := public.apex_running_inventory_reset('COMPLETE_OPERATIONS');
      IF full_run IS NOT NULL AND TG_OP IN ('DELETE','UPDATE') THEN
        IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
      END IF;
      obj := CASE WHEN TG_OP='DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
      prior := CASE WHEN TG_OP='INSERT' THEN '{{}}'::jsonb ELSE to_jsonb(OLD) END;
      run_id := public.apex_running_inventory_reset('INVENTORY_ONLY');
      item_run := public.apex_running_item_removal();
      -- Revisions replace mutable current selections after their exact source
      -- evidence has been archived. Permit only deletion of a retired choice,
      -- never a movement, balance rewrite or a new use of removed stock.
      IF TG_OP='DELETE' AND TG_TABLE_NAME='delivery_request_offer_allocation_lines'
          AND EXISTS(SELECT 1 FROM public.admin_inventory_removal_runs r
            WHERE r.id=(prior->>'inventory_removal_run_id')::bigint AND r.status='COMPLETED'
              AND EXISTS(SELECT 1 FROM jsonb_array_elements(r.before_snapshot->'commitments') c
                WHERE c->>'type'='Prepared Warehouse response' AND c->>'source_id'=prior->>'id'
                  AND (c->>'quantity')::bigint=(prior->>'allocated_qty')::bigint)
              AND EXISTS(SELECT 1 FROM public.delivery_request_offer_lines ol
                JOIN public.delivery_offer_revisions v ON v.offer_id=ol.offer_id
                JOIN public.delivery_offer_revision_lines vl ON vl.revision_id=v.id
                JOIN public.delivery_offer_revision_allocations va ON va.revision_line_id=vl.id
                WHERE ol.id=(prior->>'offer_line_id')::bigint AND v.event='ADMIN_STOCK_REMOVED'
                  AND left(v.remarks,length(r.removal_ref)+2)=r.removal_ref||': '
                  AND va.inventory_receipt_id=(prior->>'inventory_receipt_id')::bigint
                  AND va.inventory_allocation_id=(prior->>'inventory_allocation_id')::bigint
                  AND va.location_id=(prior->>'location_id')::bigint
                GROUP BY v.id HAVING sum(va.quantity)>=(prior->>'allocated_qty')::bigint)) THEN
        RETURN OLD;
      END IF;
      IF TG_OP='DELETE' AND TG_TABLE_NAME='auto_allocation_draft_batches'
          AND EXISTS(SELECT 1 FROM public.auto_allocation_draft_lines l
            JOIN public.auto_allocation_drafts d ON d.id=l.draft_id
            JOIN public.admin_inventory_removal_runs r ON r.id=(l.snapshot->>'inventory_removal_run_id')::bigint
            WHERE l.id=(prior->>'draft_line_id')::bigint AND l.booking_id IS NULL
              AND d.status='DRAFT' AND r.status='COMPLETED'
              AND l.snapshot->>'requires_stock_reselection'='true'
              AND EXISTS(SELECT 1 FROM jsonb_array_elements(r.before_snapshot->'commitments') c
                WHERE c->>'type'='Allocation draft' AND c->>'source_id'=prior->>'id'
                  AND (c->>'quantity')::bigint=(prior->>'proposed_qty')::bigint
                  AND c->>'draft_line_id'=prior->>'draft_line_id')) THEN
        RETURN OLD;
      END IF;
      is_reset_activity := TG_TABLE_NAME='stock_activities' AND obj->>'activity_type'='ADMIN_INVENTORY_RESET';
      is_item_removal := TG_TABLE_NAME='stock_activities' AND obj->>'activity_type'='ADMIN_ITEM_REMOVAL';
      is_legacy_removal := TG_TABLE_NAME='stock_activities' AND obj->>'activity_type'='REMOVED' AND TG_OP='INSERT'
        AND EXISTS(SELECT 1 FROM public.inventory_stock_removals m WHERE m.inventory_receipt_id=(obj->>'inventory_receipt_id')::bigint
          AND m.removal_ref=obj->'metadata'->>'removal_ref'
          AND m.quantity_removed=(obj->>'old_quantity')::bigint AND (obj->>'new_quantity')::bigint=0);
      IF TG_TABLE_NAME='stock_activities' AND prior->>'activity_type' IN ('ADMIN_INVENTORY_RESET','ADMIN_ITEM_REMOVAL','REMOVED') THEN
        RAISE EXCEPTION 'Administrative stock removal movements are immutable.' USING ERRCODE='23514';
      END IF;
      IF TG_TABLE_NAME='inventory_stock_removals' AND TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Historical stock removal evidence cannot be changed.' USING ERRCODE='23514';
      END IF;
      IF TG_TABLE_NAME='inbound_receipt_lines' THEN
        old_closed := nullif(prior->>'admin_removal_run_id','')::bigint;
        new_closed := nullif(obj->>'admin_removal_run_id','')::bigint;
        IF old_closed IS NOT NULL THEN
          RAISE EXCEPTION 'Historical stock closed by Admin item removal cannot be changed or reposted.' USING ERRCODE='23514';
        END IF;
        IF new_closed IS NOT NULL THEN
          IF TG_OP <> 'UPDATE' OR new_closed IS DISTINCT FROM item_run
             OR NOT EXISTS(SELECT 1 FROM public.admin_inventory_removal_runs r WHERE r.id=item_run
               AND r.before_snapshot->'item_ids' @> jsonb_build_array((obj->>'item_id')::bigint))
             OR (obj - ARRAY['admin_removal_run_id','updated_at']) IS DISTINCT FROM
                (prior - ARRAY['admin_removal_run_id','updated_at']) THEN
            RAISE EXCEPTION 'Stock closure requires its authorized Admin item removal transaction.' USING ERRCODE='23514';
          END IF;
          RETURN NEW;
        END IF;
      END IF;
      IF TG_TABLE_NAME IN ('inventory_receipts','inbound_receipt_lines') THEN
        old_closed := nullif(prior->>'inventory_reset_run_id','')::bigint;
        new_closed := nullif(obj->>'inventory_reset_run_id','')::bigint;
        IF old_closed IS NOT NULL THEN
          RAISE EXCEPTION 'Historical stock closed by Inventory Reset cannot be changed or reposted.' USING ERRCODE='23514';
        END IF;
        IF new_closed IS NOT NULL THEN
          IF TG_OP <> 'UPDATE' OR new_closed IS DISTINCT FROM run_id
             OR (obj - ARRAY['inventory_reset_run_id','updated_at']) IS DISTINCT FROM
                (prior - ARRAY['inventory_reset_run_id','updated_at']) THEN
            RAISE EXCEPTION 'Stock closure requires the authorized current reset transaction.' USING ERRCODE='23514';
          END IF;
          RETURN NEW;
        END IF;
      END IF;
      IF EXISTS(SELECT 1 FROM public.inventory_reset_retired_sources
           WHERE source_table=TG_TABLE_NAME AND source_id=(obj->>'id')::bigint) THEN
        RAISE EXCEPTION 'This historical stock source was retired by Healthcare reset.' USING ERRCODE='23514';
      END IF;
      -- A new Inventory anchor may not be linked to an old accepted receipt.
      FOREACH column_name IN ARRAY ARRAY['warehouse_receipt_id','inbound_receipt_id'] LOOP
        v_source := nullif(obj->>column_name,'')::bigint;
        IF v_source IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_reset_retired_sources
              WHERE source_table=CASE column_name WHEN 'warehouse_receipt_id' THEN 'warehouse_receipts' ELSE 'inbound_receipts' END
                AND source_id=v_source) THEN
          RAISE EXCEPTION 'The historical receiving source is closed; create a valid new receipt.' USING ERRCODE='23514';
        END IF;
      END LOOP;
      root_id := nullif(obj->>'inventory_receipt_id','')::bigint;
      IF TG_TABLE_NAME='inventory_receipts' THEN root_id := nullif(obj->>'id','')::bigint; END IF;
      IF TG_TABLE_NAME IN ('inventory_receipt_locations','inventory_stock_removals') THEN
        root_id := coalesce(root_id, nullif(obj->>'receipt_id','')::bigint);
      END IF;
      line_id := nullif(obj->>'inbound_receipt_line_id','')::bigint;
      IF line_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inbound_receipt_lines WHERE id=line_id
            AND (inventory_reset_run_id IS NOT NULL OR admin_removal_run_id IS NOT NULL)) THEN
        RAISE EXCEPTION 'Historical Pending Allocation was closed by authorized stock removal.' USING ERRCODE='23514';
      END IF;
      IF root_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_receipts WHERE id=root_id AND inventory_reset_run_id IS NOT NULL) THEN
        RAISE EXCEPTION 'A retired Inventory receipt cannot receive stock, movements or new commitments.' USING ERRCODE='23514';
      END IF;
      IF root_id IS NOT NULL AND NOT is_item_removal AND NOT is_legacy_removal
         AND TG_TABLE_NAME <> 'inventory_stock_removals'
         AND EXISTS(SELECT 1 FROM public.inventory_stock_removals WHERE inventory_receipt_id=root_id) THEN
        RAISE EXCEPTION 'Removed stock cannot receive movements or new commitments. Select current stock.' USING ERRCODE='23514';
      END IF;
      IF TG_TABLE_NAME='inventory_receipts' AND TG_OP='INSERT' THEN
        -- A completed receipt stays historical. A new valid receipt has a new
        -- source identity and may receive this same Item normally.
        v_source := nullif(obj->>'warehouse_receipt_id','')::bigint;
        IF v_source IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_receipts r
            JOIN public.inventory_stock_removals m ON m.inventory_receipt_id=r.id
            WHERE r.warehouse_receipt_id=v_source AND r.item_id=(obj->>'item_id')::bigint) THEN
          RAISE EXCEPTION 'This historical Warehouse Receipt stock was removed; create a valid new receipt.' USING ERRCODE='23514';
        END IF;
      END IF;
      FOREACH column_name IN ARRAY ARRAY['inventory_receipt_location_id','inventory_allocation_id','original_allocation_id',
            'from_inventory_allocation_id','to_inventory_allocation_id'] LOOP
        allocation_id := nullif(obj->>column_name,'')::bigint;
        IF allocation_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_receipt_locations p
            JOIN public.inventory_receipts r ON r.id=p.receipt_id WHERE p.id=allocation_id AND r.inventory_reset_run_id IS NOT NULL) THEN
          RAISE EXCEPTION 'A retired physical allocation cannot be changed, moved or reserved.' USING ERRCODE='23514';
        END IF;
        IF allocation_id IS NOT NULL AND NOT is_item_removal AND EXISTS(SELECT 1 FROM public.inventory_receipt_locations p
            JOIN public.inventory_stock_removals m ON m.inventory_receipt_id=p.receipt_id WHERE p.id=allocation_id) THEN
          RAISE EXCEPTION 'Removed stock cannot be allocated, returned or prepared again. Select current stock.' USING ERRCODE='23514';
        END IF;
      END LOOP;
      -- Updating an existing movement's source away from a closed lot would
      -- change its old balance, so validate OLD identities as well as NEW.
      IF TG_OP='UPDATE' THEN
        root_id := nullif(prior->>'inventory_receipt_id','')::bigint;
        IF TG_TABLE_NAME='inventory_receipts' THEN root_id := nullif(prior->>'id','')::bigint; END IF;
        IF TG_TABLE_NAME='inventory_receipt_locations' THEN root_id := nullif(prior->>'receipt_id','')::bigint; END IF;
        IF root_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_receipts WHERE id=root_id AND inventory_reset_run_id IS NOT NULL) THEN
          RAISE EXCEPTION 'Historical stock lineage cannot be moved away from a retired source.' USING ERRCODE='23514';
        END IF;
        IF root_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_stock_removals WHERE inventory_receipt_id=root_id) THEN
          RAISE EXCEPTION 'Historical stock lineage cannot be rewritten after removal.' USING ERRCODE='23514';
        END IF;
        FOREACH column_name IN ARRAY ARRAY['inventory_receipt_location_id','inventory_allocation_id','original_allocation_id',
              'from_inventory_allocation_id','to_inventory_allocation_id'] LOOP
          allocation_id := nullif(prior->>column_name,'')::bigint;
          IF allocation_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_receipt_locations p
              JOIN public.inventory_receipts r ON r.id=p.receipt_id WHERE p.id=allocation_id AND r.inventory_reset_run_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Historical allocation lineage cannot be rewritten after reset.' USING ERRCODE='23514';
          END IF;
          IF allocation_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_receipt_locations p
              JOIN public.inventory_stock_removals m ON m.inventory_receipt_id=p.receipt_id WHERE p.id=allocation_id) THEN
            RAISE EXCEPTION 'Historical allocation lineage cannot be rewritten after removal.' USING ERRCODE='23514';
          END IF;
        END LOOP;
      END IF;
      IF is_item_removal THEN
        IF TG_OP <> 'INSERT' OR item_run IS NULL OR item_run IS DISTINCT FROM (obj->>'admin_removal_run_id')::bigint
           OR NOT EXISTS(SELECT 1 FROM public.admin_inventory_removal_runs r WHERE r.id=item_run
                AND r.before_snapshot->'item_ids' @> jsonb_build_array((obj->>'item_id')::bigint)) THEN
          RAISE EXCEPTION 'Item removal adjustment requires its authorized running removal.' USING ERRCODE='23514';
        END IF;
        allocation_id := nullif(obj->>'removed_inventory_allocation_id','')::bigint;
        line_id := nullif(obj->>'removed_inbound_line_id','')::bigint;
        IF allocation_id IS NOT NULL THEN
          SELECT p.receipt_id,r.item_id,p.location_id INTO root_id,root_item,root_location
             FROM public.inventory_receipt_locations p JOIN public.inventory_receipts r ON r.id=p.receipt_id WHERE p.id=allocation_id;
          IF root_id IS NULL OR root_id IS DISTINCT FROM (obj->>'inventory_receipt_id')::bigint
               OR root_item IS DISTINCT FROM (obj->>'item_id')::bigint
               OR root_location IS DISTINCT FROM (obj->>'from_location_id')::bigint THEN
            RAISE EXCEPTION 'Item removal adjustment does not match its physical stock position.' USING ERRCODE='23514';
          END IF;
        ELSE
          IF NOT EXISTS(SELECT 1 FROM public.inbound_receipt_lines l JOIN public.inbound_receipts h ON h.id=l.inbound_receipt_id
              WHERE l.id=line_id AND h.source_type='DIRECT' AND l.item_id=(obj->>'item_id')::bigint
                AND l.inventory_reset_run_id IS NULL AND l.admin_removal_run_id IS NULL) THEN
            RAISE EXCEPTION 'Item removal has no valid Direct Pending Allocation source.' USING ERRCODE='23514';
          END IF;
        END IF;
      END IF;
      IF is_reset_activity THEN
        IF TG_OP <> 'INSERT' OR run_id IS NULL OR run_id IS DISTINCT FROM (obj->>'reset_run_id')::bigint THEN
          RAISE EXCEPTION 'Reset movement requires its authorized running reset.' USING ERRCODE='23514';
        END IF;
        allocation_id := nullif(obj->>'reset_inventory_allocation_id','')::bigint;
        line_id := nullif(obj->>'reset_inbound_line_id','')::bigint;
        IF allocation_id IS NOT NULL THEN
          SELECT p.receipt_id,r.item_id,p.location_id INTO root_id,root_item,root_location
             FROM public.inventory_receipt_locations p JOIN public.inventory_receipts r ON r.id=p.receipt_id WHERE p.id=allocation_id;
          IF root_id IS NULL OR root_id IS DISTINCT FROM (obj->>'inventory_receipt_id')::bigint
               OR root_item IS DISTINCT FROM (obj->>'item_id')::bigint
               OR root_location IS DISTINCT FROM (obj->>'from_location_id')::bigint THEN
            RAISE EXCEPTION 'Reset movement source identity does not match its physical stock.' USING ERRCODE='23514';
          END IF;
        ELSE
          IF NOT EXISTS(SELECT 1 FROM public.inbound_receipt_lines l JOIN public.inbound_receipts h ON h.id=l.inbound_receipt_id
              WHERE l.id=line_id AND h.source_type='DIRECT' AND l.item_id=(obj->>'item_id')::bigint AND l.inventory_reset_run_id IS NULL) THEN
            RAISE EXCEPTION 'Reset movement has no valid Direct Pending Allocation source.' USING ERRCODE='23514';
          END IF;
        END IF;
      END IF;
      IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
    END $$;
    """

def install_inventory_guards(connection):
    tables = set(inspect(connection).get_table_names(schema="public"))
    missing = (set(SOURCE_TABLES) | set(PERMANENT_TABLES)) - tables
    if missing:
        raise RuntimeError("Inventory Reset guards require migrated canonical tables: " + ", ".join(sorted(missing)))
    identity = connection.scalar(text("SELECT workspace FROM public.apex_database_identity WHERE id=1"))
    if identity != "healthcare":
        raise RuntimeError("Inventory Reset guards belong to Sierra Healthcare only.")
    connection.execute(text(_EVIDENCE_SQL))
    # JSON row access intentionally supports several reviewed canonical source
    # column names. All targets and lookup tables are fixed migration constants.
    connection.execute(text(_SOURCE_SQL))
    for table in SOURCE_TABLES:
        connection.execute(text(f'DROP TRIGGER IF EXISTS "{SOURCE_TRIGGER}" ON public."{table}"'))
        connection.execute(text(f'CREATE TRIGGER "{SOURCE_TRIGGER}" BEFORE INSERT OR UPDATE OR DELETE ON public."{table}" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source()'))
    for table in PERMANENT_TABLES:
        connection.execute(text(f'DROP TRIGGER IF EXISTS "{PERMANENT_TRIGGER}" ON public."{table}"'))
        connection.execute(text(f'CREATE TRIGGER "{PERMANENT_TRIGGER}" BEFORE UPDATE OR DELETE ON public."{table}" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_reset_evidence()'))


def verify_inventory_guards(connection):
    rows = set(connection.execute(text("""SELECT c.relname,t.tgname FROM pg_trigger t
        JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace fn ON fn.oid=p.pronamespace
        WHERE n.nspname='public' AND fn.nspname='public' AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')
          AND t.tgqual IS NULL AND t.tgnargs=0
          AND ((t.tgname='trg_inventory_retired_source_0197' AND p.proname='apex_guard_inventory_retired_source' AND t.tgtype=31)
            OR (t.tgname='trg_inventory_reset_evidence_0197' AND p.proname='apex_guard_reset_evidence' AND t.tgtype=27))""")).all())
    expected = {(name, SOURCE_TRIGGER) for name in SOURCE_TABLES} | {(name, PERMANENT_TRIGGER) for name in PERMANENT_TABLES}
    problems = [f"Required reset protection is missing or disabled: {table}." for table, _ in sorted(expected - rows)]
    for name, body in re.findall(r"CREATE OR REPLACE FUNCTION public\.(\w+)\([^;]*?AS \$\$(.*?)\$\$;", _EVIDENCE_SQL + _SOURCE_SQL, re.S):
        actual = connection.scalar(text("SELECT p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=:name"), {"name": name})
        if not isinstance(actual, str) or actual.strip() != body.strip():
            problems.append("Required Inventory reset guard function differs from the reviewed version: " + name + ".")
    from .complete_operations import verify_complete_guards
    try:
        verify_complete_guards(connection)
    except ValueError as exc:
        problems.append(str(exc))
    return problems
