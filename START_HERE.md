# Local setup and update — APEX GEN2 0225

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
.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0225-preview.json
```

Review the local database identity, pending revisions and returned `sha256`. The Healthcare head is `20261125_0225_direct_excel`, following `20261125_0222_expired_return`. Earlier pending Healthcare revisions remain in the normal migration chain. This update does not add a Sierra Life migration.

Replace `PASTE_REVIEWED_SHA256` below with the exact hash returned by the preview. If the reviewed local Healthcare database has another name, use that exact name for `--expected-database`.

```bat
.venv\Scripts\python.exe tools\database.py healthcare apply --file healthcare-0225-preview.json --confirm PASTE_REVIEWED_SHA256 --expected-database defaultdb
.venv\Scripts\python.exe tools\database.py healthcare verify
RUN_APEX.bat
```

The new Healthcare-only 0225 migration creates Direct Excel reservation records and exact source ownership. Apply it locally before starting the updated application. Its database identity guard rejects Sierra Life. It does not change existing stock movements, PO quantities or historical migration files. Do not run these local setup commands against your production database. No deployment is part of this update.

## Use the features

**Operations → Auto Allocation → Create Auto Allocation** retains Back to Operations Modules and Upload Excel. Upload Excel first asks for **Sales PO Reference** or **Direct Entry**. Changing the radio clears the incompatible file and provisional selection. Drafts remain on the Auto Allocation hub.

**Direct Entry** uses the worksheet **Direct Allocation** with exactly PO Number, Line Number, Product Name, Qty to Allocate. Enter Product Name, or both PO and Line. Name takes precedence when both methods are supplied. Optional PO/line values are saved for future linking. Qty to Allocate is a positive whole-number maximum. No percentages or PO quantity/status validations apply. **Upload & Allocate Now immediately reserves actual eligible Inventory stock** in Excel row order using FEFO. A shortfall is recorded rather than rejected. No stock means a saved No Eligible Stock result. Ambiguous Items must be selected before posting. No Booking/ASN/Schedule is created. On the result page, download the three-sheet report or release/cancel with a reason. View past allocations using **View Direct Stock Allocations** on the upload page. Pending PO Link does not trigger automatic linking or PO updates.

**Sales PO Reference** uses worksheet **Sales PO Allocation** and the existing strategy/review/draft/booking workflow. Enter at least one percentage (greater than 0, up to 100, at most two decimal places); if both are supplied, Distribution ≥ Minimum applies.

Keep the exact five template columns: PO Number, Line Number, Item, Open Qty, Qty to Book. Item may be blank; the system resolves it from the canonical PO and line. Keep identifiers formatted as Text. Open Qty is a reference checked against the current system requirement. Qty to Book remains the requested cap. The shared planner applies first-pass Distribution, earliest-due allocation and final Minimum Coverage, then resolves physical sources by FEFO. Minimum Coverage is calculated from the current canonical PO Remaining Quantity using exact arithmetic before display rounding. A partially funded target can be booked when its actual allocation meets the threshold. For example, Minimum Coverage 1%, Remaining 15,000 and Proposed 7,101 allows booking 7,101; the original 15,000 target and 7,899 unfunded quantity remain recorded.

All-eligible uploads open the existing Review & Book screen automatically. Mixed uploads show eligible and skipped counts on Create Auto Allocation. Select **Review Eligible Lines** to proceed with eligible selected lines; skipped lines stay visible and are not booked. Deselect a proposed line if it should not be included. Below-minimum shares are released back to the provisional shared stock budget for later qualifying lines. Review batches, edit references/dates, download the provisional report, save a draft or confirm booking. Drafts reserve no stock. Reopening and confirming recheck current stock. Percentages persist through selection, review, current-page and proposal exports, drafts and confirmation. Committed exports use the recorded booking snapshot. Older Excel drafts without percentages open the strategy step while keeping their draft identity, references and requested quantities. Auto Allocation Drafts remains on the Auto Allocation hub.

**Allocation reports and batch details** use one visible row per PO line + Item + normalized Batch Number. Multiple physical receipts/locations can contribute to that row. When MFG or EXP differs, the batch display says **Multiple Dates — See Location Allocation** instead of inventing one date. Every applicable download has three worksheets: **Allocation Summary**, **Batch Allocation**, **Location Allocation**. The Location sheet contains each actual source quantity, Warehouse, Location, Inventory Reference, Receipt/Lot ID and Allocation/Source ID. PO-line quantity, batch total and location total reconcile before a report or booking is accepted. Provisional reports reserve no stock; committed reports use the original booked snapshot.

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

Local development only. Existing DigitalOcean-compatible build, startup and migration checks remain included. This update does not deploy or change databases.
