# APEX GEN2 0118 — DigitalOcean cloud-compatible package

## Scope and status

Prepared from `APEX_GEN2_0118_Table_Scrolling_Delivery_Location_Local (1).zip`.
The deployed cloud baseline last confirmed in the supplied audit was
`20261026_0099` with Variant A Warehouse Stock Holdings. This package also retains
the complete earlier compatible continuation through `20261029_0108_response`.

**Prepared and offline-checked, NOT live-DB certified.** No production credentials,
cloud API, or production database were accessed. An actual PostgreSQL migration
rehearsal and full Flask runtime test could not be executed in this environment:
PostgreSQL/Flask tooling was unavailable and dependency download access failed.
Do not interpret the source/hash tests as a successful database restore test.
Run the upgrade on an isolated restored copy of production before the live push.

## What is preserved

All current application modules, UI assets, branding, import/export code, Celiac
separation, batch/PDF functions, tables' scrolling and Delivery Location changes
come from the uploaded candidate. All 108 previous cloud-compatible migration
scripts are byte-for-byte preserved. The 99 confirmed production-lineage files
are included in those 108. Only hosting configuration, optional existing Spaces
support and migration deployment support were changed.

The newer migrations are:

1. `20261030_0113_celiac` — parent reconnected to `20261029_0108_response`.
   The schema/data operation body is unchanged from the uploaded candidate.
2. `20261030_0114_smart_import` — unchanged.
3. `20261101_0117_task_assignees` — unchanged.
4. `20261101_0118_delivery_location` — unchanged; final head.

There are **112 migration scripts**, one linear chain and one head. File count,
release labels such as 0118 and Alembic revision suffixes are not the same thing.

| Current valid cloud revision | Pending migration scripts |
| --- | ---: |
| `20261026_0099` | 13 |
| `20261029_0108_response` | 4 |
| `20261030_0114_smart_import` | 2 |
| `20261101_0117_task_assignees` | 1 |
| `20261101_0118_delivery_location` | 0 |

**Do not use this package to stamp/convert the different local 0099 Durable
Import lineage.** The database gate checks schema fingerprints in addition to
revision names, including the original multi-batch recovery constraint. A
mismatched database is rejected before the automatic upgrade is attempted.

## Before replacing local code

1. Ask users to finish writes for the migration window. The shared Task migration
   adds database triggers, so old code and new code should not concurrently edit
   assignments during the transition.
2. Make a fresh full PostgreSQL `.dump`, verify it and retain the current Git
   commit. Test restoration and the new upgrade in an isolated database.
3. Extract this ZIP into a new empty temporary folder. Keep `.git`, `.env`, local
   backups and local runtime uploads in the existing GitHub repository.
4. Copy the extracted CONTENTS into the existing GitHub repository, replacing
   matching code/config files. Do not run the old V5 deploy manager.
5. Run `APEX_CHECK_BEFORE_PUSH.bat` FROM THE EXISTING REPOSITORY. It requires only
   Python; it does not contact a database, stage/commit, or push.
6. If known old alternate migration files remain, it lists them and asks you to
   type `ARCHIVE`. It then moves those EXACT known files to a timestamped sibling
   folder outside GitHub, not deletes them. It refuses unknown/modified extras,
   missing expected files or changed historical migration code. Review those
   cases rather than force-removing them.
7. Expect `SOURCE CHECK PASSED: 112 migrations; head=20261101_0118_delivery_location`.
   Review GitHub Desktop; include the obsolete migration removals in the commit.
   Review the whole change list for accidental local secrets/backups (ignores do
   not untrack a file previously committed). Do not push before the DB rehearsal.

Equivalent source-only CMD command, from the repository root:

```cmd
python -m deploy.source_check --clean-known-extras
```

The archive is LOCAL SOURCE ONLY. No tables, company data, users, inventory or
cloud migration rows are touched by this checker. Windows CRLF/LF conversion is
normalized for hash comparison, without editing migration operations. Expected
migration files shipped in the ZIP retain the original raw bytes.

## Cloud run command and variables

Keep the existing app, attached database and all existing secrets. NEVER replace
`DATABASE_URL` with a local/test connection. Do not regenerate `SECRET_KEY` or
`EMAIL_TOKEN_ENCRYPTION_KEY` just for an update.

Existing `gunicorn ... run:app` commands are supported because the root
`gunicorn.conf.py` is loaded. Explicit configuration is clearer:

```text
gunicorn --config gunicorn.conf.py --worker-tmp-dir /dev/shm --bind 0.0.0.0:8080 --workers 1 --threads 4 --timeout 600 run:app
```

Keep the public HTTP port at 8080. The sample uses the existing one-container
1-worker setup. Runtime remains Python 3.12.13. The requirements include the
candidate's Gunicorn/psycopg dependencies, without pytest. No local `.env` is
included; `.env.example` and `.env.digitalocean.example` are templates only.

## Automatic migrations

Default behavior keeps the existing automatic startup workflow. Gunicorn runs
`python -m deploy.migrate` ONCE in its master before starting workers. The runner:

- validates the exact packaged revision graph and migration hashes;
- checks the existing DB in an explicit read-only transaction;
- acquires a shared PostgreSQL transaction advisory lock before upgrade;
- rechecks state after acquiring that lock;
- runs Alembic's forward upgrade on ONE supplied connection/transaction;
- checks the resulting revision and schema before commit;
- exits with a clear error instead of stamping, resetting or bypassing a check.

No pending revision means no migration operations are executed. Ordinary manual
`flask --app run.py db upgrade` still exists, but does not use this runner's
advisory-lock wrapper; do not run it concurrently with automatic deployment.

