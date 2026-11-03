# APEX GEN2 0131 — DigitalOcean cloud-compatible package

This is the complete production-code package, **not** a database backup or a proven successful live migration.

## What is preserved
- The 0131 Table Designer / Invoice Filters app code and all new modules, templates and static assets.
- 112 prior migration files from the earlier cloud 0099-compatible/0118 package, byte-for-byte.
- Exactly 10 new forward migration files (0119, 0120, 0121, 0122, 0125-0129, 0131), byte-for-byte from the incoming ZIP.
- DigitalOcean PostgreSQL-only DATABASE_URL handling, slim connection pool, SSL proxy support, safe TestConfig import, and optional Spaces Product Images.
- Python 3.12.13, Gunicorn and safe automatic migration checks.

## How to replace your GitHub source WITHOUT stale migrations
1. BACK UP the DigitalOcean PostgreSQL database and keep the last working Git commit.
2. On a separate staging/restored copy of your cloud PostgreSQL database, test the entire forward upgrade to the package head. This is not done by this ZIP and is a requirement before you push.
3. Extract this ZIP into a NEW EMPTY folder. In your EXISTING GitHub `APEX-GEN2` folder, keep the hidden `.git`, local `.env`, backups and uploads.
4. MOVE your entire existing `APEX-GEN2\migrations\versions` folder to a backup location OUTSIDE the Git repository. (Do not delete the PostgreSQL database.)
5. Copy all contents of this clean ZIP into the EXISTING `APEX-GEN2` folder, replacing matching files. Thus the migrations/versions folder contains ONLY the 122 supplied versions. Do not use the old V5 deploy-manager for this one-time migration-lineage replacement.
6. Run `APEX_CHECK_BEFORE_PUSH.bat` in the Git repo root. It requires SOURCE CHECK PASSED: 122 migrations; head=20261103_0131_designer. Extra, missing or changed migration scripts block the push.
7. Review GitHub Desktop changes (including removed old alternate migrations), commit, and push ONLY AFTER the isolated DB rehearsal succeeds.
8. Observe DigitalOcean Runtime/Deploy Logs, confirm auto migration reaches 20261103_0131_designer, then test login, Invoice filters, Table Designer, Order Tracking, Warehouse, Factory/workspace switching and Ready-to-Ship.

## Protection and limitations
- This package does NOT execute any SQL and contains no local or cloud data.
- Do not run `alembic stamp`, DROP/RESET/TRUNCATE, or blindly delete schema objects.
- The preflight refuses unknown version histories and detects mixed migration folders. The migration runner uses a PostgreSQL advisory lock and a transaction, but these safeguards cannot guarantee that every data-dependent schema migration succeeds.
- No live DigitalOcean database or restored production copy was available for testing during package creation. A production upgrade without the rehearsal can fail safely, and any failed migrations still require investigation.
- Never enable `APEX_MIGRATIONS_MANAGED_BY_JOB=1` unless a real DigitalOcean PRE_DEPLOY job running `python -m deploy.migrate` has been configured.
- Keep production `DATABASE_URL`, `SECRET_KEY`, session encryption keys and OAuth secrets in DigitalOcean settings, not GitHub.

## Existing DigitalOcean run command
`gunicorn --config gunicorn.conf.py --worker-tmp-dir /dev/shm --bind 0.0.0.0:8080 --workers 1 --threads 4 --timeout 600 run:app`

## Automatic migration
Gunicorn's master starts `python -m deploy.migrate` and blocks web workers until migration succeeds. The runner only upgrades if a newer revision exists. It refuses unknown migration histories; it does not wipe or stamp the DB.

Offline source test: `python -m deploy.source_check`
Read-only cloud preflight (after staging): `python -m deploy.predeploy_gate`
Current DB revision (DigitalOcean Console): `flask --app run.py db current`
