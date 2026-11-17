# APEX GEN2 0188 — DigitalOcean incremental deployment

**One complete application ZIP** containing the entire Sierra Healthcare and Sierra Life codebases, existing Aurora shell, static assets, all migration histories, Docker configuration and deployment utilities. No partial patch, no new service, and no new managed database required.

## Release overview

- 0188: Procurement reports and Excel exports, including Order Request exports and the existing PDF supplement workflow. Keep canonical ordered, ready, dispatched, in-transit, received and other quantity definitions unchanged.
- All 0186–0187 features retained: PO header/line comments, included comments in applicable reports; whole-PO and selected Sales PO-line Auto Allocation exclusions, with audited removal/restoration.
- The 0188 reporting change **adds no new migration** relative to 0187.
- Compared with APEX 0185, this complete package **contains two additional Healthcare migrations**, required only if not already applied: `20261115_0186_po_comments` and `20261115_0187_exclusion_lines`.
- Sierra Life migration head remains `life_0009_central_scope`. No new Life schema migrations.

## Components: preserve your already working DigitalOcean setup

| Existing component | Role | Keep |
| --- | --- | --- |
| `apex-gen2` | Web service running the one combined application | `gunicorn --config gunicorn.conf.py run:app` |
| `apex-db-migrations` | `PRE_DEPLOY` job | `python -m deploy.predeploy_gate --migrate`, with `APEX_AUTO_MIGRATE=true` **at job scope only**, if already authorized |
| `apex-gen2-db` | Managed PostgreSQL hosting separate business databases | Do not recreate, reset or rename either database |

In App Platform, deploy from the **root** of this source (`APEX_GEN2` contents), not `SIERRA_HEALTHCARE` or `SIERRA_LIFE`. Keep your existing GitHub `main` auto-deploy configuration, Dockerfile build strategy, instance sizing, health check `/readyz` (liveness `/healthz`), HTTP port 8080, and all secrets/settings unchanged. The file `deploy/app.yaml.example` is reference-only; **do not upload it over the live app specification**.

## Required existing environment settings

- `DATABASE_URL` — Sierra Healthcare database (previously verified `defaultdb`).
- `SIERRA_LIFE_DATABASE_URL` — separate Sierra Life database (previously verified `apex_sierra_life`).
- `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_ENV=production`, `APEX_TRUST_PROXY=true`.
- `HEALTHCARE_EXPECTED_DATABASE` and `LIFE_EXPECTED_DATABASE` — actual database names from the current production audit. Do not assume historical names if connections have changed.
- Preserve established `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, `LIFE_SECRET_KEY`, `FEDERATION_SERVICE_KEY`, `APP_BASE_URL`, OAuth/email, session-encryption, and Spaces settings. Do not regenerate existing signing keys.
- `APEX_AUTO_MIGRATE=true` should remain scoped to the already authorized migration job, not the web service.

## Safe production update steps

1. **Verify recent successful backups of both PostgreSQL databases**, not just Healthcare. Review a restore plan before any schema-changing release.
2. Extract this archive into a **new folder**. The repository root must contain `run.py`, `Dockerfile`, `requirements.txt`, `gunicorn.conf.py`, `apex_runtime`, `SIERRA_HEALTHCARE`, `SIERRA_LIFE` and `deploy`.
3. Use your synchronized Git checkout. Review all changed files and add/remove the complete package contents as one coherent update. Do not mix old migrations, copy an `.env`, replace production database URLs, or delete applied migrations.
4. Run the read-only local source integrity check, without contacting DigitalOcean:

   ```bash
   python -m apex_runtime.migration_integrity
   ```

5. Before a schema-changing deployment, use the appropriate **read-only database audit** against the intended targets:

   ```bash
   python -m deploy.predeploy_gate --audit
   ```

   Verify Healthcare cloud head `20261115_0187_exclusion_lines` and Life head `life_0009_central_scope`. The number of pending migrations depends on the *actual* deployed revision; it may be zero if 0186/0187 are already applied. Wrong database identity, unknown revision or schema incompatibility must stop the release.
6. Only once reviewed, commit and push the complete release to GitHub `main`. DigitalOcean should build the same revision for both web service and pre-deploy job. The job applies authorized forward migrations **before** Gunicorn checks both schemas and starts.
7. Inspect the `apex-db-migrations` **Deploy logs**, then web-service logs; check `/readyz` and log in to both workspaces. The read-only final check is:

   ```bash
   python -m deploy.predeploy_gate --check
   ```

8. Smoke-test Procurement PO and line comments and PDFs/Excel reports, distinct Ready to Ship rows, Auto Allocation exclusions (PO and selected lines), and restored non-excluded line eligibility. Test a relevant Order Request export and both Healthcare/Sierra Life access.

**Never use `flask db stamp`, database resets, manual table creation or a copied revision hash to bypass a migration stop.** A PRE_DEPLOY failure blocks the new deployment; successful database migrations are not automatically reversed by App Platform rollback, and the two independent databases are not a single transaction.

## What was verified for this package

Offline code/package checks: Python compilation, Jinja template parsing, JavaScript syntax, migration file hashes and dependency graphs, complete ZIP integrity and unchanged business/migration files from the submitted 0188 source. These **do not replace** Docker installation verification, a restored-production migration rehearsal, live database checks, or browser/workflow integration tests in your DigitalOcean environment. No deployment, GitHub push or database write is performed by preparing this ZIP.

For the historical two-database design, detailed configuration rules and the Factory transition, see `DIGITALOCEAN_DEPLOY.md`. For 0188's local updater and report behavior see `START_HERE_0188.md`.
