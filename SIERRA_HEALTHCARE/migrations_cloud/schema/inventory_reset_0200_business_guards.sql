-- Healthcare 0200 only: enlarge operational source fences for the reviewed business scope.
-- No RESET operation, no DML, no data deletion, no migration stamping.
-- Use only existing 0199 function, but install guards on all installed owned tables.


DO $migration0200$ BEGIN
  IF to_regclass('public.auto_allocation_draft_batches') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."auto_allocation_draft_batches";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."auto_allocation_draft_batches" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.auto_allocation_draft_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."auto_allocation_draft_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."auto_allocation_draft_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.auto_allocation_drafts') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."auto_allocation_drafts";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."auto_allocation_drafts" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197('', 'submission_key');
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.auto_allocation_excluded_pos') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."auto_allocation_excluded_pos";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."auto_allocation_excluded_pos" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_offer_revision_allocations') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_offer_revision_allocations";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_offer_revision_allocations" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_offer_revision_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_offer_revision_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_offer_revision_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_offer_revisions') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_offer_revisions";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_offer_revisions" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_offer_suggestions') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_offer_suggestions";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_offer_suggestions" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_replacement_groups') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_replacement_groups";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_replacement_groups" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_replacement_items') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_replacement_items";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_replacement_items" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_replacement_mappings') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_replacement_mappings";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_replacement_mappings" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_replacement_originals') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_replacement_originals";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_replacement_originals" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_request_approval_events') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_request_approval_events";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_request_approval_events" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_request_approvals') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_request_approvals";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_request_approvals" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_request_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_request_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_request_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_request_offer_allocation_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_request_offer_allocation_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_request_offer_allocation_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_request_offer_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_request_offer_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_request_offer_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_request_offers') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_request_offers";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_request_offers" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.delivery_requests') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."delivery_requests";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."delivery_requests" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197('requested_by_user_id', 'celiac_submission_key');
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.erp_email_attachments') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."erp_email_attachments";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."erp_email_attachments" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.erp_email_messages') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."erp_email_messages";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."erp_email_messages" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197('', 'idempotency_key');
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.erp_email_recipients') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."erp_email_recipients";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."erp_email_recipients" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.erp_email_submissions') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."erp_email_submissions";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."erp_email_submissions" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.factory_dispatch_line_batches') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."factory_dispatch_line_batches";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."factory_dispatch_line_batches" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.factory_dispatch_submissions') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."factory_dispatch_submissions";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."factory_dispatch_submissions" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.factory_internal_sends') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."factory_internal_sends";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."factory_internal_sends" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.factory_order_actions') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."factory_order_actions";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."factory_order_actions" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.factory_order_requests') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."factory_order_requests";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."factory_order_requests" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.factory_purchase_order_documents') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."factory_purchase_order_documents";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."factory_purchase_order_documents" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.factory_quantity_decisions') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."factory_quantity_decisions";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."factory_quantity_decisions" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.factory_quantity_proposal_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."factory_quantity_proposal_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."factory_quantity_proposal_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.factory_quantity_proposals') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."factory_quantity_proposals";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."factory_quantity_proposals" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.factory_response_draft_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."factory_response_draft_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."factory_response_draft_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.inbound_receipt_batches') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."inbound_receipt_batches";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."inbound_receipt_batches" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.inbound_receipt_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."inbound_receipt_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."inbound_receipt_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.inbound_receipts') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."inbound_receipts";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."inbound_receipts" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.inventory_receipt_locations') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."inventory_receipt_locations";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."inventory_receipt_locations" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.inventory_receipts') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."inventory_receipts";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."inventory_receipts" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.inventory_stock_removals') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."inventory_stock_removals";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."inventory_stock_removals" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.invoice_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."invoice_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."invoice_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.invoices') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."invoices";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."invoices" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.life_customer_orders') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."life_customer_orders";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."life_customer_orders" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.life_receipt_acknowledgements') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."life_receipt_acknowledgements";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."life_receipt_acknowledgements" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.life_sales_order_customers') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."life_sales_order_customers";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."life_sales_order_customers" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.local_factory_receipt_submissions') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."local_factory_receipt_submissions";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."local_factory_receipt_submissions" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.notification_email_deliveries') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."notification_email_deliveries";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."notification_email_deliveries" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.notification_sales_po_events') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."notification_sales_po_events";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."notification_sales_po_events" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.notifications') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."notifications";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."notifications" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_batch_allocation_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_batch_allocation_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_batch_allocation_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_batch_allocations') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_batch_allocations";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_batch_allocations" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_booking_headers') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_booking_headers";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_booking_headers" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_bookings') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_bookings";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_bookings" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_historical_openings') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_historical_openings";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_historical_openings" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_import_file_chunks') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_import_file_chunks";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_import_file_chunks" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_import_workers') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_import_workers";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_import_workers" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_opening_corrections') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_opening_corrections";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_opening_corrections" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_opening_import_batches') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_opening_import_batches";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_opening_import_batches" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197('created_by', 'request_key');
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_opening_import_invoice_selections') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_opening_import_invoice_selections";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_opening_import_invoice_selections" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_opening_import_rows') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_opening_import_rows";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_opening_import_rows" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_opening_invoice_matches') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_opening_invoice_matches";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_opening_invoice_matches" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_order_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_order_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_order_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_orders') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_orders";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_orders" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_po_import_changes') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_po_import_changes";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_po_import_changes" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.operations_sales_transfers') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."operations_sales_transfers";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."operations_sales_transfers" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.procurement_po_comments') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."procurement_po_comments";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."procurement_po_comments" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_amendment_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_amendment_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_amendment_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_amendments') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_amendments";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_amendments" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_cancellation_actions') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_cancellation_actions";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_cancellation_actions" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_cancellation_request_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_cancellation_request_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_cancellation_request_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_cancellation_requests') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_cancellation_requests";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_cancellation_requests" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_correction_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_correction_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_correction_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_corrections') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_corrections";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_corrections" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_dispatch_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_dispatch_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_dispatch_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_dispatches') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_dispatches";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_dispatches" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_email_attempts') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_email_attempts";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_email_attempts" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_ready_events') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_ready_events";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_ready_events" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_shortfalls') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_shortfalls";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_shortfalls" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_order_updates') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_order_updates";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_order_updates" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.purchase_orders') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."purchase_orders";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."purchase_orders" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197('', 'creation_request_key');
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.ready_dispatch_allocations') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."ready_dispatch_allocations";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."ready_dispatch_allocations" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.ready_dispatch_batches') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."ready_dispatch_batches";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."ready_dispatch_batches" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.ready_to_ship') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."ready_to_ship";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."ready_to_ship" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.ready_to_ship_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."ready_to_ship_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."ready_to_ship_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.ready_to_ship_releases') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."ready_to_ship_releases";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."ready_to_ship_releases" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.sales_order_approval_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."sales_order_approval_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."sales_order_approval_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.sales_order_approvals') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."sales_order_approvals";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."sales_order_approvals" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197('requester_id', 'submission_token');
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.sales_order_line_changes') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."sales_order_line_changes";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."sales_order_line_changes" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197('requester_id', 'submission_token');
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.shipment_activities') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."shipment_activities";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."shipment_activities" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.shipment_comments') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."shipment_comments";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."shipment_comments" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.shipment_line_batches') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."shipment_line_batches";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."shipment_line_batches" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.shipment_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."shipment_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."shipment_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.shipments') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."shipments";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."shipments" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.stock_activities') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."stock_activities";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."stock_activities" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.supplier_confirmation_event_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."supplier_confirmation_event_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."supplier_confirmation_event_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.supplier_confirmation_events') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."supplier_confirmation_events";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."supplier_confirmation_events" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.supplier_response_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."supplier_response_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."supplier_response_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.supplier_responses') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."supplier_responses";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."supplier_responses" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.task_assignments') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."task_assignments";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."task_assignments" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.task_messages') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."task_messages";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."task_messages" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.tasks') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."tasks";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."tasks" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.transfer_out_batch_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."transfer_out_batch_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."transfer_out_batch_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.transfer_out_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."transfer_out_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."transfer_out_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.transfer_out_replacement_original_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."transfer_out_replacement_original_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."transfer_out_replacement_original_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.transfer_out_return_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."transfer_out_return_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."transfer_out_return_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.transfer_out_return_locations') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."transfer_out_return_locations";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."transfer_out_return_locations" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.transfer_out_returns') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."transfer_out_returns";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."transfer_out_returns" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197('created_by', 'idempotency_key');
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.transfer_outs') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."transfer_outs";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."transfer_outs" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.warehouse_damage_reports') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."warehouse_damage_reports";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."warehouse_damage_reports" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.warehouse_holding_action_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."warehouse_holding_action_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."warehouse_holding_action_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.warehouse_holding_actions') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."warehouse_holding_actions";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."warehouse_holding_actions" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197('actor_id', 'idempotency_key');
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.warehouse_receipts') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."warehouse_receipts";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."warehouse_receipts" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.warehouse_shortage_reports') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."warehouse_shortage_reports";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."warehouse_shortage_reports" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.warehouse_stock_holding_lines') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."warehouse_stock_holding_lines";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."warehouse_stock_holding_lines" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.warehouse_stock_holding_positions') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."warehouse_stock_holding_positions";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."warehouse_stock_holding_positions" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.warehouse_stock_holding_transfers') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."warehouse_stock_holding_transfers";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."warehouse_stock_holding_transfers" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

