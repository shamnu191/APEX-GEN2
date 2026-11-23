-- Frozen 0197 Healthcare reset guards. Schema only; never executes a reset.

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

    CREATE OR REPLACE FUNCTION public.apex_guard_reset_evidence()
    RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'Permanent Healthcare reset evidence cannot be deleted.' USING ERRCODE='23514';
      END IF;
      IF TG_TABLE_NAME <> 'inventory_reset_runs' OR to_jsonb(OLD)->>'status' <> 'RUNNING'
          OR to_jsonb(NEW)->>'status' NOT IN ('COMPLETED','FAILED')
          OR (to_jsonb(NEW) - ARRAY['status','stage','completed_at','summary','verification','failure_reason'])
             IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['status','stage','completed_at','summary','verification','failure_reason']) THEN
        RAISE EXCEPTION 'Permanent Healthcare reset evidence is immutable.' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$;

CREATE OR REPLACE FUNCTION public.apex_guard_inventory_retired_source()
    RETURNS trigger LANGUAGE plpgsql VOLATILE AS $$
    DECLARE obj jsonb; prior jsonb; root_id bigint; line_id bigint;
      allocation_id bigint; parent_id bigint; run_id bigint; full_run bigint;
      old_closed bigint; new_closed bigint; column_name text; v_source bigint;
      is_reset_activity boolean; root_item bigint; root_location bigint;
    BEGIN
      PERFORM pg_advisory_xact_lock_shared(1972112026);
      full_run := public.apex_running_inventory_reset('COMPLETE_OPERATIONS');
      IF full_run IS NOT NULL AND TG_OP IN ('DELETE','UPDATE') THEN
        IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
      END IF;
      obj := CASE WHEN TG_OP='DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
      prior := CASE WHEN TG_OP='INSERT' THEN '{}'::jsonb ELSE to_jsonb(OLD) END;
      run_id := public.apex_running_inventory_reset('INVENTORY_ONLY');
      is_reset_activity := TG_TABLE_NAME='stock_activities' AND obj->>'activity_type'='ADMIN_INVENTORY_RESET';
      IF TG_TABLE_NAME='stock_activities' AND prior->>'activity_type'='ADMIN_INVENTORY_RESET' THEN
        RAISE EXCEPTION 'Administrative reset movements are immutable.' USING ERRCODE='23514';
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
      IF TG_TABLE_NAME IN ('inventory_receipt_locations','inventory_stock_removals') THEN
        root_id := coalesce(root_id, nullif(obj->>'receipt_id','')::bigint);
      END IF;
      line_id := nullif(obj->>'inbound_receipt_line_id','')::bigint;
      IF line_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inbound_receipt_lines WHERE id=line_id AND inventory_reset_run_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Historical Pending Allocation was closed by Inventory Reset.' USING ERRCODE='23514';
      END IF;
      IF root_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_receipts WHERE id=root_id AND inventory_reset_run_id IS NOT NULL) THEN
        RAISE EXCEPTION 'A retired Inventory receipt cannot receive stock, movements or new commitments.' USING ERRCODE='23514';
      END IF;
      FOREACH column_name IN ARRAY ARRAY['inventory_receipt_location_id','inventory_allocation_id','original_allocation_id',
            'from_inventory_allocation_id','to_inventory_allocation_id'] LOOP
        allocation_id := nullif(obj->>column_name,'')::bigint;
        IF allocation_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_receipt_locations p
            JOIN public.inventory_receipts r ON r.id=p.receipt_id WHERE p.id=allocation_id AND r.inventory_reset_run_id IS NOT NULL) THEN
          RAISE EXCEPTION 'A retired physical allocation cannot be changed, moved or reserved.' USING ERRCODE='23514';
        END IF;
      END LOOP;
      -- Updating an existing movement's source away from a closed lot would
      -- change its old balance, so validate OLD identities as well as NEW.
      IF TG_OP='UPDATE' THEN
        root_id := nullif(prior->>'inventory_receipt_id','')::bigint;
        IF TG_TABLE_NAME='inventory_receipt_locations' THEN root_id := nullif(prior->>'receipt_id','')::bigint; END IF;
        IF root_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_receipts WHERE id=root_id AND inventory_reset_run_id IS NOT NULL) THEN
          RAISE EXCEPTION 'Historical stock lineage cannot be moved away from a retired source.' USING ERRCODE='23514';
        END IF;
        FOREACH column_name IN ARRAY ARRAY['inventory_receipt_location_id','inventory_allocation_id','original_allocation_id',
              'from_inventory_allocation_id','to_inventory_allocation_id'] LOOP
          allocation_id := nullif(prior->>column_name,'')::bigint;
          IF allocation_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.inventory_receipt_locations p
              JOIN public.inventory_receipts r ON r.id=p.receipt_id WHERE p.id=allocation_id AND r.inventory_reset_run_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Historical allocation lineage cannot be rewritten after reset.' USING ERRCODE='23514';
          END IF;
        END LOOP;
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

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."inventory_receipts" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."inventory_receipt_locations" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."inventory_stock_removals" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."stock_activities" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."inbound_receipts" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."inbound_receipt_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."inbound_receipt_batches" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_receipts" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."transfer_out_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."transfer_out_return_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."transfer_out_return_locations" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."operations_batch_allocation_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_stock_holding_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_stock_holding_positions" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_request_offer_allocation_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_retired_source_0197" BEFORE INSERT OR UPDATE OR DELETE ON public."auto_allocation_draft_batches" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_inventory_retired_source();

