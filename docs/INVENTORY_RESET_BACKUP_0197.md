> **0198 update:** Backup verification is now **optional**, not a reset prerequisite. This document describes the retained voluntary backup-verification workflow from release 0197. See `START_HERE_0198.md` for the current administrator flow.

# Verified backup for Inventory & Operational Reset

This guide applies to the new Healthcare administrator maintenance module in APEX 0197. Both `INVENTORY_ONLY` and `COMPLETE_OPERATIONS` require a **complete Healthcare PostgreSQL backup that has actually been restored and compared**. There is no default mode, backup checkbox, browser file upload or manual “verified” override. The backup command never executes either reset.

## What the verifier proves

The console command authenticates the current central administrator with the existing password verifier and checks the actual Healthcare database name, workspace marker and immutable database instance identity. It refuses a Life database marker. It then:

1. Opens a PostgreSQL `REPEATABLE READ`, read-only source transaction and computes the selected mode's exact diagnostic digest within that snapshot.
2. Exports that snapshot and invokes a full custom-format `pg_dump --snapshot=…`, with no table/schema exclusions. PostgreSQL data, database-stored document bytes, large objects and sequences are included.
3. Reads the archive table of contents and rehearses the complete restore with `pg_restore --single-transaction --exit-on-error` into an explicitly confirmed, initially empty **loopback** database named `apex_restore_*`.
4. Compares Healthcare workspace/instance identity; semantic schema including columns, constraints, indexes, triggers, functions, procedures, views, materialized views, partitions, policies and sequence definitions; sorted, length-framed SHA-256 hashes and counts of every physical table/materialized view; large-object contents; and every sequence's value and `is_called` state.
5. Rechecks the selected diagnostic snapshot and all current source database contents before recording proof. Changes during verification cause failure. Use a quiet maintenance window; an active system can legitimately require a new attempt.
6. Records a private artifact checksum and signed, immutable proof in the existing Healthcare database, attributed to the authenticated administrator. It appends an administrative audit event and writes a private verification manifest.

The archive preserves original owner and privilege statements. The rehearsal deliberately uses `--no-owner --no-privileges`, so production roles/grants are not applied to the disposable local database. Ownership and privilege restoration must be reviewed separately by the authorized database administrator during any real recovery. Foreign tables are rejected because their remote data is outside a complete local database dump.

The evidence expires **one hour after the backup snapshot started**. It is bound to the Healthcare instance, exact mode, scope version and diagnostic digest. Switching modes, changing reviewed operational data, losing or changing the artifact, changing the backup operator's authorization or changing the application's evidence-signing secret invalidates eligibility. Immediately before reset, the backend rechecks the private artifact's full SHA-256 checksum under the reset's maintenance locks. The browser only receives safe reference, timestamp, method, operator and eligibility metadata.

The backup contains the database as it stood at the snapshot. The new backup-proof row and later reset/reauthentication audit events are necessarily created afterward. They are permanent in the live application's administration tables and are excluded from operational reset. Retain the signed verification manifest and downloaded reset report privately as additional recovery records.

## Prerequisites

Use a trusted administrator console on the application host, the existing configured Healthcare application and compatible PostgreSQL client tools. `pg_dump` and `pg_restore` must be from the same installation and at least the server's major version. An operator must have full source read/dump permissions; incomplete permission is a failure, not a partial accepted backup.

Configure:

| Setting | Purpose |
|---|---|
| `DATABASE_URL` | Existing Healthcare source connection. No new business database is introduced. |
| `SIERRA_LIFE_DATABASE_URL` | Existing separate Life configuration; the verifier only excludes it from eligible restore targets and never opens it. |
| `INVENTORY_RESET_BACKUP_DIR` | Absolute private directory outside the complete application/source tree and outside any public storage. |
| `INVENTORY_RESET_RESTORE_DATABASE_URL` | Explicit disposable local PostgreSQL target, on `127.0.0.1`, `localhost` or `::1`, with a database name beginning `apex_restore_`. |
| `HEALTHCARE_EXPECTED_DATABASE` | Optional additional expected database-name assertion, normally `defaultdb` in the installed Healthcare environment. Use the actual disposable database name for isolated tests. |
| `APEX_PG_BIN` or `--pg-bin` | Compatible `pg_dump` and `pg_restore` directory, if tools are not discoverable. |

