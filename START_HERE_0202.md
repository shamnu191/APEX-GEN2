# APEX GEN2 0202 — Delivery Requests and Delivery Schedule

This is a complete application built from **APEX_0201.zip**. It updates Healthcare Delivery Request coverage, internal previews, shared delivery/cancellation actions and validated Transfer Out Step 2 initialization. It adds **no database migration** and no application dependency.

## Local installation

1. Stop the local APEX processes and workers. Extract this complete ZIP into a new directory; do not mix its source with an older extraction.
2. Use your existing local configuration, separately stored uploads and Python environment. Keep credentials and signing keys private. The package includes configuration examples, not real credentials.
3. From the extracted `APEX_GEN2` root, run these read-only checks using your local environment's Python:

   ```powershell
   .\.venv\Scripts\python.exe -m apex_runtime.migration_integrity
   .\.venv\Scripts\python.exe tools\database.py healthcare status
   .\.venv\Scripts\python.exe tools\database.py life status
   ```

   If the local environment has not been set up in this directory, use the retained `SETUP_APEX.bat` procedure first. Do not copy a virtual environment into the release ZIP.

| Workspace | Configuration | Intended business database | Current source head |
| --- | --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` | `20261121_0200_business_reset` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` | `life_0011_proposal_terms` |

Use your intended **local** targets. A previously configured local database can have a different established name; inspect its identity and do not rename/repoint it merely to match an example. The two connections and histories remain independent.

If both databases are current at the 0201 source heads, **there is no 0202 migration to apply**. Start with the existing `RUN_APEX.bat`. Changed assets have updated version references.

## If an older migration is still pending

The 0201 correction to the Healthcare 0200 migration postcheck is retained byte-for-byte. All 466 migration source files and both checksum manifests are unchanged from 0201.

Read `START_HERE_0201.md` for the earlier failure and check the actual status before retrying. For a read-only local preview:

```powershell
.\.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0202-preview.json
```

Keep the migration profile matching the installed history. Use the existing **`APEX_UPDATE.bat`** workflow if retained migrations really are pending. It checks both targets, performs its existing backup verification, presents the pending changes and requires the existing `UPDATE` confirmation. This release does not remove or bypass those safeguards. Do not reset, stamp, downgrade, skip revisions or use a remote override to hide a migration error.

After any separately authorized local update, run:

```powershell
.\.venv\Scripts\python.exe tools\database.py healthcare verify
.\.venv\Scripts\python.exe tools\database.py life verify
```

No Inventory Reset or Data Reset is needed to install or use these delivery improvements. No reset, deployment or connection to your real databases was performed while building this package.

## Where to use the changes

- **Sales / My Delivery Requests:** select a request for its compact preview; open **View Request** for the complete requested/proposed comparison and permitted decisions.
- **Warehouse / Delivery Requests:** use the same compact preview and full detail. Eligible accepted requests show **Delivered** and **Cancelled**.
- **Warehouse / Prepare Stock Response:** Step 1 shows Available Stock Coverage. Steps 2 and 3 show live proposed coverage and then the authoritative review result. Edit, add or remove batch quantities without reloading the page.
- **Delivery Schedule:** select the existing parent schedule. **View Request** opens the exact linked DRQ using the appropriate Sales or Warehouse route, with **Back to Delivery Schedule** navigation.
- **Delivered:** validates the accepted response, confirmed dates and actual stock allocations, then opens **Transfer Out Step 2**. Opening that page does not move stock. Complete the existing Review/Confirm stages to post the delivery.
- **Cancelled:** enter a reason in the Aurora dialog. The shared service cancels eligible undelivered bookings, releases their commitments and synchronizes the request and schedule.

## Reading coverage correctly

**Available Stock Coverage** is an availability estimate, not a Warehouse commitment. Before a saved response exists, requester previews say **Awaiting Warehouse Response**.

**Warehouse Response Coverage** uses the actual prepared/saved response in original requested units. Undefined substitution equivalence displays an explicit non-percentage state. Different products are not added together as though their raw units were interchangeable; where a safe overall percentage cannot be established, per-item coverage is shown.

Private/Cash acceptance already completes its canonical Transfer Out in the existing application. Those completed deliveries display the completed state and cannot generate a second transfer through these new actions.

## Verification and limitations

Read `IMPLEMENTATION_REPORT_0202.md` and `docs/verification_0202/results.json` for executed test results, root causes, source preservation and limits. Tests and repeatable commands are in `tests/README_0202.md`.

Native browser execution was blocked in the build environment before page assertions could run. Desktop/tablet/mobile geometry and real browser clicks are therefore **not claimed as verified**. The included browser tests and synthetic preview generator support that final local check in a permitted browser environment. No full production regression or production migration validation is claimed.
