# APEX GEN2 0200 — Complete Sierra Healthcare Business Data Reset

**Local development candidate, not authorized or verified for production use.** Continued from the complete APEX 0199 archive. The ZIP contains full source, not a partial kit.

## Location

Switch to **Sierra Healthcare** → **Modules** → **View All Modules** → **Admin Control** → **Data Reset**. The previous Admin inventory-reset URL remains under `/admin/inventory-reset/`. The new screen offers **one reset action only**: `Complete Healthcare Data Reset`.

**No reset runs on startup, migration, preview, backup check, or page load.** The authoring work has NOT accessed the user's actual PostgreSQL databases or executed a real reset.

## Exactly what the one reset is intended to do

- Preserve all **Master Data**: Items, NUPCO identifiers, suppliers, customers, hospitals, areas, warehouses, locations, item classifications, Celiac denominations, minimum stock levels, and their configuration/import setup.
- Preserve all **Admin/System Data**: users, roles, permissions, profiles, settings, numbering counters and issued high-water marks, system audit, reset run history, migration history and signed integration replay evidence.
- Clear **Sierra Healthcare business transactions**, including Procurement POs and lines, dispatches, shipments, Warehouse receipts, inventory holdings/movements, Sales Orders, invoices and invoice lines, Bookings/Holds, Delivery Requests, Delivery Schedules, Tasks, Healthcare Factory mirror transactions and operational email/notifications.
- Never access Sierra Life for deletion. Preserve the separate Life database, source, factory records and integration contract.
- The reviewed manifest lists **169 ORM-owned Healthcare tables**: **117 business-transaction** tables (six shared tables are cleared selectively) and **52 Master/Admin/System** tables. Unknown installed table ownership or cross-schema references can block execution. An unknown source is *not* implicitly deleted.

## Backup and financial retention safeguards

**IMPORTANT CHANGE FROM 0199:** The current complete-reset specification requires a verified full Healthcare backup again. The current reset therefore **cannot execute** without a backup registered with the existing restore-rehearsal CLI and matching the *exact* current Healthcare database identity, scope `0200.1` and diagnostic digest. The application does not manufacture evidence by clicking a checkbox.

If **issued invoices** exist, there is an additional **private retention/archival evidence requirement**, described in `docs/FINANCIAL_RETENTION_0200.md`. It is not a substitute for legal advice or an automatic legality determination. If it cannot be verified, the reset is blocked. The operator must obtain the applicable organization's authorized retention determination before using this feature.

## Required Healthcare-only migration

**Forward-only revision:** `20261121_0200_business_reset` follows `20261121_0199_received_reset`, in both local and cloud Healthcare history profiles. It adds optional Admin reversal archive metadata and installs reviewed transactional source fences. Applying the migration **never deletes rows**, executes a reset, changes stock or renumbers existing records. Sierra Life migrations and data are untouched.

Use an isolated local Healthcare database/restore and the existing guarded database CLI:

```powershell
python -m apex_runtime.migration_integrity
python tools/database.py healthcare status
python tools/database.py life status
python tools/database.py healthcare preview --file healthcare-0200-preview.json
```

Review database identity, expected schema, migration profile, SQL changes, and source digest. Apply **only after an independent local backup and approval**, substituting actual values from the preview:

```powershell
python tools/database.py healthcare apply --file healthcare-0200-preview.json --confirm ACTUAL_SHA256_FROM_PREVIEW --expected-database ACTUAL_VERIFIED_HEALTHCARE_DATABASE
python tools/database.py healthcare verify
python tools/database.py life verify
```

The placeholders above are **not literal commands to execute as written**. Never stamp, downgrade, reset or switch databases to force migration success. Do not apply these changes to DigitalOcean, Azure, GitHub or any other production service from this package.

## Development validation to perform before even considering an authorized reset

1. Clone or restore the full Healthcare database into a genuinely **disposable** PostgreSQL database, not the user's live Healthcare connection.
2. Review the 169-table classification against the *actual installed* schema, FKs, custom tables and business ownership. Confirm there are no missing or unclassified tables.
3. Execute the new migration and verify the complete trigger set; test both migration profiles separately.
4. Use the existing private `INVENTORY_RESET_BACKUP_DIR` CLI to create and restore-rehearse a backup of the disposable database; verify it matches the current preflight after the 0200 scope version.
5. If invoices are present, establish legitimate outside-of-app financial retention evidence; otherwise expect a controlled blocker.
6. Test actual HTTP auth/CSRF, full parent-child deletion, master/admin preservation, legal blockers, concurrent writes, rollback, retry and replay protection on the disposable database.
7. Test App reload, Inventory, Procurement, Warehouse, Sales, Invoices, Tasks and signed intercompany retry/creation. No production use until those checks are completed.

## How to register the verified backup in the Admin module

After the read-only **Check Data** diagnostic, copy the exact current **snapshot SHA-256** from the Admin page. Configure a private backup directory outside the ERP source via `INVENTORY_RESET_BACKUP_DIR` and an **empty disposable loopback** PostgreSQL restore target via `INVENTORY_RESET_RESTORE_DATABASE_URL`. Follow `docs/INVENTORY_RESET_BACKUP_0197.md`; the verification must use compatible `pg_dump`/`pg_restore` and must **not** point to Healthcare `defaultdb` or Sierra Life `apex_sierra_life` as the restore destination.

From the application root, in the authorized local environment:

```powershell
python tools/inventory_reset_backup.py --mode COMPLETE_OPERATIONS --admin-id YOUR_CENTRAL_ADMIN_ID --snapshot-digest EXACT_CURRENT_64_CHARACTER_DIGEST --confirm-restore-database apex_restore_healthcare_0200
```

The command requests the current administrator password in the console. The `apex_restore_healthcare_0200` value is only an **illustrative empty disposable database name**; replace it with the exact configured restore target. The backup tool verifies restore and registers its evidence (generally expires within one hour), but **never runs a reset**. Return to the Admin page, click **Refresh Verified Backups**, and explicitly select the verified record matching the snapshot. If the backup list is empty, execution stays disabled. Never supply the actual Healthcare database as a disposable restore target.

**Verification limitation:** In this authoring environment, Flask/psycopg/PostgreSQL and native browser dependencies were unavailable. Isolated SQLAlchemy/SQLite and source-integrity tests are included and executed, but they do **not** establish production database safety. The reset must not be used against real business data based solely on this package.
