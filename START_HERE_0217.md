# APEX GEN2 0217 — Inventory and Stock Holding Corrections

This complete local application continues from `APEX_0216_Expired_Stock_Holdings_ASN_Complete.zip`. Use this guide for this release. Earlier guides, manifests and verification reports are retained as release history. No deployment was performed.

## Local update

1. Stop your local APEX processes, retain your usual database backup, and extract this ZIP into a new folder.
2. Retain your existing local `.env` and user/upload files. Use your existing environment or the normal `SETUP_APEX.bat` / `requirements.txt` process. This release adds no runtime dependency.
3. Preserve the two independent business databases: Healthcare `DATABASE_URL` → `defaultdb`; Life `SIERRA_LIFE_DATABASE_URL` → `apex_sierra_life`. Keep your existing configuration and signing key. No credentials, keys or database contents are supplied.
4. Apply the Healthcare migration before starting this version. No Life migration or database merge is required.

From the extracted `APEX_GEN2` folder in Windows Command Prompt:

```bat
.venv\Scripts\python.exe -m apex_runtime.migration_integrity
.venv\Scripts\python.exe tools\database.py healthcare status
.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0217-preview.json
```

Review the returned database name, Healthcare identity, pending revisions and preview `sha256`. The new head is `20261124_0217_inplace_holds`, following `20261123_0216_expired_asn`. Earlier pending revisions remain in the normal migration chain. Confirm that this is your local Healthcare database.

Replace `PASTE_REVIEWED_SHA256` with the exact returned hash. If your existing local Healthcare database has another name, use that exact reviewed name instead of renaming or recreating it.

```bat
.venv\Scripts\python.exe tools\database.py healthcare apply --file healthcare-0217-preview.json --confirm PASTE_REVIEWED_SHA256 --expected-database defaultdb
.venv\Scripts\python.exe tools\database.py healthcare verify
RUN_APEX.bat
```

The new migration adds reservation-mode metadata and a reviewed reconciliation action type. It preserves all old stock positions, original movements and balances. It does not physically return or relocate any historical Holding automatically.

## What changes

- **Expired Stock:** Inventory → Expired Stock opens with **All** selected. Pending and cleared lots remain separately filterable, with exact lot identity, NUPCO, location details and clearance history. The canonical availability query excludes EXP dates earlier than the current business date even before clearance.
- **Warehouse Holdings:** creation moves physical stock into the authorized Holding Area. Release returns it through the existing movement service. Holdings remain indefinite.
- **Operations Holdings:** new records reserve stock at its current source location. Creation, release and cancellation post no physical movement. Authorized Transfer Out consumes the actual source. The quantity-first FEFO workflow remains.
- **Unified Held Stock:** active Warehouse manual, Operations manual and Sales/requester response reservations contribute once. Booking allocations remain separate. The Sales PO On Hold demand calculation is retained and explicitly labelled.
- **Item Booked/Hold Report:** Inventory → Item Booked/Hold Report groups by Item ID before pagination. It includes holding-only Items, compact Booking/Holding reference tables, actual creators, batch/location details, history, filters and six-sheet Excel export.
- **Operations selector:** four bordered columns: Item Name - Item Code, NUPCO Code, Eligible Available Quantity, Select. Long names stay within their cell, with a full-name tooltip and internal horizontal scrolling on narrow screens.

## Historical Operations Holdings

Old Operations Holdings that were actually moved into Holding Area remain marked as physical Holdings. They are not relabelled as in-place reservations by this update.

An authorized user may open the Operations Holding and choose **Review Historical Physical Return**. The preview shows the exact remaining positions, original source locations and recorded movement references. After the Warehouse physically returns those exact units, enter a reason, verify the return and confirm. The system posts the actual canonical return movements and retains the same Holding reservation at its original locations. Held quantity and total On Hand do not change. The audit and Action History preserve the original and return movement references.

This action is blocked if the original movement/source evidence is incomplete, the reviewed quantities have changed, or authorization is missing. It never guesses a return location. Existing Release/Cancel/Transfer controls also remain available according to their permissions and the record's persisted mode.

## Permissions

Use existing User Management to assign only the appropriate access:

- **Item Booked/Hold Report — View** (`inventory_booked_hold_report`). Sales access continues to filter Booking and response lines by canonical Sales scope. Other users' unassigned manual Holdings are not exposed to restricted Sales users.
- **Operations Holding — Review / Reconcile Historical Physical Movement** (`operations_holding_reconcile`) requires Edit plus Operations Stock Holding View. Grant it only to authorized physical reconciliation users.

Viewing the report grants no stock movement or ASN editing permission. Existing Holding permissions remain authoritative. Warehouse and Operations duration rules depend on the record and workflow, not the viewer.

The separate Sales/requester response deadline remains three days from the canonical Warehouse response timestamp. Acceptance converts/preserves its allocation for delivery; rejection/timeout releases only that proposal. Neither action releases unrelated manual Holdings.

## Verification

Actual latest distinct results: **427 passed, 7 reproduced pre-existing legacy reset failures, 10 legacy skips, 0 errors**. All **32 new 0217 cases passed**. Read `IMPLEMENTATION_REPORT_0217.md` and `docs/verification_0217/TEST_RESULTS.md` for scope, evidence and limits.

This package is for local development. DigitalOcean-compatible configuration is preserved; nothing was deployed.