CREATE TRIGGER "trg_inventory_reset_evidence_0197" BEFORE UPDATE OR DELETE ON public."inventory_reset_runs" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_reset_evidence();

CREATE TRIGGER "trg_inventory_reset_evidence_0197" BEFORE UPDATE OR DELETE ON public."inventory_reset_backups" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_reset_evidence();

CREATE TRIGGER "trg_inventory_reset_evidence_0197" BEFORE UPDATE OR DELETE ON public."inventory_reset_retired_sources" FOR EACH ROW EXECUTE FUNCTION public.apex_guard_reset_evidence();

CREATE OR REPLACE FUNCTION apex_operational_reset_fence_0197() RETURNS trigger
        LANGUAGE plpgsql AS $reset$
        DECLARE latest timestamptz; candidate jsonb; request_identity text; actor_column text;
                token_column text; reset_id bigint; owned_reset boolean := false; v_source_id bigint;
        BEGIN
          PERFORM pg_advisory_xact_lock_shared(1972112026);
          BEGIN reset_id := nullif(current_setting('apex.reset_run_id', true), '')::bigint;
          EXCEPTION WHEN invalid_text_representation THEN reset_id := NULL; END;
          IF reset_id IS NOT NULL THEN
            SELECT EXISTS(SELECT 1 FROM inventory_reset_runs WHERE id=reset_id
              AND workspace='healthcare' AND mode='COMPLETE_OPERATIONS' AND status='RUNNING') INTO owned_reset;
          END IF;
          SELECT max(completed_at) INTO latest FROM inventory_reset_runs
            WHERE workspace='healthcare' AND mode='COMPLETE_OPERATIONS' AND status='COMPLETED';
          IF NOT owned_reset AND latest IS NOT NULL AND transaction_timestamp() < latest THEN
            RAISE EXCEPTION 'Healthcare operations changed during maintenance. Refresh and retry the current authorized operation.' USING ERRCODE='40001';
          END IF;
          IF TG_OP='DELETE' THEN RETURN OLD; END IF;
          candidate := to_jsonb(NEW);
          IF NOT owned_reset AND TG_OP='INSERT' AND EXISTS(SELECT 1 FROM inventory_reset_retired_sources
            WHERE source_table=TG_TABLE_NAME AND source_id=(candidate->>'id')::bigint) THEN
            RAISE EXCEPTION 'This historical operation was retired by an authorized Healthcare reset.' USING ERRCODE='23514';
          END IF;
          IF NOT owned_reset AND TG_OP='INSERT' AND TG_NARGS=2 THEN
            actor_column := TG_ARGV[0]; token_column := TG_ARGV[1];
            request_identity := CASE WHEN actor_column='' THEN '' ELSE (candidate->>actor_column)||':' END || (candidate->>token_column);
            IF request_identity IS NOT NULL AND EXISTS(SELECT 1 FROM inventory_reset_retired_sources
                WHERE source_table=TG_TABLE_NAME AND source_key=request_identity) THEN
              RAISE EXCEPTION 'This earlier submission was retired by Healthcare reset. Start a fresh authorized operation.' USING ERRCODE='23514';
            END IF;
          END IF;
          IF NOT owned_reset AND TG_OP='INSERT' AND TG_TABLE_NAME IN ('warehouse_receipts','inbound_receipts','inventory_receipts') THEN
            v_source_id := nullif(candidate->>'dispatch_id','')::bigint;
            IF v_source_id IS NOT NULL AND EXISTS(SELECT 1 FROM inventory_reset_retired_sources
                WHERE source_table='purchase_order_dispatches' AND inventory_reset_retired_sources.source_id=v_source_id) THEN
              RAISE EXCEPTION 'This pre-reset dispatch is historical and cannot repost stock. Use a new authorized dispatch.' USING ERRCODE='23514';
            END IF;
            v_source_id := nullif(candidate->>'shipment_id','')::bigint;
            IF v_source_id IS NOT NULL AND EXISTS(SELECT 1 FROM inventory_reset_retired_sources
                WHERE source_table='shipments' AND inventory_reset_retired_sources.source_id=v_source_id) THEN
              RAISE EXCEPTION 'This pre-reset shipment is historical and cannot repost stock. Use a new authorized shipment.' USING ERRCODE='23514';
            END IF;
          END IF;
          RETURN NEW;
        END $reset$;

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."auto_allocation_draft_batches" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."auto_allocation_draft_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."auto_allocation_drafts" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197('','submission_key');

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."auto_allocation_excluded_pos" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_offer_revision_allocations" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_offer_revision_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_offer_revisions" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_offer_suggestions" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_replacement_groups" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_replacement_items" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_replacement_mappings" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_replacement_originals" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_request_approval_events" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_request_approvals" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_request_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_request_offer_allocation_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_request_offer_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_request_offers" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."delivery_requests" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197('requested_by_user_id','celiac_submission_key');

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."inbound_receipt_batches" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."inbound_receipt_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."inbound_receipts" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."inventory_receipt_locations" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."inventory_receipts" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."inventory_stock_removals" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."notification_email_deliveries" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."notification_sales_po_events" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."notifications" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_batch_allocation_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_batch_allocations" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_booking_headers" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_bookings" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_historical_openings" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_import_file_chunks" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_import_workers" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_opening_corrections" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_opening_import_batches" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197('created_by','request_key');

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_opening_import_invoice_selections" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_opening_import_rows" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_opening_invoice_matches" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_order_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_orders" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_po_import_changes" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."operations_sales_transfers" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."sales_order_approval_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."sales_order_approvals" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197('requester_id','submission_token');

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."sales_order_line_changes" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197('requester_id','submission_token');

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."stock_activities" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."transfer_out_batch_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."transfer_out_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."transfer_out_replacement_original_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."transfer_out_return_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."transfer_out_return_locations" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."transfer_out_returns" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197('created_by','idempotency_key');

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."transfer_outs" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_damage_reports" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_holding_action_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_holding_actions" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197('actor_id','idempotency_key');

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_receipts" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_shortage_reports" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_stock_holding_lines" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_stock_holding_positions" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_stock_holding_transfers" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public."warehouse_stock_holdings" FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();
