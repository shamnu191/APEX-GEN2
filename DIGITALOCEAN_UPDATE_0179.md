# APEX GEN2 0179 — DigitalOcean production update

## What this complete ZIP includes

One complete ERP application under `APEX_GEN2/` with BOTH `SIERRA_HEALTHCARE/`
and `SIERRA_LIFE/`, the existing Aurora global shell and Modules ribbon, all
business modules, templates, static assets, migration histories and mandatory
root-level runtime files. It is not a partial patch. This distribution omits
obsolete previous-release deployment notes, verification reports, tests,
secrets, database dumps and generated caches.

### 0179 functional changes (Sierra Healthcare only)

- Operations → Auto Allocation: explicit native checkbox on each result row;
  header select/deselect works on current page with a partial-selection state.
- Selection persists across result pages using existing canonical IDs.
- Auto Allocate can run with empty Search, subject to existing scope, permission,
  stock and numeric percentage rules.
- Current funded result page exports exactly two worksheets: **PO Line Allocation**
  and **Batch Allocation**, based on the same read-only validated stock snapshot;
  proposed quantities are *not booked* by exporting.
- Existing Booking, ASN, stock ownership, permissions, Sierra Life and shared
  Aurora shell are preserved. No new Python dependencies are introduced.

## Existing deployment components — keep unchanged

- Web Service: `apex-gen2`; run command:
  `gunicorn --config gunicorn.conf.py run:app`
- PRE_DEPLOY job: `apex-db-migrations`; run command:
  `python -m deploy.predeploy_gate --migrate`, with `APEX_AUTO_MIGRATE=true`
  **only on that job**, if you have already approved that automated migration
  workflow and have backups. Ordinary web startup is read-only.
- Managed PostgreSQL cluster: **retain both existing business databases**.
  `DATABASE_URL` → Healthcare (`defaultdb` in the previously audited deployment);
  `SIERRA_LIFE_DATABASE_URL` → Sierra Life (`apex_sierra_life` previously audited).
- Do not recreate app components, replace DB URLs or rotate existing signing,
  OAuth, email or storage keys during this release.

## Migration versions and safety

- Healthcare cloud and local source head: `20261111_0159_auto_allocation`.
- Sierra Life source head: `life_0009_central_scope`.
- **No new Alembic revision in 0179** relative to the 0176 DigitalOcean package.
  If deployed production is at both heads, the pre-deploy job should make no
  schema changes. This must be confirmed by live status, not assumed.
- Keep `APEX_ENV=production` and `HEALTHCARE_MIGRATION_PROFILE=cloud` for
  DigitalOcean. The source retains both distinct historical Healthcare lineages.
- Preserve `HEALTHCARE_EXPECTED_DATABASE`, `LIFE_EXPECTED_DATABASE`,
  `APEX_TRUST_PROXY=true`, the HTTPS `APP_BASE_URL`, `SECRET_KEY`,
  `INTERCOMPANY_SIGNING_KEY`, and your current optional storage/email settings.
- Never delete, stamp, reset or downgrade live migrations as a deployment fix.

## How to release using your existing DigitalOcean setup

1. Take verified separate `pg_dump` backups of **Healthcare** and **Life**, and
   synchronize the complete Git repository between office PC and home laptop.
2. Extract the **one complete** ZIP into a fresh folder. Use the CONTENTS of
   its `APEX_GEN2/` folder as the repository root. Compare/replace the complete
   application, including removing obsolete tracked development/test artifacts
   safely via Git review; do not overlay conflicting historical migrations.
3. Confirm Dockerfile, `run.py`, `apex_runtime/`, both `SIERRA_*` workspaces,
   `deploy/`, `tools/`, and both `MIGRATION_*_SHA256.json` files are present.
4. From the new source with the proper environments, a read-only check is:
   `python -m deploy.predeploy_gate --audit`. Production checks should show
   both database identities, expected revisions and no pending migrations for
   an already-current 0176/0178 production deployment.
5. Commit the complete ZIP contents. Review the diff, then deliberately push to
   the configured production `main` branch, triggering the **existing** DigitalOcean
   build and `apex-db-migrations` job. Do not add a new component.
6. Confirm the PRE_DEPLOY job, Gunicorn startup and `/readyz` are successful.
   Test login, switching between both workspaces, Auto Allocate, current-page
   checkbox selection and the two-sheet Excel export. Verify Inventory and
   Booking are unchanged. Check exports/PDFs and permissions as appropriate.

### Verification scope of this package

The clean ZIP was checked offline for archive integrity, Python syntax, Jinja
parsing, JavaScript syntax and frozen migration manifest and dependency graph
integrity. Those checks cannot prove the live PostgreSQL migrations, integration,
OpenPyXL output or application workflows will succeed in production. No GitHub
push, DigitalOcean deployment or production database access was performed.

For the full initial configuration, guards, database migration and Factory
transition history, see `DIGITALOCEAN_DEPLOY.md`. For local 0179 feature
instructions see `START_HERE_0179.md`.