The runner passes no local-guided-updater bypass flags. Historical compatibility
validators remain active. It does NOT claim every live database is compatible:
existing legacy workflow history or pre-existing Celiac requests without the
new required metadata can require a separate reviewed conversion.

Database DDL is not automatically undone by DigitalOcean rolling back the app.
An earlier app may be incompatible after a successful schema upgrade. Keep the
matching code/backup and use the maintenance window; do not assume zero risk.

### Preferred native PRE_DEPLOY job (one-time dashboard configuration)

To run migrations outside web-service health-check startup:

1. In the existing DigitalOcean app choose Add components > Create resources from
   source code. Select the same private repository, branch and root directory.
2. Change resource type to **Job**, name `db-migrate`.
3. Trigger **Before every deploy** (`PRE_DEPLOY`).
4. Run command: `python -m deploy.migrate`.
5. Supply the SAME runtime `DATABASE_URL`, `SECRET_KEY` and other needed app
   settings. A service-level environment variable is not automatically shared
   with a separate job: use app-level secrets or explicitly bind the same values.
6. Set `APEX_MIGRATIONS_MANAGED_BY_JOB=1` on the WEB SERVICE, and save both changes
   together. Then the web process verifies that the job reached the target head
   instead of running migrations a second time.

Do not set the flag before the job exists. No job is created merely by copying
this ZIP into GitHub. Dashboard resource changes and possible job charges remain
your responsibility. No DigitalOcean resources were created during preparation.

## Isolated rehearsal before production

Restore your production backup into a NEW, separately named test database. Do
not restore over production. In a separate environment point `DATABASE_URL` to
that restored database, use a staging-only secret and disable outbound email
credentials and automated integrations. Install requirements and run:

```text
python -m deploy.predeploy_gate
python -m deploy.migrate
python -m flask --app run.py db current
python -m deploy.predeploy_gate
```

Then test login, existing records, Inventory/receipts/stock holdings, Sales PO
partial-column compare/confirm, Delivery plans and batch PDFs, Tasks and location
editing. Compare old record counts and important quantities before/after. The
latest Location migration requires old Location values to remain NULL initially.

Some migrations legitimately backfill non-stock metadata: sales area links and
shared-task assignment rows. The retained Request Import migration marks obsolete
queued import protocol attempts FAILED instead of executing them. This is not
"no database changes". No reset/delete-all business-data operation was added.

## Read-only production check BEFORE push

From your LOCAL extracted/repository folder (not the older cloud container), use
an authorized public database connection with the same values as production.
Keep it out of command history. In a new PowerShell session, with the existing
backup environment variable already configured:

```powershell
$env:DATABASE_URL = $env:APEX_PROD_DATABASE_URL
python -m deploy.predeploy_gate
```

This command uses an explicitly read-only PostgreSQL transaction. It does not
execute Flask startup or Alembic upgrade. Your PC must be an allowed Trusted
Source. Do not paste credentials in chat. A passed preflight is NOT a replacement
for the restored-database migration rehearsal above.

After a tested production deployment, verify in App Platform Console:

```text
python -m flask --app run.py db current
```

Expected: `20261101_0118_delivery_location (head)`.

## Rollback / stop rules

Never delete/reset/truncate the DB, stamp a revision, fake a migration, or disable
the checker to resolve a failure. A failed source check writes nothing to the
DB. A failed read-only DB preflight writes nothing. The automatic migration
runner uses a transaction for the forward upgrade and postcheck; a successful
commit is real and is not undone by reverting GitHub. Read the specific error,
not only the final subprocess exit code.

Product images still need configured Spaces for persistence. Other uploaded
files are not automatically migrated to Spaces. Existing cloud tables are NOT
included in this ZIP. The temporary admin-only 12-receipt recovery UI is not in
the uploaded candidate, and was not reintroduced; its existing migration/data
constraints are preserved.

## Official platform references

- Python runtime/buildpacks: https://docs.digitalocean.com/products/app-platform/reference/buildpacks/python/
- Before-deploy jobs: https://docs.digitalocean.com/products/app-platform/how-to/manage-jobs/
- Alembic supplied-connection transactions: https://alembic.sqlalchemy.org/en/latest/cookbook.html#sharing-a-connection-across-one-or-more-programmatic-migration-commands
- PostgreSQL advisory locks: https://www.postgresql.org/docs/16/explicit-locking.html#ADVISORY-LOCKS

## Checks actually performed for this package

- 392 Python files compiled for syntax; all also parsed using Python 3.12 grammar.
- 120 Jinja templates parsed (not live Flask rendering).
- 80 JavaScript files passed Node syntax checks.
- Real Alembic ScriptDirectory loaded all 112 revisions with one head and verified paths from 0099, 0108, 0114 and 0117. No SQL was executed by that graph inspection.
- 108 prior compatible migration scripts match their previous archive byte-for-byte.
- All four new operation bodies match the supplied candidate; only the first parent's revision metadata was adjusted.
- Tested Windows line-ending handling, missing/changed historical files, refusal of unknown extra files, and archiving the exact 20 known alternate filenames.
- Config was imported in isolation without TEST_DATABASE_URL; invalid/missing DB URLs and incomplete Spaces configurations were rejected. No connection was made.
- Mocked runner boundaries verified lock invocation, shared connection handoff, no-op at head and rollback propagation on simulated failure. These are not PostgreSQL integration tests.
- Windows BAT launcher was inspected, not run on a native Windows desktop.
- ZIP was reopened and CRC/file count checked after packaging.

Do not substitute these checks for the isolated restored-production rehearsal.

Offline checks ran under Python 3.13.5, Alembic 1.18.4 and SQLAlchemy 2.0.50. The production requirements remain pinned separately; this was not a full pinned-dependency runtime certification.