DO $migration0200$ BEGIN
  IF to_regclass('public.warehouse_stock_holdings') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS trg_reset_fence_0197 ON public."warehouse_stock_holdings";
    CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
      ON public."warehouse_stock_holdings" FOR EACH ROW EXECUTE FUNCTION public.apex_operational_reset_fence_0197();
  END IF;
END $migration0200$;

-- The shared operational notification stores require the same maintenance fence.


DO $admin0200$ BEGIN
  IF to_regclass('public.admin_action_reversals') IS NOT NULL THEN
    IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public'
      AND table_name='admin_action_reversals' AND column_name='retired_business_target') THEN
      RAISE EXCEPTION 'Admin reversal archive column already exists before 0200 revision';
    END IF;
    ALTER TABLE public.admin_action_reversals ADD COLUMN retired_business_target JSONB;
    ALTER TABLE public.admin_action_reversals DROP CONSTRAINT ck_admin_reversal_target;
    ALTER TABLE public.admin_action_reversals ADD CONSTRAINT ck_admin_reversal_target CHECK ((handler_key='PO_TYPE_EDIT' AND po_type_id IS NOT NULL AND purchase_order_id IS NULL AND holding_id IS NULL AND retired_business_target IS NULL) OR (handler_key='ORDER_ETD_EDIT' AND po_type_id IS NULL AND holding_id IS NULL AND ((purchase_order_id IS NOT NULL AND retired_business_target IS NULL) OR (purchase_order_id IS NULL AND retired_business_target->>'target_table' = 'purchase_orders'))) OR (handler_key='UNUSED_HOLDING_CREATE' AND po_type_id IS NULL AND purchase_order_id IS NULL AND ((holding_id IS NOT NULL AND retired_business_target IS NULL) OR (holding_id IS NULL AND retired_business_target->>'target_table' = 'warehouse_stock_holdings'))));
  END IF;
END $admin0200$;

