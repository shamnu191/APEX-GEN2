# APEX GEN2 — MW Legacy Warehouse Batch Completion (admin-only)

**Baseline:** Shipment View ETA/ETD/Comments DigitalOcean-ready build; migration head `20261018_0087`.

This is a **manual, per-receipt repair**, not an automatic SQL backfill. It never creates stock at deployment or page load. Existing Shipment/PO/Receipt quantities and statuses remain unchanged. There is no database migration.

## Before enabling

1. Keep the currently running backup and take a fresh full production PostgreSQL `pg_dump` on the DigitalOcean database. Verify the resulting dump file exists and is nonempty.
2. Confirm all 12 original legacy Warehouse Receipts (`RCV-000002` through `RCV-000013`) were physically received in MW and are not duplicated in Inventory. Existing audit shows none were linked to shipment Inventory, but audit cannot prove physical inventory quantities on its own.
3. Confirm the warehouse team can obtain verified **Batch Number**, **Manufacturing Date** and **Expiry Date** from cartons or official supplier records. **Do not invent placeholder dates or batches.** If multiple physical lots make up one receipt, this one-batch recovery action is not appropriate; contact development for a multi-batch recovery.
4. Ensure each record has not been previously written to Inventory by another manual operation or external tool.
5. Publish this code to the existing APEX-GEN2 GitHub repo. Keep `.git`, `DATABASE_URL`, app settings, PostgreSQL cluster unchanged. The existing Gunicorn config still performs its normal migration check (no new migration).
6. DigitalOcean App Platform > app > component > Environment Variables: set `APEX_LEGACY_MW_RECOVERY_ENABLED=1` as a run-time variable and redeploy. It is **OFF** by default.
7. Sign in with an active APEX **admin** account that also has Warehouse Receipt edit permission, then visit `/warehouse-receipts/admin/legacy-mw-batch-recovery` (or Warehouse Receipt > Legacy MW Recovery).
8. Enter verified batch + MFG + EXP, verification note, check confirmation, and type the exact RCV ref. Save **ONE** receipt; verify the stock shows under MW - Unallocated and Pending Allocation before continuing.
9. If a receipt is ambiguous or multiple batches are present, stop and contact support. This recovery blocks a receipt with existing Inventory, Inbound Batch, stock movements, mismatched quantities, and unexpected workflow state.
10. After completion, **remove or set the environment variable to 0** and redeploy, disabling the recovery UI and API.

## Safety guarantees and limits

- Allowlist: only RCV-000002 ... RCV-000013.
- Admin + warehouse-receipt edit permission required; CSRF token required for POST.
- On each POST, checks receipt, shipment, inbound, Inventory and StockActivity pointers with row locks and rejects unexpected rows; no blanket `INSERT` or `DELETE`.
- Uses canonical `create_receipt_in_transaction`, `record_stock_activity`, creates `InboundReceiptBatch`, updates `WarehouseReceipt` lot fields/Inventory link, writes audit event, and commits atomically.
- Creates stock at the existing protected MW - Unallocated system location; no rack placement, no changes to shipment PO or received quantities, no automatic status reset.
- There is no test against the real DigitalOcean database in this preparation environment. Do not interpret source-level checks as a verified live deployment.

**Caution:** Missing database lineage alone cannot conclusively establish zero physical duplicates. Admin must verify the physical record and backup before recovering each receipt.
