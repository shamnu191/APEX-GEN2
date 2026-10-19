# APEX GEN2 — Multi-Batch Legacy MW Recovery (admin-only)

Baseline: Shipment View ETA/ETD/Comments DigitalOcean-ready build + original admin recovery.
Latest Alembic head: `20261019_0088`.

**Strict scope:** only RCV-000002 through RCV-000013, MW, and only those without batch/inventory linkage. The normal receipt flow is not changed.

## Changes

- One Warehouse Receipt can be reconstructed as **several separately verified physical batches**, each with exact batch number, MFG, EXP, and positive Qty.
- The sum of batch quantities **must exactly equal the original received Good Qty**.
- One `InboundReceiptBatch` and one `InventoryReceipt` are created per physical lot. All link back by BIGINT FKs to the same historical Warehouse Receipt, Shipment, Item, PO and Dispatch.
- Each lot starts only in **MW - Unallocated**. The physical rack placement happens later through the existing Pending Allocation service.
- The historical receipt's scalar `inventory_receipt_id` points to the first lot for legacy compatibility; **it is not the total stock**. The lot and inventory tables retain links for **all** batches. Receipt-wide batch/MFG/EXP scalar fields remain empty for multiple batches because no one value represents all lots.
- A new migration `20261019_0088` relaxes the old one-batch-per-WR UNIQUE constraint. This does not delete or update existing production stock.
- A single DB transaction creates ALL batches, stock records, activity history and audit history; any failure rolls back the receipt recovery.

## Precautions

1. Before pushing, verify a recent **complete DigitalOcean PostgreSQL backup**.
2. Keep the feature disabled (`APEX_LEGACY_MW_RECOVERY_ENABLED=0`) while deploying and testing. The existing Gunicorn configuration will run Alembic migration `0088` on startup.
3. Once app is healthy and migration is complete, set `APEX_LEGACY_MW_RECOVERY_ENABLED=1`, redeploy, and open Warehouse Receipt -> Legacy MW Recovery.
4. Confirm real physical carton/supplier Batch, MFG, EXP and per-batch quantities. **Never invent missing details**.
5. First recover **one** verified receipt; inspect Inventory and Pending Allocation batch by batch, compare sum to original Good Qty, and inspect Shipment / Receiving History before proceeding.
6. Once all verified receipts are finished, disable the flag (`0`) again. Do not run any SQL backfill or receive those shipments a second time.

The package was prepared offline, with static syntax/template/migration history checks. **It has not been tested against your live DigitalOcean database.** This is a production data-repair feature; schedule a maintenance window and test cautiously.