Passwords stay in the existing server-side connection configuration and process environment used by PostgreSQL tools; they are not command arguments, browser values or printed diagnostic output. The central administrator's password is entered at the console prompt and is not retained in proof or logs. Do not place secrets in shell history or source files.

On POSIX, the backup root must belong to the application operator and have permission `0700`. Generated per-verification directories are private, dump files are read-only `0400` after verification, and manifests are `0600`. Symlinks, application-tree paths, non-regular artifacts, hard-linked artifacts and broader artifact permissions are rejected. On Windows, use a local service-account directory; the command establishes a noninheriting owner-only ACL on each new verification folder and fails if it cannot do so. Windows ACL behavior is not covered by the Linux PostgreSQL tests in this update.

The disposable restore database is a verification environment, not a third ERP workspace. It must be created explicitly by the authorized local PostgreSQL operator before the command. The command never creates/drops databases, clears a target, restores over an existing database, contacts a non-loopback restore target or uses Sierra Life as a target. Existing relations, functions, user schemas, large objects or other connected users cause refusal. After successful verification, it intentionally leaves the restored copy intact for the operator to inspect and securely dispose of through their local database administration process.

## Administrator workflow

1. Open **Admin → Inventory & Operational Reset** and select exactly one mode. Run the dependency diagnostic, resolve any blockers, and review/download its impact report.
2. Record the diagnostic's exact 64-character snapshot digest. Do not generate a synthetic digest or reuse one from another mode/database.
3. Set private backup/restore settings in the trusted local environment. Prepare the distinct empty loopback restore database. Ensure enough private disk space for the dump, restored database and verification sorts.
4. Run the command below from the complete APEX application root, replacing only the administrator ID, reviewed digest, explicit mode and disposable target name with the actual values.

```text
python tools/inventory_reset_backup.py --mode INVENTORY_ONLY --admin-id 1 --snapshot-digest REVIEWED_64_CHARACTER_DIGEST --confirm-restore-database apex_restore_inventory_review
```

For the broader mode, use `--mode COMPLETE_OPERATIONS` with that mode's separately reviewed digest and its own fresh empty restore target. `--pg-bin PATH_TO_MATCHING_POSTGRESQL_BIN` may be supplied. None of these arguments contains a database password or administrator password.

5. Enter the current central administrator password at the prompt. The command reports each real stage and returns the actual backup reference, verified counts, artifact checksum and expiry. `reset_executed` remains `false`. A failed restore or comparison does not create an eligible backup record, and the failure is audited without exposing raw SQL or secrets.
6. Return to the maintenance page and refresh diagnostics/backup status. If the reviewed mode's digest is unchanged and the proof is still valid, the record becomes eligible. Perform the module's separate fresh administrator reauthentication and typed confirmation only when the intended reset is fully reviewed.

If there is no eligible evidence, the final reset remains blocked. A dump's existence, an archive listing, a successful `pg_restore --list`, a managed-backup checkbox or an unverified external backup identifier is insufficient for this module. Existing managed backup retention can continue independently; this verifier creates the concrete restore-tested artifact required by its execution gate.

## Attachments and recovery boundaries

Database `bytea` documents and PostgreSQL large objects are included in the full content comparison. Current scoped DRQ/Warehouse/Operations PDFs are generated from canonical database records, and the complete diagnostic enumerates their ownership and preserved documents. External Item Master/product images remain protected and are not deleted by either mode; they are not included in `pg_dump`. Maintain the existing private/object-storage backup policy for those external master assets. If additional transaction-owned external storage is introduced later, its ownership and backup/cleanup support must be implemented and reviewed before it can be included in reset; there is no blanket filesystem deletion.

