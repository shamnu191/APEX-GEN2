# APEX GEN2 0176 — DigitalOcean production update

**Release:** one complete APEX GEN2 application, not a partial patch. Preserve the
existing production App Platform application and its configuration.

## What changed

- Preserved the full Sierra Healthcare and Sierra Life ERP applications and the
  previous workflows, including the 0155–0158 features.
- 0176 makes the Modern Modules ribbon match the ERP header size in **both**
  workspaces, while retaining the existing position, popup, tooltip and theme.
- No **0176 ribbon-specific** migration is required. The complete 0176 source
  also includes the **Healthcare-only** `20261111_0159_auto_allocation` forward
  migration added since the earlier 0158 production package. Its dependency is
  `20261111_0157_po_notices`. Whether it remains pending depends on the actual
  production database revision. No new Sierra Life migrations are included.
- Preserved the existing source migration manifests; all historical migration
  scripts in this archive match the source package and were not rewritten.

## Existing DigitalOcean components: keep all three

1. Web service `apex-gen2`: use root `Dockerfile`, with `gunicorn --config gunicorn.conf.py run:app`.
2. Job `apex-db-migrations`: `PRE_DEPLOY` / Before every deploy, with
   `python -m deploy.predeploy_gate --migrate` and `APEX_AUTO_MIGRATE=true`
   **on the job only**, once production backups and the proposed database
   upgrade are approved. The web service performs **read-only** startup checks.
3. Managed PostgreSQL: continue using separate Healthcare (`defaultdb`) and
   Sierra Life (`apex_sierra_life`) databases, through their current secret URLs.

Do not add another service, database, or migration job. Do not change established
secrets, instance keys, stored data, email settings, login configuration or
OAuth redirects just to deploy this update.

## Environment variables: retain their existing values

- `APEX_ENV=production` and `HEALTHCARE_MIGRATION_PROFILE=cloud` (critical).
- `DATABASE_URL` = current Healthcare database; `SIERRA_LIFE_DATABASE_URL` =
  separate Sierra Life database. They must never be the same target.
- `HEALTHCARE_EXPECTED_DATABASE=defaultdb` and
  `LIFE_EXPECTED_DATABASE=apex_sierra_life`, **only if these remain the true
  names returned by a read-only audit**.
- `APEX_TRUST_PROXY=true`, established HTTPS `APP_BASE_URL`, existing
  `SECRET_KEY` and `INTERCOMPANY_SIGNING_KEY`.
- Preserve all current optional storage, mail, OAuth and integration variables.

Both service and pre-deploy job must receive the correct environment variables.

## Update procedure

1. Take and verify a current **separate backup** of each production database.
   Preserve the last working Git commit/ZIP for reference. Do not include
   `.env`, PostgreSQL dumps, local images or secrets in this archive.
2. Extract this ZIP to a clean folder. Copy **contents inside `APEX_GEN2/`**
   into the Git repository root containing `run.py`, `Dockerfile`, and
   `SIERRA_HEALTHCARE/` and `SIERRA_LIFE/`. Do not nest the application one
   level deeper in the Git repository. Review changes and keep the existing
   Git repository metadata. Do not mix migrations from other packages.
3. From your authorized deployment environment, run read-only checks:

   ```bash
   python -m deploy.predeploy_gate --source-only
   python -m deploy.predeploy_gate --audit
   ```

4. Examine which migrations are pending. The expected **source** heads are:
   Healthcare cloud `20261111_0159_auto_allocation`; Sierra Life
   `life_0009_central_scope`. A source head is not proof that production is
   already at that revision. If production is behind, perform the migration
   through the existing authorized `PRE_DEPLOY` job after reviewing and
   backing up production. Never stamp/reset/drop schemas to clear an error.
5. Commit the **complete** updated source and push to the intended deployment
   branch only when you authorize release. App Platform builds the Dockerfile,
   runs the migration job, then starts the web service.
6. Inspect job and web logs and run `python -m deploy.predeploy_gate --check`
   after deployment. Verify both workspaces open and try the new ribbon at
   Left, Center and Right positions; confirm normal ERP activity, permissions,
   export, notification and Factory workflows.

## Offline package verification and limits

This distribution was checked **without touching production**: 1,262 Python
source files compiled, 385 Jinja templates parsed, 259 JavaScript files passed
syntax checks, and the 434-file migration manifest plus all five migration
graphs were verified. The root Docker, Gunicorn and database routing code was
retained from the previous DigitalOcean-ready release. No authenticated ERP or
PostgreSQL integration tests were run against your live databases; this is
not proof of an error-free production migration. Docker image building could
not be run in the packaging environment.

For the original two-database transition rationale, read
`DIGITALOCEAN_DEPLOY.md` and the retained `START_HERE_0153.md`.
