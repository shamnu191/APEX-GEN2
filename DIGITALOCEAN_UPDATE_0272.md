# APEX GEN2 0272 — DigitalOcean release update

This is the complete 0272 application. Extract `APEX_GEN2` into a clean staging folder and use its contents as the Git repository root. Keep the current production app and both PostgreSQL databases; this package does not deploy anything.

## What changed

- Operations → Request Report: read-only source-backed Delivery Request, ASN and direct-customer delivery history, original requester, assigned Sales representative and Transfer Out confirmer, with filtering and export.
- ASN details distinguish original creator and recorded original Excel uploader.
- Invoice Excel Upload requires explicit Historical Invoices (Old) or New Invoices classification, separate from opening-balance financial reconciliation; existing invoice classifications are protected.
- No new migrations relative to 0271. Both the original business code and every migration file are retained unchanged.

## Retain existing deployment configuration

One application, one login, two independent workspaces, two separate centralized PostgreSQL business databases. Healthcare uses `DATABASE_URL` → `defaultdb`; Life uses `SIERRA_LIFE_DATABASE_URL` → `apex_sierra_life`. Retain independent Alembic histories, BIGINT identities and signed intercompany transport.

- Web service: `apex-gen2`, root Dockerfile, source `/`, port 8080, `gunicorn --config gunicorn.conf.py run:app`.
- Job: `apex-db-migrations`, same GitHub repository and exact commit as the web service, root Dockerfile, PRE_DEPLOY (Before every deploy). For the existing authorized migration workflow keep `python -m deploy.predeploy_gate --migrate` and job-only `APEX_AUTO_MIGRATE=true`.
- Existing PostgreSQL cluster: `apex-gen2-db`; preserve both existing databases and credentials.
- Preserve `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true`, existing HTTPS `APP_BASE_URL`, `HEALTHCARE_EXPECTED_DATABASE=defaultdb`, `LIFE_EXPECTED_DATABASE=apex_sierra_life`, existing secrets, email, OAuth, storage and signing configuration.
- Preserve `/readyz` readiness and `/healthz` liveness, existing instance sizing and live deployment triggers.
- `deploy/app.yaml.example` is a reference, not a replacement app spec. Its check-only job and disabled auto-deploy defaults are deliberate; do not overwrite the existing authorized job configuration with those example values.
- Timeout defaults retained: pool wait 30 s, connection establishment 15 s, Sales PO Excel import phases 55 s, import SQL statement budget 20 s, Gunicorn worker timeout 600 s. No new timeout increases.

## Migration heads and deployment

| Profile | Head |
|---|---|
| Healthcare cloud | `20261205_0270_booked_staging` |
| Healthcare local | `20261205_0270_booked_staging` |
| Sierra Life | `life_0013_notice_state` |

1. Back up both databases and preserve the existing app spec and secrets. Rehearse any pending migrations on restored copies.
2. Review the complete source, including both migration manifests and all historical migration files. Do not remove migration files or alter the migration version in PostgreSQL. Use the same reviewed Git commit for the job and service.
3. Push the reviewed release to `main` when authorized; build/deploy through the existing App Platform app. If the database is already at the 0271 heads, there are no new schema revisions to apply. The existing pre-deploy job still checks schemas and reconciles pending notification state. The 0255 combined-app signed-transport reconciliation fix and sanitized STOP diagnostics are preserved.
4. Review the migration job logs and web startup logs, check readiness, sign in to both workspaces, and exercise Request Report, Invoice Excel Upload, ASN details, and Delivery Schedule on a restored/staging database before relying on them in production.

## Availability during deployment

0272 retains the strict exact-head schema readiness and request gates. Because 0272 and 0271 have identical heads, a fully migrated 0271 runtime should not be blocked by a new schema head on this update. If older pending migrations are applied, the old runtime may reject the changed head and return HTTP 503 until the new runtime is ready. Resource pressure, startup delays and health check failures can also cause temporary unavailability. This package is not a zero-downtime implementation or guarantee. Do not bypass schema safety, change database identity, or manually stamp revisions. If a deployment fails, inspect the job's sanitized STOP line and verify database state before retrying or rolling back; an older app rollback does not reverse committed database migrations.

## Offline validation performed during packaging

- Original archive: 2,775 files; no development test suites, caches or embedded secrets/dumps identified by filename inspection.
- All 1,574 Python files compile; all 471 HTML/Jinja templates parse with standard extensions; all 320 JavaScript files pass `node --check`.
- All 544 migration manifest entries verified with the shipped validator; all five retained history graphs valid. Alembic independently resolves the active Healthcare local (179 revisions), Healthcare cloud (180 revisions) and Life (13 revisions) heads.
- Example YAML parsed and deployment values checked; earlier notification-reconciliation implementation and timeout code unchanged relative to 0271.
- Full pre-deploy `--source-only` could not complete in the packaging environment due to missing Python dependencies. Docker image build, live PostgreSQL migration and end-to-end application tests have not been performed. The Dockerfile retains its dependency installation and source gate; production deployment is not certified by these offline checks.

See `DIGITALOCEAN_DEPLOY.md` for the full retained configuration and operational instructions. Nothing was pushed to GitHub or changed in either database.
