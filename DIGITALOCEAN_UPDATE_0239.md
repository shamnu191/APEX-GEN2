# APEX GEN2 0239 — DigitalOcean update guide

**Scope:** Production packaging of the complete user-supplied APEX 0239 source. This archive is **not deployed**. Preserve the existing `apex-gen2` web service, `apex-db-migrations` PRE_DEPLOY job and `apex-gen2-db` PostgreSQL cluster. No database, app, service or job should be recreated.

## What's new since the 0233 production package

- The complete source now includes the updated Sales PO historical invoiced/delivered quantity handling and 38-column Excel template.
- ASN overdue maintenance and the Healthcare ASN index migration (`20261128_0235_asn_due_index`).
- Sales PO historical delivery/invoice overlap migration (`20261129_0239_po_quantity`) with default zero and nonnegative bounds. It does not overwrite historical values.
- Latest requested date handling (`DD-MM-YYYY` / `DD-MM-YY`) and compact, customizable side cards from the uploaded source.
- **No new Sierra Life database migration.** All application code and migration scripts supplied in the original 0239 ZIP have been preserved as supplied.

## Migration heads

| Database | Migration profile | Target source head |
| --- | --- | --- |
| Sierra Healthcare (`defaultdb`) on DigitalOcean | `HEALTHCARE_MIGRATION_PROFILE=cloud` | `20261129_0239_po_quantity` |
| Sierra Healthcare local development | `HEALTHCARE_MIGRATION_PROFILE=local` | `20261129_0239_po_quantity` |
| Sierra Life (`apex_sierra_life`) | separate Life history | `life_0012_stock_lifecycle` |

**Before changing `main`:** Use the existing credentials to run `python tools/production_audit.py` in an authorized, read-only environment and confirm the real database names, current revisions and ownership identities. Back up **both** live PostgreSQL databases separately and rehearse pending migrations on restored, isolated copies. Never stamp, clear or merge migration histories. The 0239 target cannot be assumed to be the live database's current revision merely because it's in this ZIP.

## Existing DigitalOcean settings to retain

- Web service `apex-gen2`: source directory `/`, root `Dockerfile`, port `8080`, run command `gunicorn --config gunicorn.conf.py run:app`.
- Pre-deploy job `apex-db-migrations`: same code revision and Dockerfile, `PRE_DEPLOY` kind, run command **`python -m deploy.predeploy_gate --migrate`** after the migration rehearsal is approved; job environment `APEX_AUTO_MIGRATE=true`. Do not move write-capable migration commands to the web service.
- Existing managed PostgreSQL cluster and connection URLs: `DATABASE_URL` for Healthcare and `SIERRA_LIFE_DATABASE_URL` for Life. Preserve their **different** databases and SSL requirements.
- `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true`, `HEALTHCARE_EXPECTED_DATABASE=defaultdb`, `LIFE_EXPECTED_DATABASE=apex_sierra_life`, and existing signed-integration/secret/session/mail/OAuth/storage settings. Do not rotate secrets during a source update.
- Existing bounded timeouts: `DB_POOL_TIMEOUT=30` seconds, `DB_CONNECT_TIMEOUT=15` seconds, `APEX_IMPORT_UPLOAD_SECONDS=55`, `APEX_IMPORT_VALIDATE_SECONDS=55`, `APEX_IMPORT_CONFIRM_SECONDS=55`, `APEX_IMPORT_EXPORT_SECONDS=55`, `APEX_IMPORT_DB_STATEMENT_MS=20000`, `GUNICORN_TIMEOUT=600`.
- Existing capacity defaults: `GUNICORN_WORKERS=1`, `GUNICORN_THREADS=4`, `DB_POOL_SIZE=2`, `DB_MAX_OVERFLOW=1`, unless separately reviewed for live use.

The `deploy/app.yaml.example` file is **reference-only** and intentionally defaults to a read-only job (`--check`, `APEX_AUTO_MIGRATE=false`) until an upgrade is approved. **Do not replace your actual App Platform specification with it.** Retain the working `--migrate` job configuration already set on production after backups and rehearsal.

## Release process

1. Extract the ZIP. Place the contents **inside** `APEX_GEN2/` at your GitHub checkout root, so `Dockerfile`, `run.py`, `requirements.txt`, `apex_runtime/` and both `SIERRA_*` directories are at the repo root. Do **not** put an extra `APEX_GEN2/` level inside the repository.
2. Review the entire Git diff, preserving repository metadata and encrypted environment values separately. Confirm the 0235 and 0239 migrations are present in `SIERRA_HEALTHCARE/migrations_cloud/versions/` and that the existing `SIERRA_LIFE/migrations_life/` is unchanged.
3. Run your authorized production database audit and restored-database migration rehearsal, then obtain release approval.
4. Commit and push the reviewed source to `main` through your existing release process. DigitalOcean's existing pre-deploy job applies *pending* migrations before the new web version starts, if it is configured as above.
5. Verify `/healthz` and `/readyz`, both workspace sign-ins and data isolation, Sales PO quantities and Excel import/export, historical correction audit, ASN due-date maintenance, and stock/booking correctness before resuming normal operations.

## Checks and limitations

The supplied source's migration manifests verify **503** files and graph to one head per retained history. Packaging syntax checks covered Python, Jinja and JavaScript. The uploaded business code and migrations were not modified. This package was **not** Docker-built or run against live/restored PostgreSQL because the required production container and databases were unavailable in the packaging environment. Database-backed correction, ASN background-worker, and concurrency tests are **still required** before a production rollout.

**No GitHub push, DigitalOcean deployment or database mutation was performed as part of packaging.**
