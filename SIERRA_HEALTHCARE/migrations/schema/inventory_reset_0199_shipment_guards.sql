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
          IF NOT owned_reset AND TG_OP='INSERT' AND TG_TABLE_NAME='shipments' THEN
            v_source_id := nullif(candidate->>'dispatch_id','')::bigint;
            IF v_source_id IS NOT NULL AND EXISTS(SELECT 1 FROM inventory_reset_retired_sources
                WHERE source_table='purchase_order_dispatches' AND inventory_reset_retired_sources.source_id=v_source_id) THEN
              RAISE EXCEPTION 'This pre-reset Procurement dispatch was already retired by Healthcare reset. A historical shipment must not be recreated.' USING ERRCODE='23514';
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

-- Before this revision, these Healthcare received-shipment records were outside the reset scope.
-- The function also rejects replay of old dispatches, even after the Shipment was cleared.
DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public.shipments;
CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public.shipments
FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

-- Before this revision, these Healthcare received-shipment records were outside the reset scope.
-- The function also rejects replay of old dispatches, even after the Shipment was cleared.
DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public.shipment_lines;
CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public.shipment_lines
FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

-- Before this revision, these Healthcare received-shipment records were outside the reset scope.
-- The function also rejects replay of old dispatches, even after the Shipment was cleared.
DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public.shipment_line_batches;
CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public.shipment_line_batches
FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

-- Before this revision, these Healthcare received-shipment records were outside the reset scope.
-- The function also rejects replay of old dispatches, even after the Shipment was cleared.
DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public.shipment_activities;
CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public.shipment_activities
FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();

-- Before this revision, these Healthcare received-shipment records were outside the reset scope.
-- The function also rejects replay of old dispatches, even after the Shipment was cleared.
DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public.shipment_comments;
CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE ON public.shipment_comments
FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197();
