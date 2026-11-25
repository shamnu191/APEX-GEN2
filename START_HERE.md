# Local setup and update — APEX GEN2 0223

Use this complete application in a new folder. Preserve your existing local configuration, user uploads and normal database backup. This version adds no runtime dependency.

## Configuration

Use your existing local `.env` configuration. Safe configuration templates are included; credentials and signing keys are not.

- Healthcare: `DATABASE_URL` → local PostgreSQL database `defaultdb`.
- Sierra Life: `SIERRA_LIFE_DATABASE_URL` → separate local PostgreSQL database `apex_sierra_life`.
- Keep the existing `SECRET_KEY`, intercompany signing configuration and migration profile appropriate for your database's existing history.
- Do not merge databases, recreate them or change an applied migration history.

Use your existing Python environment or `SETUP_APEX.bat` / `requirements.txt` to prepare one.

## Check the existing Healthcare migration locally

Stop the local APEX process. From the extracted `APEX_GEN2` folder in Windows Command Prompt:

```bat
.venv\Scripts\python.exe -m apex_runtime.migration_integrity
.venv\Scripts\python.exe tools\database.py healthcare status
.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0223-preview.json
```

Review the local database identity, pending revisions and returned `sha256`. The Healthcare head is `20261125_0222_expired_return`, following `20261124_0217_inplace_holds`. Earlier pending Healthcare revisions remain in the normal migration chain. This update does not add a Sierra Life migration.

Replace `PASTE_REVIEWED_SHA256` below with the exact hash returned by the preview. If the reviewed local Healthcare database has another name, use that exact name for `--expected-database`.

```bat
.venv\Scripts\python.exe tools\database.py healthcare apply --file healthcare-0223-preview.json --confirm PASTE_REVIEWED_SHA256 --expected-database defaultdb
.venv\Scripts\python.exe tools\database.py healthcare verify
RUN_APEX.bat
```

There is no new migration in 0223. If 0222 is already applied, no schema change is needed. When upgrading from an earlier build, the retained 0222 migration adds expired-return source records and relationships to canonical Inventory receipts. It does not move, clear or reclassify existing stock, change Sales PO quantities, or copy Healthcare data into Life.

## Use the features

**Operations → Auto Allocation → Create Auto Allocation** has Back to Operations Modules on the left and Upload Excel on the right. Upload Excel opens a nested page with Minimum PO Coverage (%) and Distribution (%), the template download and file upload. Enter at least one percentage (greater than 0, up to 100, at most two decimal places); if both are supplied, the existing Distribution ≥ Minimum rule applies.

Keep the exact five template columns: PO Number, Line Number, Item, Open Qty, Qty to Book. Item may be blank; the system resolves it from the canonical PO and line. Keep identifiers formatted as Text. Open Qty is a reference checked against the current system requirement. Qty to Book remains the requested cap. The shared planner applies first-pass Distribution, earliest-due allocation and final Minimum Coverage, then resolves physical sources by FEFO. Underfunded targets and invalid minimum coverage remain visible and must be corrected before booking.

Valid uploads open the existing Review & Book screen automatically; shortfalls return to Create Auto Allocation for correction. Review batches, edit references/dates, download the provisional report, save a draft or confirm booking. Drafts reserve no stock. Reopening and confirming recheck current stock. Percentages persist through selection, review, current-page and proposal exports, drafts and confirmation. Committed exports use the recorded booking snapshot. Older Excel drafts without percentages open the strategy step while keeping their draft identity, references and requested quantities. Auto Allocation Drafts remains on the Auto Allocation hub.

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

These instructions are for local development. The production-compatible build and migration checks are included; for DigitalOcean deployment, follow `DIGITALOCEAN_UPDATE_0223.md`. Packaging does not deploy or change databases.
