# APEX GEN2 0244 — DigitalOcean update

This package is the **complete APEX GEN2 application**, prepared from the uploaded
`APEX_0244_Complete(1).zip`. Nothing has been deployed or pushed to GitHub.

## What this release contains

- The full Sierra Healthcare and Sierra Life codebase, including the new 0244
  read-only workflow tracker, collapsible module sections, side-card changes,
  and Procurement progress-card updates.
- Root `Dockerfile`, `requirements.txt`, `gunicorn.conf.py`, `run.py`, both
  workspaces and the combined `apex_runtime` package.
- All original Healthcare local/cloud and Sierra Life migration scripts and
  integrity manifests **unchanged from the input**.
- Existing bounded Excel-upload request, database connection/pool and Gunicorn
  worker timeout configuration.

## Database and migration identity

| Workspace | Database | Included migration head |
| --- | --- | --- |
| Sierra Healthcare | `defaultdb` via `DATABASE_URL` | `20261129_0240_asn_review` |
| Sierra Life | `apex_sierra_life` via `SIERRA_LIFE_DATABASE_URL` | `life_0012_stock_lifecycle` |

The release adds **no new database migrations** relative to 0241. The actual
production database version must still be audited. Do not stamp or overwrite
histories to force a match. Both workspaces have independent SQLAlchemy
sessions and Alembic histories; do not merge their databases.

## DigitalOcean configuration to preserve

Keep the existing `apex-gen2` Web Service, `apex-db-migrations` PRE_DEPLOY Job,
and `apex-gen2-db` PostgreSQL cluster. Keep existing production credentials,
SSL parameters, OAuth settings, session secrets and signed intercompany keys.
Use the existing App Platform app spec; `deploy/app.yaml.example` is a reference,
**not** a replacement for the live spec.

- Service source directory: `/` (the `APEX_GEN2` root after extraction)
- Dockerfile: `Dockerfile`; web command: `gunicorn --config gunicorn.conf.py run:app`
- Web port: `8080`; readiness: `/readyz`; liveness: `/healthz`
- `APEX_ENV=production`; `HEALTHCARE_MIGRATION_PROFILE=cloud`
- `HEALTHCARE_EXPECTED_DATABASE=defaultdb`; `LIFE_EXPECTED_DATABASE=apex_sierra_life`
- Keep `DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`
  and `APP_BASE_URL` on their existing secure settings, accessible as required
  to both the job and web service.
- Retain the earlier defaults: `DB_POOL_TIMEOUT=30`, `DB_CONNECT_TIMEOUT=15`,
  `APEX_IMPORT_UPLOAD_SECONDS=55`, `APEX_IMPORT_VALIDATE_SECONDS=55`,
  `APEX_IMPORT_CONFIRM_SECONDS=55`, `APEX_IMPORT_EXPORT_SECONDS=55`,
  `APEX_IMPORT_DB_STATEMENT_MS=20000`, and `GUNICORN_TIMEOUT=600`.
  These limits are bounded; they are not a guarantee of 55-second uploads.

## Review and release steps

1. Back up **both** PostgreSQL databases independently, verify restores in a
   separate environment, and inspect the actual migration revisions.
2. Review this source against the deployed GitHub commit, including the newly
   added workflow and module-section code.
3. From the extracted `APEX_GEN2` root, independently verify source integrity:

   ```bash
   python -m apex_runtime.migration_integrity
   python -m deploy.predeploy_gate --source-only
   ```

4. In the authorized DigitalOcean environment with correct secure variables,
   inspect the live databases without modifying them:

   ```bash
   python -m deploy.predeploy_gate --audit
   ```

5. Keep the existing PRE_DEPLOY job's **approved** run command:

   ```bash
   python -m deploy.predeploy_gate --migrate
   ```

   `APEX_AUTO_MIGRATE=true` is required for an authorized migration. If both
   databases already have the packaged heads, it should apply no migrations.
   Migration behavior must be rehearsed on restored databases before a
   production release; do not change the job merely because a new ZIP exists.
6. Extract the ZIP. Place the **contents** of `APEX_GEN2` at the repository
   root, review the Git diff, then push the approved release to GitHub `main`.
   Do not replace `.git`, upload local secrets or commit data dumps.
7. Check the migration job, `/readyz`, both workspaces and the 0244 workflow/UI
   updates, including row-level permission scopes and Procurement card data.

## Verification boundary

The ZIP packaging checks are offline checks. They do **not** establish that a
Docker build, live PostgreSQL migration, browser workflow, or concurrent booking
has passed. Test those in a restored/staging environment before deployment.

No live database, GitHub repository or DigitalOcean App Platform configuration
was changed during creation of this package.
