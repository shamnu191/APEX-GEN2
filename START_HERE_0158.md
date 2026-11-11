# APEX GEN2 0158 — local preview update and backup-first startup

## Package and verification status
This is the complete source package based on `APEX_0157_DigitalOcean.zip`, not a patch kit. It includes both independently maintained workspace applications and all inherited migration histories. The new code passed the offline checks listed in `tests158/VERIFIED_RESULTS_0158.json`. Live Flask/PostgreSQL integration and native Windows execution were **not** performed in the build environment. Do not treat offline fixture checks as production certification.

## Local installation
1. Close all local APEX processes. Extract the ZIP into a fresh folder, keeping the previous installation available.
2. Place your existing **root `.env`** beside `APEX_UPDATE.bat`. Preserve all signing keys and database URLs; do not replace them with example values. Preserve separately stored uploads and instance files using the existing storage configuration. This package contains no business data or uploaded files.
3. If this new folder has no `.venv`, run `SETUP_APEX.bat`. Do not copy a virtual environment from another computer.
4. Run `APEX_UPDATE.bat`. If databases are already current, it verifies both and starts the application. If migrations are pending, it backs up **both** databases, verifies both archive files, shows the pending revisions, and asks you to type `UPDATE` before applying anything.
5. After the checks succeed, the usual local launcher starts APEX. An error stops the process rather than guessing or repairing history.

Your local names such as `project_two` and `sierra_life` are supported. **Do not rename these databases to the production names.** Connections come from the existing `DATABASE_URL` and `SIERRA_LIFE_DATABASE_URL`.

## PostgreSQL backup tools
Pending migrations require matching `pg_dump` and `pg_restore` client binaries. Windows Program Files PostgreSQL directories and PATH are searched. A newer server may require a sufficiently recent client. When needed, specify the actual installed directory:

```bat
APEX_UPDATE.bat --pg-bin "C:\Program Files\PostgreSQL\18\bin"
```

Default backup destination is the current Windows user's actual Desktop `APEX_DB_BACKUPS`, in a unique timestamped subfolder. Both `.dump` files, review files and `UPDATE_MANIFEST.json` are retained outside the source folder. An alternate local destination can be provided:

```bat
APEX_UPDATE.bat --backup-dir "D:\APEX_DB_BACKUPS"
```

The updater checks the archive table of contents and reads/decompresses the whole archive to a null SQL file, then verifies SHA-256. This is **not a restore rehearsal**. Backup files contain private business data; keep them on a protected disk, never in GitHub. Passwords are not included in command arguments, review files or manifests.

## Optional commands
```bat
APEX_UPDATE.bat --check-only
APEX_UPDATE.bat --no-start
```
`--check-only` performs read-only status checks; exit code 3 means pending migrations exist. It neither backs up nor starts ERP. `--no-start` runs the controlled update and final checks without starting ERP.

## Migration scope
0158 adds **no database migration**. Healthcare remains at `20261111_0157_po_notices`; Life remains at `life_0009_central_scope`. All 432 inherited migration integrity entries are unchanged. An older local Healthcare database still at `20261107_0151_federation` requires the inherited 0157 migration. The updater generates fresh reviews; do not reuse an old review hash from a different PC or package.

## Safety boundaries
The updater refuses production mode, non-loopback connections, missing/incorrect workspace identity, shared target databases, unverified migration sources, existing schema drift, failed backups and changed reviews. It does not create a new database, stamp revisions, reset data, downgrade, skip migration history, or restore automatically. Initial provisioning remains a separate procedure.

Close other ERP processes and stop other writers before updating. The two independent databases cannot share one atomic schema transaction: if one succeeds and the next fails, the first can remain updated. Inspect both revisions and the retained update manifest before retrying; never blindly reset either database.

## DigitalOcean
Existing Docker, Gunicorn, `.do` and separate migration-job configuration is retained. `APEX_UPDATE.bat` is **local-only**, not a replacement for that deployment process. No deployment is part of this release.

## Release documents
`IMPLEMENTATION_REPORT_0158.md` describes the implementation and limits. `RELEASE_MANIFEST_0158.json` is the authoritative inventory for this ZIP. Earlier release reports/manifests are retained for history; their test results and old hashes are not current certification for 0158.
