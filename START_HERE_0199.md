# APEX GEN2 0199 — Received Shipment / Warehouse Receipt Full-Reset Fix

**Base:** Complete APEX_0198.zip. **Local development only.** No deployment or inventory/operational reset was executed by building this ZIP.

## What this fixes

In **Sierra Healthcare → Modules → Admin Control → Inventory & Operational Reset**, the **Complete Healthcare Operational Reset** no longer treats every existing Procurement-linked Warehouse Receipt as a protected dependency. A terminal `RECEIVED_IN_WAREHOUSE` Healthcare inbound Shipment, its Shipment Lines, Shipment Line Batches, activities and comments, and its related Warehouse/Inventory records are now part of the same explicitly reviewed operational reset scope. The parent supplier Procurement PO, dispatch and Life records remain protected. The prior **Inventory Only Reset** behavior is unchanged.

**Important:** This change does not authorize resetting arbitrary shipments. An in-flight Shipment, a partly received shipment without a completed receipt state, a protected financial/other external link, pending intercompany events and unresolved local Factory dispatches may **still block** Complete Reset. Diagnostics must identify the actual record/reason; do not bypass those checks.

### Backup behavior

**Backup verification remains optional, as explicitly requested for 0198.** The optional backup feature is retained but a missing backup reference does not block reset. Without a recoverable backup, Complete Operational Reset may irreversibly destroy historical transactional records. All other central-admin, diagnostic, fresh-password, CSRF, exact-phrase, maintenance lock, snapshot, transaction and audit safeguards remain mandatory.

## Required local migration before using 0199

This release adds one **schema/trigger-only**, forward-only Healthcare migration in **both** Healthcare migration profiles:

`20261121_0199_received_reset`

It follows `20261121_0198_backup_optional`. It updates the authorized reset guard function and adds five shipment-table replay fences. It **does not execute a reset, delete business data, modify a Purchase Order, alter stock balances or change Life**. It does not require a third database. Do not stamp, reset or downgrade migration history to bypass an error.

Run from a **clean, extracted APEX_GEN2 directory** and with a reviewed, authorized **local** Healthcare database configuration:

```powershell
python -m apex_runtime.migration_integrity
python tools/database.py healthcare status
python tools/database.py life status
python tools/database.py healthcare preview --file healthcare-0199-preview.json
```

Verify the preview's Healthcare workspace identity, **actual local database name** (`project_two` if that really is your local Healthcare DB; `defaultdb` if that is your correctly identified environment), selected migration profile, source checksum and pending revisions. Apply only to the verified intended local database:

```powershell
python tools/database.py healthcare apply --file healthcare-0199-preview.json --confirm ACTUAL_SHA256_FROM_REVIEWED_PREVIEW --expected-database YOUR_VERIFIED_HEALTHCARE_DATABASE
python tools/database.py healthcare verify
python tools/database.py life verify
```

The uppercase values are placeholders; **never type them literally**. Never apply migrations against a business/production database without independent approval and change control.

## How to use safely

1. Select **Sierra Healthcare** and sign in as the central ERP administrator.
2. Open **Modules → View All Modules → Admin Control → Inventory & Operational Reset**.
3. Explicitly choose **Complete Healthcare Operational Reset** (neither mode is selected by default).
4. Run **Check Reset Dependencies**; inspect the **Received Inbound Shipments** counts and receipt/stock records marked **Included**. Download the Excel preview if useful.
5. If the tool identifies a true external dependency, resolve it through the authorized workflow. Do **not** delete linked records manually to make the blocker disappear.
6. Only if you **deliberately intend** a destructive reset, follow the existing fresh administrator reauthentication, maintenance reason, snapshot and exact-phrase review. **Opening the module or applying this migration never runs a reset.**

**This package was not applied to your database.** Real PostgreSQL/Flask integration and native-browser verification were not available in the authoring environment. Before relying on the new destructive scope in a real database, run the included regression plan against an isolated restored/disposable Healthcare database and inspect the results. Do not treat the SQLAlchemy/SQLite graph tests as proof of production safety.

See `IMPLEMENTATION_REPORT_0199.md` and `tests/README_0199.md`.