**Recovery is an authorized full-database restore, not an Undo button.** A full Healthcare restore reverts Procurement, financial, master and all other Healthcare database records to the backup snapshot, including valid later changes. Stop and reconcile those later changes before choosing that recovery strategy. Restoring only a hand-selected table subset can break canonical relationships and is not provided by this feature.

To rehearse recovery, use another explicitly empty, disposable local PostgreSQL database compatible with the source version, verify the archived checksum privately, restore the full custom archive with the same PostgreSQL tools, inspect the resulting schema/data/identity, and perform application checks only in an isolated environment with network integration disabled. Do not change the real `DATABASE_URL`, overwrite `defaultdb`, replace `apex_sierra_life`, drop a production schema or reset migration revisions to test recovery. Any production restore belongs to the separately authorized database recovery process and requires private credentials, reviewed role/grant handling, encryption configuration and retention of the administration reports.

## Executed test scope

The automated suite `tests/test_inventory_reset_backup_0197.py` executed **10 tests successfully on disposable PostgreSQL 17 in 69.11 seconds**, including the separate application-process restart checks. Every database was a newly created local `apex_test_backup_*` source or `apex_restore_*` target; the fixture refuses non-loopback test endpoints. The ordinary full application fixture compared **170 physical tables and 161 sequences**, and an additional probe case included binary/Unicode data, a historical dropped column, a custom function/trigger, a populated materialized view and a PostgreSQL large object.

Executed cases include:

- Actual complete `pg_dump`, actual local `pg_restore`, full identity/schema/content/sequence comparisons and signed evidence validation.
- Actual schema-only archive generation and restore, rejected as incomplete; no eligible evidence or reset was created.
- Both explicit reset modes through HTTP `POST /admin/inventory-reset/reauthenticate` and `POST /admin/inventory-reset/execute`, using durable central authentication and real restored-backup proof: successful responses were `200 application/json`. Identical retries returned the one committed run and did not duplicate the completion audit.
- Inventory-only historical row retention with current stock zero; complete-mode scoped empty rows with protected Item, Supplier, User, Procurement, Warehouse and Location masters preserved.
- A new canonical 100-unit Inventory receipt and a new Sales Order after each reset mode, with advancing identities and no old stock reappearance.
- Four actual separate Python application-process checks: a fresh Healthcare app/engine after each mode's committed reset observed zero canonical stock and zero Pending Allocation; another fresh process after each mode's new receiving observed exactly the new 100-unit batch and no old stock. These processes also checked the expected retained/deleted receipt and Sales Order counts; they shared no Python/ORM cache with the executing test process.
- Two independently reauthenticated administrators: the first held the real maintenance/table locks; the second received controlled `409 maintenance_busy`; the first completed, with exactly one reset run and one completion audit.
- A real PostgreSQL trigger exception during reset writes: controlled `503 reset_transaction_failed`, complete stock/movement rollback, one permanent failed run/audit, and `409 previous_reset_failed` on the same logical retry.
- Concurrent source sequence advancement and a protected Supplier write during verification, both rejected as stale backup capture.
- Wrong mode/identity/digest/operator authorization, stale timestamps, tampered evidence, changed or missing artifacts, wrong password, nonadmin operator, unsafe/nonempty restore targets and storage inside the source tree, all rejected.

These are backend/HTTP/database tests, not native browser or production tests. Windows ACL execution, managed-provider infrastructure and large production-scale performance were not exercised. Exact aggregate application regression results are recorded in the complete 0197 implementation report. No real user's database was used.

Primary PostgreSQL references: [pg_dump 17](https://www.postgresql.org/docs/17/app-pgdump.html), [pg_restore 17](https://www.postgresql.org/docs/17/app-pgrestore.html), and [snapshot export functions](https://www.postgresql.org/docs/17/functions-admin.html#FUNCTIONS-SNAPSHOT-SYNCHRONIZATION).
