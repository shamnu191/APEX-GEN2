# APEX GEN2 0124 AURORA — existing DigitalOcean deployment

## Scope and readiness

This package uses `APEX_GEN2_0124_AURORA_Local_Catchup_Fix(1).zip` for current application code and the preceding `APEX_GEN2_0118_DIGITALOCEAN_CLOUD_COMPAT.zip` for the cloud's historical migration line. It is prepared for a compatibility rehearsal, not certified against an unseen production database.

The last database revision actually shown in this conversation was `20261026_0099`. The 0118 cloud package was prepared afterward; its successful live deployment was not independently confirmed. This build recognizes that same cloud line from `0099`, through `20261029_0108_response` and `20261101_0118_delivery_location`, to its new head. An alternate local history or mixed schema is deliberately rejected, even when revision text overlaps.

- All 112 previous cloud migration files are retained byte-for-byte.
- Four appended migrations are byte-identical to the uploaded source.
- There are 116 revision scripts and one head: `20261102_0122_requester`.
- Build labels 0123/0124 are UI/local-checker build labels, not new database migrations.
- Application logic, templates, styles, JavaScript, models and assets are carried from the new source. Only four application files have hosting/storage changes: `app/__init__.py`, `app/core/config.py`, `app/modules/items/routes.py`, and `app/modules/items/product_images.py`.
- This ZIP does not contain your business data, actual `.env`, keys, backups, verification/test files, screenshots or local launchers.

## One-time source cleanup before this push

Extract into an empty folder. Copy the package contents into the existing local Git repository, preserving `.git`, local `.env`, backups and uploads. Do not run the old V5 deploy manager: it can omit deployment support and retain incompatible migration files.

Run `APEX_CHECK_BEFORE_PUSH.bat` from the existing repository. It checks the complete migration chain, hashes (normalizing Windows line endings), and 15 required deployment files. If the only extra migrations are exact known alternate local scripts, it offers to **move** them into a timestamped archive outside the repository. Type `ARCHIVE` only after reviewing the list. It never modifies PostgreSQL, commits, or pushes. Unknown extras, nested migration scripts, altered expected revisions or mixed deployment code cause a stop.

Expected:

```text
SOURCE CHECK PASSED: 116 migrations; head=20261102_0122_requester
```

The same source-only check without cleanup is:

```text
python -m deploy.predeploy_gate --check-source
```

It needs Python only; it does not initialize Flask or connect to PostgreSQL. Review GitHub Desktop deletions as well as additions. Pushing only added files leaves stale revisions online.

## Required isolated rehearsal before production

Keep a successful backup and the last working code commit. A database backup is not validated merely because the file is non-empty; perform a restoration test.

1. Restore the dump into a **new, isolated** PostgreSQL database, using client tools compatible with the server version. Do not use `--clean` against production. Do not point the live app at the rehearsal database.
2. In a separate extracted copy of this package, create a Python 3.12 environment and install `requirements.txt`. Set `DATABASE_URL` only for that isolated process to the restored database, and set a separate test `SECRET_KEY`. Do not copy production mail credentials into rehearsal; do not send real emails during testing.
3. Run the read-only preflight:

   ```text
   python -m deploy.predeploy_gate
   ```

4. Run the same controlled forward migration used by production startup:

   ```text
   python -m deploy.migrate
   ```

5. Verify the current revision, then run `deploy.migrate` again to verify the already-current/no-upgrade path:

   ```text
   python -m flask --app run.py db current
   python -m deploy.migrate
   ```

6. Validate original business totals, permissions and workflows on the restored copy. Test login, Factory order requests/confirmed orders, PO amendments and requester decisions, local receiving, inventory, shipments, deliveries, shared tasks, Excel/PDF output and Aurora navigation.
7. If any check fails, retain the backup, logs and rehearsal database. Do not stamp, reset, delete migration scripts or bypass a validator. Fix the source/data inconsistency under review first.

## What the four new revisions actually do

| Revision | Supplied behavior retained |
|---|---|
| `20261101_0119_factory` | Adds Factory/local procurement and same-PO amendment/email/receiving fields plus five normalized tables. Deterministically initializes new PO line numbers and counters. |
| `20261102_0120_sierra` | Restores Sierra supplier-name routing, adjusts the existing confirmation rule, and updates three explicitly reviewed historical metadata fields: PO-line route, issued version, and prepared-amendment state. |
| `20261102_0121_factory` | Adds five Factory lifecycle/document/dispatch tables, a receipt dispatch-line relationship, initializes Factory review metadata and copies existing Factory View/Edit access to the new Confirmed Orders permission. |
| `20261102_0122_requester` | Adds requester decisions/corrections in five normalized tables, PO remarks and cancellation retry metadata, and updates the supported notification-source constraint. |

These are the application's supplied forward migrations. It would be inaccurate to say they make no database changes. No database reset, blind inventory insertion, wholesale history deletion or revision stamping is added by this deployment conversion.

## Automatic migration and data preservation

Default compatibility mode uses the existing Gunicorn startup hook to run:

```text
python -m deploy.migrate
```

The runner validates source and performs read-only schema checks before taking its migration lock. It uses the same PostgreSQL transaction/connection for forward upgrades and verification. The existing historical migration validators remain enabled.

For the four new Factory revisions it additionally:

- Locks original public tables to prevent concurrent writes during preservation checks. Use a maintenance window; ordinary users must finish saves before the upgrade.
- Captures original table columns, row fingerprints and physical table identities before each revision.
- Compares original values after the revision, accepting only 0120's exact reviewed routing/issued/status projection.
- Captures the original permissions before 0121. It checks the exact Factory permission copy while still fingerprinting every original permission row, including IDs and timestamps. It does not request a nonexistent pre-121 snapshot on every startup after 0122.
- Allows only each revision's declared new tables and runs its own postchecks before continuing.
- Commits only when the complete forward path and final schema validation pass. A raised error rolls back transactional changes; PostgreSQL sequences may still have gaps. External database writes outside this transaction are not controlled by the runner.

An already-current database gets read-only validation, not new migration operations. Authorized later permission changes are not compared to an imaginary historical snapshot. The advisory lock coordinates this runner and the preceding cloud runner, not unrelated manual migration commands. Do not run `flask db upgrade` concurrently.

Do not run the local-only catch-up/backup scripts against DigitalOcean. They target a different history and are intentionally absent from this clean cloud package.

## DigitalOcean settings

Retain the existing application, managed database and region. Keep the existing encrypted secrets. Do not upload a real `.env` to GitHub.

```text
DATABASE_URL=${apex-gen2-db.DATABASE_URL}
SECRET_KEY=<keep your existing encrypted value>
APP_TIMEZONE=Asia/Riyadh
SESSION_COOKIE_SECURE=true
DB_POOL_SIZE=3
DB_MAX_OVERFLOW=2
GUNICORN_WORKERS=1
GUNICORN_THREADS=4
GUNICORN_TIMEOUT=600
APEX_MIGRATION_TIMEOUT_SECONDS=900
APEX_MIGRATIONS_MANAGED_BY_JOB=0
```

The database component prefix above is the one previously shown in this app. Keep the actual correct attachment binding. Check both app-level and component-level variables: component values override app-level values.

Python remains pinned to `3.12.13` in `runtime.txt` and `.python-version`; existing library pins are retained. Build command can remain blank. Public HTTP port: `8080`.

Run command:

```text
gunicorn --config gunicorn.conf.py --worker-tmp-dir /dev/shm --bind 0.0.0.0:8080 --workers 1 --threads 4 --timeout 600 run:app
```

Startup is invoked as a Python module, not by running a script in `app/core`, preventing the earlier built-in `email` module shadowing error. Production import no longer requires `TEST_DATABASE_URL`; an absent test URL never falls back to production. Standard `postgresql://` bindings are normalized to the application's psycopg v3 driver.

## Preferred native pre-deploy job (optional one-time platform setup)

DigitalOcean provides deploy-time jobs for migration work. Adding a file to GitHub does **not** automatically create or modify a job in an existing app.

After testing, configure one App Platform job named `db-migrate` from the same private repository, branch and source directory as the web component:

```text
Resource type: Job
Trigger: Before every deploy (PRE_DEPLOY)
Run command: python -m deploy.migrate
```

Give the job the same runtime `DATABASE_URL` and necessary application configuration. Do not create another database. Review the job's cost before enabling it. Then set `APEX_MIGRATIONS_MANAGED_BY_JOB=1` on the web service. In this mode Gunicorn only checks that the job has reached the exact target head. Do not enable the flag without creating the job. No second migration command should be placed in `run.py`, the build command, or a parallel startup hook.

For a small one-container app, the retained startup-hook mode works without this platform change, but a native job separates migration duration from the web service readiness check. Neither mode makes a data-sensitive migration zero-downtime.

## Persistent files, email and sessions

The prior authenticated Spaces product-image adapter is retained. App Platform local files remain temporary; this conversion does not migrate existing local uploads. You said you are using table data only, so no Spaces configuration is needed for those database records. Inspect every other attachment module before relying on local files for permanent storage.

Central ERP mail and existing OAuth settings are retained from the source. Keep `SECRET_KEY` and `EMAIL_TOKEN_ENCRYPTION_KEY` unchanged across ordinary deploys. This packaging task does not change session duration or user authentication policy.

## After deployment

Look for `APEX MIGRATION COMPLETE: 20261102_0122_requester`, or `APEX DATABASE ALREADY CURRENT` on a later restart. Then check:

```text
python -m flask --app run.py db current
```

Expected: `20261102_0122_requester (head)`. Do not recreate an admin or database. Confirm key functions and permissions before resuming writes. A healthy web status alone is not proof that every ERP workflow passed.

If startup stops, retain the exact `APEX PREDEPLOY BLOCKED` or `APEX MIGRATION STOPPED` message. Do not disable the checks. Rolling code back does not roll database changes back; use a tested recovery plan and matching backup/code if needed, preserving transactions entered after that backup.

## Validation limits

Offline tests exercise migration-file cleanup, chain continuity, startup command selection, URL configuration, preservation failure handling, and permission-copy checks with test doubles/in-memory SQL fixtures. They are not real PostgreSQL DDL execution. Python/Jinja/JavaScript syntax checks and ZIP checks are also run. No live database, DigitalOcean account, GitHub repository or other external production resource was accessed or changed.

The packaging/test environment used for these offline checks lacks Flask/psycopg/PostgreSQL executables and could not obtain the pinned dependencies. End-to-end Flask startup, actual PostgreSQL migration execution, Windows BAT execution and a restored-production rehearsal were **not performed here**. Refer to `deploy/build_info.json` for the recorded test scope.

## Official technical references

- DigitalOcean Python buildpack: https://docs.digitalocean.com/products/app-platform/reference/buildpacks/python/
- Deploy-time jobs: https://docs.digitalocean.com/products/app-platform/how-to/manage-jobs/
- Heroku-to-App-Platform release/migration mapping: https://docs.digitalocean.com/products/app-platform/getting-started/migrate-from-heroku/
- PostgreSQL transaction/advisory locks: https://www.postgresql.org/docs/16/explicit-locking.html
