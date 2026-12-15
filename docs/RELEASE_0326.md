# APEX GEN2 0326

15 December 2026 · Upgrade from the complete 0325 application

## What will happen after deployment

Use the existing pre-deploy job `python -m deploy.predeploy_gate --migrate`. Back up both databases first. Preserve the two existing database connections, instance identities, reciprocal pairing, uploads, signing keys and automatic delivery setting. The existing login and workspace switch do not run a catalog scan.

| Workspace | Database | Previous head | New head |
| --- | --- | --- | --- |
| Healthcare | defaultdb | 20261215_0325_raw | 20261215_0326_catalog |
| Life | apex_sierra_life | life_0043_refs | life_0044_catalog |

The Healthcare migration queues the existing matching items and prior publications, including pending withdrawals. The Life migration stops obsolete supplier-dependent retries. After startup the signed background service sends current decisions in pages of 100 by default. Each database commits independently. Unacknowledged messages remain available for retry. A repeated event or delayed older revision cannot apply a newer item change twice or undo it.

## Inventory → Pending Allocation

Select a receipt in the left queue. The preview shows the item, receipt details, placement progress and individual batches. **Select Location & Allocate** opens the existing warehouse, location and quantity form. Split a batch between locations or place part of it now. The balance stays in the queue. View-only access includes the preview and excludes posting.

The 0325 display shortcut that discarded the preview is gone. Actual supplier, supplier reference, PO, shipment, dispatch and warehouse receipt references come from the received line and its linked lots. Healthcare also shows the signed Life item-line reference when available. Consolidated local dispatches may carry their PO on individual dispatch lines. Every line must still match the item, order and physical receipt. An unrelated or conflicting header cannot make a line eligible.

The queue uses current physical stock. No new receipt or movement is posted by this upgrade. Existing stock needs no second receipt, QA release or allocation. Life continues to support factory QA releases, Healthcare raw material arrivals, purchases and direct entries. SL-QUARANTINE remains excluded from destinations. The release refreshes assets and cached views while retaining saved preferences.

## Master Data → Finished Products

The eligibility rule is `supplier.name ILIKE '%Sierra Life%'` in Healthcare. Supplier status, ID, flags, identity key, the item type and the item name do not determine membership. A matching inactive item remains inactive. Renaming or reassigning the supplier out of scope withdraws the product without deleting its identity. Returning it to scope applies its own current status on the same linked Life ID.

Healthcare owns only Item Code, Item Name, Order UOM and the item's active state. Life keeps its local supplier link and manufacturing configuration, including content quantity, content unit, production line, conversions, raw materials, BOM versions and approvals. Authorized Healthcare item editors can amend Order UOM. The first amendment preserves the previous unit of issued orders without rewriting historical transaction lines. Existing product configuration stays in Life. Procurement routing and raw material transfer rules remain separate.

**Recovery limits.** Recovery uses saved database records and the original Healthcare database identity and Item ID. It cannot reconstruct deleted configuration. A genuine duplicate code already owned by a raw material or an unrelated item remains visible as an identity conflict under the existing unique item-code constraint. Life protects that record and retries automatically. A corrected source code is picked up without manual synchronization. The catalog summary reports the latest result per source identity and may change while background pages arrive.

## Isolated verification

These checks used isolated PostgreSQL databases and test data. No live database or DigitalOcean environment was accessed or modified. The numbers below are test results. Live recovery counts depend on the existing records, supplier spelling, pairing and signed delivery.

| Check | Result |
| --- | --- |
| Recovery of an existing catalog | Reproduced 14 scanned and 14 deactivated in 0325 using a mixed-case longer supplier name. After upgrade, all 14 active source items returned on their original Life IDs with zero new products. |
| Manufacturing and order history | Compared IDs and row checksums covering BOMs and components, production orders, bookings, completions and consumption, batches, inventory, movements and PO records. They were unchanged after recovery and the subsequent code, name and unit amendment. An earlier piece-based receipt still showed 70 placed and 25 remaining out of 95 after the master changed to carton. |
| Background delivery | A separate 158-item case resolved 157 previously blocked items and recovered the remaining previously deactivated item. Tested a lost acknowledgement, worker restart, duplicate delivery, stale revisions, invalid signatures, supplier renames and reassignment, supplier and item status changes, different local IDs, BIGINT identities beyond JavaScript's safe range, missing local supplier and protected raw material collisions. |
| Browser comparison | Compared 0324 and 0326 in Chromium. Checked mixed receipt queues, repeated selection, previous and next, search, sort persistence, paging, default and saved card layouts, long names, and view-only access in both workspaces. |
| Physical placement | Placed international lots of 35 and 65 across locations in two steps in both workspaces. Tested direct entry, existing Life dispatch receipts, a raw transfer and a factory release with 60 released and 40 still quarantined. Duplicate submissions created no further stock movement. Excess quantities were rejected. |
| Active commitments | With 22 reserved on the first lot and 35 held on the second, availability stayed at 13 and 30 through partial and final placement. Receipt identities and reservation references stayed intact. |
| UOM amendments | Tested authenticated Healthcare edits, invalid input rejection, preservation of the approved conversion, and the earlier unit on the PO PDF, schedule and signed order. Repeated Box and Pack changes kept PCS in both historical placement forms. |
| Deployment | Fresh Healthcare cloud and local histories and the independent Life history migrated successfully. Clean installations had the expected empty pairing. A paired 0325 upgrade and subsequent read-only check reached both heads with zero pending migrations. Tested the Gunicorn login and workspace switch with a manager and staff account. Verified the migration manifests, packaged assets and Life UOM catalog. |

The mixed-queue browser tests used test identities with separate viewer and editor grants. Repeated historical unit checks used isolated SQL amendments and a simulated verified source line. Separate Chromium tests used the actual login, workspace selector and Healthcare item editor.

The isolated application also logged an existing table-definition warning for Life Item Analysis. That separate module was outside the two requested corrections. No production rollout, live data recovery or hosted performance measurement was performed.
