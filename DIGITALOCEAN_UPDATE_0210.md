# APEX GEN2 0210 — DigitalOcean deployment update

This is the **full application**, with both Sierra Healthcare and Sierra Life. It was prepared from the supplied `APEX_0210(1).zip`. The existing APEX Aurora shell, Supplier Confirmation fixes, Factory functionality, APIs, templates, assets, and entire migration trees are retained. No GitHub push or production deployment was performed.

## What changed in 0210

- Supplier confirmation is line-by-line; the same PO can stay in Pending while unanswered lines remain, without treating confirmed sibling lines as unanswered.
- Open Orders presents the finally accepted, operationally eligible lines, including correct partial response/cancellation/dispatch availability.
- Confirmation Diagnostic offers read-only historical evidence. No reconciliation or repair is performed on startup.
- This **0210 release introduces no new database migration**. Healthcare cloud/local head: `20261122_0209_facility_name`. Sierra Life head: `life_0011_proposal_terms`.

## Existing DigitalOcean setup — keep unchanged

- App: `apex-gen2-sierra`, GitHub repository `shamnu191/APEX-GEN2`, production branch `main`.
- Web Service: `apex-gen2` using the repository root and root `Dockerfile`.
- PRE_DEPLOY Job: `apex-db-migrations`, **Before every deploy**, using the same repository revision and root Dockerfile.
- Managed PostgreSQL: `apex-gen2-db`, containing independent Healthcare (`defaultdb`) and Sierra Life (`apex_sierra_life`) databases. Do not merge them.
- Web command: `gunicorn --config gunicorn.conf.py run:app` (HTTP port `8080`, readiness `/readyz`, liveness `/healthz`).
- Job command: `python -m deploy.predeploy_gate --migrate` with job-only `APEX_AUTO_MIGRATE=true`, if you have approved this existing automatic migration policy. If it is not approved, keep the job read-only with `--audit` and disabled auto-migrate. **Never enable an unreviewed migration to bypass a check.**

Keep the existing app-level encrypted `DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, email/OAuth encryption and Spaces settings. Do not rotate keys during a source update. Preserve `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true`, the HTTPS `APP_BASE_URL`, and `HEALTHCARE_EXPECTED_DATABASE=defaultdb`, `LIFE_EXPECTED_DATABASE=apex_sierra_life` if these match the independently verified database names. Ensure web and job can read the same protected database settings.

## Release procedure

1. Take and verify independent backups of both databases. Before any schema-changing deployment, review `python -m deploy.predeploy_gate --audit` on the current release and check the applied revisions and pending migrations against this package. **0210 adds none**, but intermediate migrations can still be pending if earlier releases were skipped.
2. Extract this ZIP to a **new clean folder**. Copy the **contents inside `APEX_GEN2/`**, not the outer folder, into a synchronized Git checkout. Preserve `.git`, private `.env` and secrets outside the package. Review the Git diff, especially migration files if your live repo skipped releases.
3. Commit/push the approved full release to the configured `main` branch; the existing App Platform auto-deploy builds with the root Dockerfile. Do not add a second web service, job, or database.
4. Check the `apex-db-migrations` job log for a completed read-only verification/approved migration, then the `apex-gen2` startup logs and `/readyz`. If both database heads are already current, the job should be a no-op.
5. Verify login, Healthcare and Life workspace switch, Pending/Open supplier confirmation A → C → B without losing responses, partial queues, Excel/PDFs, Factory approval/dispatch, Inventory and Delivery Requests. Compare operational quantities before and after.

**Never reset or stamp either database to bypass a failed deployment.** The database migration job does not run any administrative Inventory/Business reset operation. An ERP code rollback does not automatically reverse committed database migrations. Production compatibility cannot be certified from offline source checks alone.

## Package checks and limitations

- Migration-integrity manifest and Alembic graph verification: 480 matching files, one Healthcare cloud/local head and one independent Life head.
- Offline Python AST, Jinja syntax and JavaScript `node --check` checks passed on the supplied application source.
- The packaging process removed development test suites, generated caches, prior release manifests/reports and verification outputs, retaining all runtime code, schema files, UI assets, letterhead resources, templates and both migration histories.
- **No Docker build, live database test, production browser run or GitHub push was performed by this packaging task.** The supplied release has separate synthetic-test evidence, which is not equivalent to production verification.

Read `DIGITALOCEAN_DEPLOY.md` for the full two-database operational safeguards and initial configuration.
