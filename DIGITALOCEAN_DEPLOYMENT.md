# APEX GEN2 0112 — DigitalOcean deployment guide

Source: `APEX_0112_Delivery_Plan_Transfer_View_Local(1).zip`.

## What this package contains

- Full selected 0112 application, including Delivery Plan, requester public batch details, Transfer Out view, canonical models and permissions.
- Original 107 Alembic migration Python scripts copied byte-for-byte; single head `20261028_0107_response`.
- PostgreSQL psycopg3 URL normalization, HTTPS proxy, Gunicorn, persistent image storage through optional Spaces, Python 3.12.13.
- Read-only predeploy DB safety check and automatic forward `flask --app run.py db upgrade` through `gunicorn.conf.py` for the existing single-instance DO web service.
- No test screenshots/reports, local .env, local DB, or backups.

## Important: production migration compatibility

The 0112 source is a later application lineage, NOT the same as the earlier 0099 DigitalOcean-compatible migration files. Historical IDs 0088–0099 have been reused across separate source lines. The actual production database revision and schema MUST be checked before pushing.

A database showing `20261020_0090` alone is NOT enough: an older production build used that revision for Hospital Master, while 0112 expects `20261020_0089` for Hospital Master and `20261022_0090` for Warehouse Holdings. Database revision names can conflict with completely different SQL schemas. The included read-only safety checker will block known mismatches. It is not an exhaustive schema/data proof.

## Before GitHub push

1. Make a fresh full production `.dump` using `pg_dump -F c`. Confirm nonempty backup and preferably rehearse restoring to a disposable DB.
2. Check what has actually been deployed: `flask --app run.py db current` in the existing DigitalOcean console. If it reports an unfamiliar revision, STOP.
3. On an isolated restored copy with the same source code, run `python -m deploy.predeploy_gate`, then `flask --app run.py db upgrade` and test key workflows. This is especially important for 0102/0103 migrations requiring reviewed legacy history.
4. Verify the exact source branch is compatible, not just the text of revision IDs.
5. Keep `.git` and your current secrets. Use the clean production ZIP for source files. Do not carry forward stale migration files from another branch.
6. Commit/push and inspect DigitalOcean Runtime and Deploy Logs. Keep one web container for the embedded migration hook.

## Existing web service Run Command (unchanged)

```bash
gunicorn --worker-tmp-dir /dev/shm --bind 0.0.0.0:${PORT:-8080} --workers ${GUNICORN_WORKERS:-1} --threads ${GUNICORN_THREADS:-4} --timeout ${GUNICORN_TIMEOUT:-600} run:app
```

`gunicorn.conf.py` is discovered automatically when Gunicorn starts from the repo root. Its `on_starting` hook runs the safe-path, module-based `deploy.predeploy_gate` first, followed by normal forward-only Alembic. It never runs a reset/stamp/down migration. A successful empty upgrade is a no-op. A failed check/migration exits instead of booting incompatible code.

**Better for scaling:** Configure DigitalOcean App Platform `PRE_DEPLOY` job running `python -m deploy.predeploy_gate && python -m flask --app run.py db upgrade`, then move the migration commands out of Gunicorn's `on_starting` hook. The included hook is designed for the existing one-instance web service, not multiple replicas.

## Data separation

`DATABASE_URL` must stay bound to the same managed `apex-gen2-db`. Code pushes do not themselves delete PostgreSQL data. Schema migrations can alter data and should be reviewed and backed up first. Product images in local App Platform filesystems are ephemeral; configure DigitalOcean Spaces separately if you use durable uploaded product images. Other attachment types may need separate storage integration.

## Tests and limitations

Packaged source: checked for migrations (original bytes), syntax, Jinja parse, ZIP CRC, no forbidden files. No DigitalOcean deployment or actual live PostgreSQL connection was executed here. This package is a deployment **candidate** and is NOT proof that all 107 migrations can safely upgrade the current cloud DB; compatibility must be verified on a restored copy before production push.
