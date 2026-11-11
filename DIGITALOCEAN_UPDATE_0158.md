# APEX GEN2 0158 — DigitalOcean deployment update

## Scope and compatibility

This archive is **one complete source ZIP** containing the root WSGI application, **Sierra Healthcare** and **Sierra Life**, their independent database migration histories, assets, Python/Flask services, Dockerfile, and the existing DigitalOcean pre-deploy job support. It incorporates the **0158 Preview Safe Update** changes without replacing or resetting the production databases.

0158 introduces right-side-only record preview loading for supported Aurora queues and native Sales/Invoice split lists, adds scoped loading assets and preview templates, and introduces a **local-only** backup-first updater. The global Aurora shell and original record-detail navigation remain in place. Existing 0157 features are retained.

**No new database migration in 0158.** Healthcare's existing cloud migration head is `20261111_0157_po_notices`; Sierra Life's head is `life_0009_central_scope`. Source migration integrity remains unchanged, and the complete histories must be kept in Git. The pre-deploy migration job should find no pending changes if production was successfully upgraded to 0157. Confirm this rather than assuming it.

## Keep your existing components

Do not create another DigitalOcean application, database, worker, or migration job for this update. Retain:

- Web service: `apex-gen2` (existing Dockerfile from repository root)
- Before-every-deploy job: `apex-db-migrations` with `python -m deploy.predeploy_gate --migrate`; set `APEX_AUTO_MIGRATE=true` **only on the job** when authorized
- Managed PostgreSQL: existing two distinct databases, Healthcare `DATABASE_URL` and Life `SIERRA_LIFE_DATABASE_URL`
- Existing OAuth/email, token encryption, application signing/session keys, Spaces and other established environment settings

Required production configuration includes `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true`, `APP_BASE_URL` set to the exact deployed HTTPS origin, and the audited real database names in `HEALTHCARE_EXPECTED_DATABASE` and `LIFE_EXPECTED_DATABASE`. Do not replace production `SECRET_KEY` or `INTERCOMPANY_SIGNING_KEY` with example placeholders or regenerate keys as part of this update. Never copy a local `.env` into GitHub.

## Publish the complete package

1. Take independent current backups of both production databases before deploying changes. Keep `.dump` files outside the repository. Because this release changes runtime query/preview behavior but no schema revision, a database schema migration is not expected, but data backup is still recommended.
2. Extract this ZIP into a new folder. Open the `APEX_GEN2` folder: it contains `run.py`, `requirements.txt`, `Dockerfile`, `gunicorn.conf.py`, `apex_runtime`, `SIERRA_HEALTHCARE` and `SIERRA_LIFE`.
3. Compare against the latest synced GitHub checkout and place the complete source into the repository root (do not put a new nested `APEX_GEN2/` folder inside the repository). Preserve `.git` and avoid mixing migration files from other source versions. Review `git status` and the full diff before committing; retain all migration files, including historical ones. On two development PCs, pull before creating changes.
4. Push only when you approve deployment. GitHub `main` is connected to DigitalOcean automatic deployment. This ZIP has not been pushed or deployed by the assistant.
5. The existing Dockerfile builds the application and runs a **source-only** migration integrity check. The existing `apex-db-migrations` job runs ahead of the web service. The web service command remains:

```sh
gunicorn --config gunicorn.conf.py run:app
```

6. Observe build logs, `apex-db-migrations` deploy logs and web-service logs. Both databases must be ready before the service can start. Use `/readyz` as readiness/health check and `/healthz` for process liveness.

## Safe read-only checks

On a console that has the **correct production environment**, after source deployment:

```sh
python -m deploy.predeploy_gate --audit
python -m deploy.predeploy_gate --check
```

Both should report correct distinct database identities, correct migration heads and `schema_ready: true`. The audit is read-only; `--check` is also read-only. Do not execute a migration operation merely to clear an error, and do not stamp, reset, downgrade or manually recreate an existing database table.

## Smoke-test after deployment

- Login/logout and active session behavior (retained 0157)
- Healthcare and Sierra Life workspace switching, permissions and Factory access
- Left-side record selection in Sales Orders and both Invoice lists: selected preview changes without refreshing the left queue/search/filter/pagination/scroll state
- Fast row switching and Retry after preview fetch failures; normal Full Details/Edit/Approve workflows still navigate correctly
- Aurora list/detail screens and existing item/stock/financial calculations
- PO notifications and other retained 0157 functions

Do not assume preview behavior was tested live solely because the source passed syntax and unit checks.

## Verification status of this ZIP

- Compared the complete uploaded 0158 source against the prior 0157 DigitalOcean package; all 0157 files remain, except none deliberately removed by the 0158 author.
- All existing Dockerfile, Gunicorn, source migration runner and production configuration files are unchanged from 0157.
- Offline validation in this session: 1,248 Python files compiled; 376 Jinja/HTML templates parsed; 247 JavaScript files passed Node syntax checks; 432 migration-integrity entries verified; 36 0158 offline updater/preview-query unit tests passed using mocks.
- Packaged ZIP excludes development-only `tests158/`, `IMPLEMENTATION_REPORT_0158.md` and `RELEASE_MANIFEST_0158.json`, as the previous 0157 DigitalOcean distribution excluded development tests/release reports. No runtime files or migration files have been removed.
- **Not performed:** real DigitalOcean deployment, actual live database reads/writes, full Flask/PostgreSQL integration tests, independent browser session testing, or migrations against production. Production safety and performance remain subject to verification in your environment.

For the initial two-database architecture and pre-deploy setup, consult the retained `DIGITALOCEAN_DEPLOY.md`; for local Windows updating, consult `START_HERE_0158.md`. The new `APEX_UPDATE.bat` / `tools/update_apex.py` is local-only and does **not** replace the DigitalOcean job.
