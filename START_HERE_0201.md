# APEX GEN2 0201 — Local Healthcare migration 0200 verification repair

**Full source build. No reset performed. No deployment.** This release fixes the *pending* Healthcare migration `20261121_0200_business_reset` without renaming it or changing its migration SQL.

## Why the 0200 update stopped

The 0200 migration installs **117** `trg_reset_fence_0197` business-transaction triggers and separately adds an archive column on preserved Admin table `admin_action_reversals`. Its original post-migration checker used *all* `to_regclass('public....')` references as its trigger checklist: that mistakenly included `admin_action_reversals`, which deliberately receives no business-data reset trigger. The checker then reported a missing trigger after applying the DDL. PostgreSQL migrations are intended to run transactionally and roll back on this exception; **confirm the actual recorded state before retrying**, because the originating Windows updater did not disclose the exact database exception.

The 0201 source repair changes only the Healthcare local/cloud **0200 revision's postcheck** to derive its 117 targets from actual `CREATE TRIGGER` statements. The Admin archive-column check is retained. Existing schema SQL, all prior revisions, two-database architecture and the Data Reset runtime are unchanged. The 0200 revision remains `20261121_0200_business_reset`.

## Safe local retry

1. **Stop all APEX local processes and background workers.** Use the **complete, clean** `APEX_0201.zip` (do not overlay its files onto an older source folder). Transfer your own existing `.env` securely and use your own preinstalled local virtual environment. Do not copy credentials into chat or into this ZIP.
2. In the newly extracted `APEX_GEN2` directory, use the local environment Python and run:

   ```powershell
   .\.venv\Scripts\python.exe -m apex_runtime.migration_integrity
   .\.venv\Scripts\python.exe tools\database.py healthcare status
   .\.venv\Scripts\python.exe tools\database.py life status
   ```

   Check that **Healthcare** points to your intended local database and normally records `20261121_0199_received_reset` with `20261121_0200_business_reset` pending. **Life must remain independently current.** If Healthcare already reports 0200 or has schema problems/partially added Admin archive metadata, stop and review those results. Do not stamp/downgrade/recreate the DB.
3. Keep the backup/archive and review records from the failed update; do not delete them. Run the package's ordinary **`APEX_UPDATE.bat`** to recheck both database targets, create a fresh safe local backup and preview, and ask for the reviewed `UPDATE` confirmation. It does **not** run an Admin Data Reset. Do not run it against remote DigitalOcean databases.
4. When it completes, verify separately:

   ```powershell
   .\.venv\Scripts\python.exe tools\database.py healthcare verify
   .\.venv\Scripts\python.exe tools\database.py life verify
   ```

   Confirm Healthcare has revision `20261121_0200_business_reset`, no pending revisions, no missing columns and `schema_ready: true`. **Do not run the destructive Data Reset** until separately tested and authorized.

**If the update still stops:** keep the new backup folder and provide the **sanitized** output of `tools\database.py healthcare status`, including `revisions`, `pending` and `schema_problems`. Do not upload your `.env`, PostgreSQL dumps, credentials or SQL data. A different genuine PostgreSQL DDL/constraint failure is possible and cannot be diagnosed from the generic updater message alone.

## Tests and limits

- Automated source/catalog simulation: see `tests/test_0201_migration_verification.py`.
- Retained source-level checks: `tests/test_complete_business_reset_0200_source.py`.
- Both migration profiles verified by `python -m apex_runtime.migration_integrity`.
- No real `project_two` or `defaultdb` migration, SQL execution on a live PostgreSQL server, Data Reset, Docker deployment or production action was performed here. This is a targeted **migration repair candidate**, not certification of a business-data reset.
