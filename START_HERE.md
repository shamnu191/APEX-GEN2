# Local setup and update — APEX GEN2 0222

Use this complete application in a new folder. Preserve your existing local configuration, user uploads and normal database backup. This version adds no runtime dependency.

## Configuration

Use your existing local `.env` configuration. Safe configuration templates are included; credentials and signing keys are not.

- Healthcare: `DATABASE_URL` → local PostgreSQL database `defaultdb`.
- Sierra Life: `SIERRA_LIFE_DATABASE_URL` → separate local PostgreSQL database `apex_sierra_life`.
- Keep the existing `SECRET_KEY`, intercompany signing configuration and migration profile appropriate for your database's existing history.
- Do not merge databases, recreate them or change an applied migration history.

Use your existing Python environment or `SETUP_APEX.bat` / `requirements.txt` to prepare one.

## Apply the Healthcare migration locally

Stop the local APEX process. From the extracted `APEX_GEN2` folder in Windows Command Prompt:

```bat
.venv\Scripts\python.exe -m apex_runtime.migration_integrity
.venv\Scripts\python.exe tools\database.py healthcare status
.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0222-preview.json
```

Review the local database identity, pending revisions and returned `sha256`. The Healthcare head is `20261125_0222_expired_return`, following `20261124_0217_inplace_holds`. Earlier pending Healthcare revisions remain in the normal migration chain. This update does not add a Sierra Life migration.

Replace `PASTE_REVIEWED_SHA256` below with the exact hash returned by the preview. If the reviewed local Healthcare database has another name, use that exact name for `--expected-database`.

```bat
.venv\Scripts\python.exe tools\database.py healthcare apply --file healthcare-0222-preview.json --confirm PASTE_REVIEWED_SHA256 --expected-database defaultdb
.venv\Scripts\python.exe tools\database.py healthcare verify
RUN_APEX.bat
```

The migration adds expired-return source records and relationships to canonical Inventory receipts. It does not move, clear or reclassify existing stock, change Sales PO quantities, or copy Healthcare data into Life.

## Use the features

**Operations → Auto Allocation → Create Auto Allocation** contains the five-column Excel template and upload button. Upload identifies canonical Sales PO lines and requests exact Qty to Book; coverage/distribution percentages do not apply to these targets. Correct any shortage, review FEFO batches, then save a provisional draft or confirm directly. Drafts reserve no stock and are rechecked when reopened. Use Start New Allocation for normal percentage-based planning. Existing Excel draft links open the shared workspace.

**Inventory Download** contains Inventory Summary and Inventory by Location. It reports actual remaining physical quantities, including expired stock awaiting clearance. Expired rows have Available Quantity zero. Shelf life is `(EXP − report business date) / (EXP − MFG)`, clamped to 0–1 and formatted `0.00%`; invalid intervals return zero. Normal Inventory Summary, Item Analysis and allocation pickers retain their expiry exclusions.

**Inventory → Expired Return → + Receive Expired Return** requires Area, Customer Name, Item, Batch, MFG, EXP and positive Received Quantity. PO Number is optional and is linked only when it exactly matches a Sales PO. Add actual Warehouse/location quantities until Remaining to Allocate is zero, review and confirm. Each returned batch creates canonical physical Inventory records. Use the detail link to Expired Stock for authorized, location-specific physical clearance. Partial clearance remains pending; full clearance removes the quantity from current physical exports while preserving return and movement history.

## Permissions

Assign through existing User Management:

- Operations Booking Edit for Auto Allocation upload, draft changes and confirmation; existing view restrictions remain authoritative.
- Existing Inventory View permission for Inventory Download.
- Expired Return — View (`inventory_expired_return`).
- Expired Return — Create / Review (`inventory_expired_return_create`, Edit).
- Expired Return — Confirm Physical Receipt (`inventory_expired_return_confirm`, Edit), together with View and Create access.
- Expired Stock — View and the separate Expired Stock — Physical Clearance permission for actual clearance.

Receiving permission does not grant clearance. Existing Holding, delivery, Booking and Sales permissions continue to apply.

Local development only. No deployment is required or performed by this update. DigitalOcean-compatible build and startup files remain included for compatibility.
