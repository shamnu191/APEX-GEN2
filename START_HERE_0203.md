# APEX GEN2 0203 — Remove Items from Inventory

This is the complete application, continued from **APEX_0202.zip**. The new feature is under **Sierra Healthcare → Admin → Remove Items from Inventory**. It is visible in the existing Admin module links and as a button at the top of the Admin dashboard. Only an active central ERP administrator can use it.

## Local update

1. Stop your local APEX application processes and workers. Extract this complete ZIP into a **new folder** and use your existing private local configuration and supported Python environment. Keep separately stored attachments/uploads in their established location.
2. From the extracted `APEX_GEN2` directory, run the retained read-only checks:

   ```powershell
   .\.venv\Scripts\python.exe -m apex_runtime.migration_integrity
   .\.venv\Scripts\python.exe tools\database.py healthcare status
   .\.venv\Scripts\python.exe tools\database.py life status
   .\.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0203-preview.json
   ```

3. Use the existing **APEX_UPDATE.bat** local update workflow to review and apply the pending Healthcare schema change. Keep the migration profile matching your installed history. The updater retains its existing backup and `UPDATE` confirmation process; this is separate from using the new item-removal page.
4. Verify the local schema, then start APEX with the existing **RUN_APEX.bat**:

   ```powershell
   .\.venv\Scripts\python.exe tools\database.py healthcare verify
   .\.venv\Scripts\python.exe tools\database.py life verify
   ```

If this extraction has no local environment yet, follow the retained `SETUP_APEX.bat` instructions. Do not mix old and new application source. If the updater reports a problem, inspect its sanitized status; do not stamp, reset, downgrade or skip a revision. The earlier 0201 correction to the 0200 migration postcheck remains intact.

| Workspace | Existing connection | Intended centralized business database | Release head |
| --- | --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` | `20261122_0203_item_removal` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` | `life_0011_proposal_terms` — unchanged |

Use the existing intended **local** targets for local implementation/testing; do not repoint a configured connection merely to match the example name. The application also verifies the configured target and its Healthcare workspace identity. Nothing in this package deploys the application or executes inventory removal on startup or migration.

## Use the new Admin button

1. Sign in as a central Admin and select **Sierra Healthcare**.
2. Open **Admin → Remove Items from Inventory**. Its application path is `/admin/inventory-removal/`.
3. Search by item name or code. Tick individual items or use the heading checkbox for the current page. Selections stay selected while searching and paging; use **Clear Selection** to start over.
4. Enter the required removal remarks and click **Remove Selected Items**.
5. Review the single confirmation: selected items, actual quantities to remove, affected stock commitments and remarks. Confirm only the intended removal.

The service rechecks the reviewed stock and commitments, then removes all current stock belonging to those selected items across their batches and locations in one transaction. Item Master, original receipt quantities and completed history stay available. The page shows success only after commit.

**No email configuration or verified-backup prompt is required by this new item-removal page.** It does not invoke the separate Complete Healthcare Data Reset operation. If stock or commitments change after review, the page asks you to review the updated state; it does not silently remove different quantities.

## Affected open work

- Selected Booking allocations are released. Their original approved item/quantity stays intact. Use the existing Booking Status **Reselect stock** link to allocate fresh stock for the affected group; unrelated active groups remain allocated.
- Selected Warehouse Holding ownership is released with its existing action history; other held items remain held.
- Affected pending Warehouse responses require a versioned Warehouse revision. Removed choices are cleared from editable state; unaffected choices remain available to the authorized revision.
- Affected Auto Allocation draft choices require recalculation/reselection. Stale submissions cannot consume removed stock.

Use **Inventory Summary** and **Movement History** after success. Movement History includes **ADMIN ITEM REMOVAL** records, with the actual batch/location quantities. New, valid receipts for the same Item Master items continue to work normally.

## Evidence

`IMPLEMENTATION_REPORT_0203.md` explains the implementation, email findings and boundaries. Executed results are in `docs/verification_0203/`; repeatable test commands are in `tests/README_0203.md`.

All destructive testing used disposable local synthetic PostgreSQL databases. No real inventory was removed, no real notification was sent, and no deployment was performed. Native browser geometry was not verified; the UI evidence is the actual Flask-rendered templates and JavaScript DOM/controller tests.
