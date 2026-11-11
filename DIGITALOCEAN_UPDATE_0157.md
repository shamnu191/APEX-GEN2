# APEX GEN2 0157 — DigitalOcean deployment update

## Summary

This is a **complete APEX GEN2 0157 application**, not a patch. It retains both
independent workspace apps, all application modules, templates, static assets,
PostgreSQL migration histories, Docker configuration, Gunicorn runtime, and the
existing safety-gated `PRE_DEPLOY` migration job. It is meant to replace the
code in the existing GitHub checkout, not to be nested inside it.

**0157 additions:** Healthcare New Purchase Order notification group with
per-user seven-day attention, numeric PO-line ordering (preserves leading zeros),
workspace choice after sign-in, and persistent/revocable ERP sessions. The 0154,
0155, and 0156 workflows/UI changes are retained.

**New database migration:** `20261111_0157_po_notices`, a direct child of
`20261107_0151_federation`, in **both** Healthcare histories. Cloud uses
`SIERRA_HEALTHCARE/migrations_cloud` and local uses
`SIERRA_HEALTHCARE/migrations`. The Sierra Life migration head remains
`life_0009_central_scope`. Nothing is stamped, reset, downgraded, or copied
between databases by packaging this release.

## Keep the working DigitalOcean infrastructure

Reuse the existing DigitalOcean App Platform setup:

- Web service: `apex-gen2`; root source directory, root `Dockerfile`, command
  `gunicorn --config gunicorn.conf.py run:app`, port `8080`, readiness `/readyz`.
- Existing `apex-db-migrations` job: kind **Before every deploy** (`PRE_DEPLOY`),
  from the **same GitHub code revision** and root Dockerfile as the web service.
  Its reviewed migration command is
  `python -m deploy.predeploy_gate --migrate` with
  `APEX_AUTO_MIGRATE=true` **on the job only**. Production code applies no
  migration on ordinary web startup.
- Existing PostgreSQL managed cluster and separate databases: Healthcare
  `defaultdb`, Sierra Life `apex_sierra_life`.
- No new web components, databases, or migration jobs are needed for 0157.

Keep current app-level production variables, particularly:

| Key | Existing production value / action |
| --- | --- |
| `DATABASE_URL` | Existing Healthcare `defaultdb` connection, unchanged |
| `SIERRA_LIFE_DATABASE_URL` | Existing separate Life `apex_sierra_life` connection, unchanged |
| `HEALTHCARE_MIGRATION_PROFILE` | `cloud` (never switch production to `local`) |
| `APEX_ENV` | `production` |
| `HEALTHCARE_EXPECTED_DATABASE` | `defaultdb` |
| `LIFE_EXPECTED_DATABASE` | `apex_sierra_life` |
| `APEX_TRUST_PROXY` | `true` |
| `APP_BASE_URL` | Existing public HTTPS origin |
| `SECRET_KEY`, `LIFE_SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, `FEDERATION_SERVICE_KEY` | Preserve established values; do not rotate during a code update |
| Existing Microsoft OAuth, email-encryption, Spaces and TLS settings | Preserve unchanged |

**Do not paste or commit environment secrets, .env files, or database dumps.**
The 0157 login/session changes make maintaining the established keys especially
important: changing them can invalidate currently authenticated sessions.

## Release procedure

1. Take and verify **separate** backups of both live databases. Production
   migrations can commit even if a later deployment is rolled back; restoring
   a database requires a separate deliberate recovery plan.
2. Review the complete 0157 files and new migration in a Git checkout that is
   synchronized with `main`; do not merge old migration directories into it.
   The root of your repository (where `.git` lives) must contain `run.py`,
   `requirements.txt`, `Dockerfile`, `gunicorn.conf.py`, `apex_runtime/`,
   `SIERRA_HEALTHCARE/`, and `SIERRA_LIFE/`. **Extract the `APEX_GEN2` folder
   contents into the repository root**, not an `APEX_GEN2/` subfolder.
3. Before deployment, perform a read-only database audit from an appropriately
   configured runtime or authorized maintenance environment:

   ```bash
   python -m deploy.predeploy_gate --audit
   ```

   Both database targets must be correct and their current revisions recognized.
   On a 0156-current production database, expect exactly **one pending Healthcare
   migration** and **zero pending Life migrations**. If statuses differ, stop and
   inspect; do not assume revisions or change migration metadata manually.
4. Rehearse the new schema migration on **restored copies** of both production
   databases when possible. The supplied source's tests used synthetic data;
   no live production migration was executed during this packaging.
5. After approval, commit/push the complete release to the GitHub branch which
   triggers DigitalOcean. The existing `PRE_DEPLOY` job will review both
   database targets before writing; only the pending Healthcare migration
   should apply if production is already at 0156 head. Watch **Job → Deploy
   Logs** for errors and stop on any `STOP` condition.
6. After deployment check both databases and readiness:

   ```bash
   python -m deploy.predeploy_gate --check
   ```

   Both workspace statuses must show `schema_ready: true`, with Healthcare
   head `20261111_0157_po_notices` and Life head `life_0009_central_scope`.
   Then verify `/readyz` returns 200 and both workspaces open.
7. Browser acceptance: create an authorized new Healthcare PO and verify the
   scoped New PO group/list/view/acknowledgement; verify ascending numeric PO
   line labels, workspace choice after sign-in, login across browser restarts,
   sign-out credential revocation, and existing Factory dispatch/receiving.

## Archive contents and verification

This production ZIP intentionally excludes development-only test suites,
regression fixtures, source-package test result reports, and the original
2239-file development manifest. Those remain in the original uploaded 0157
source ZIP. Docker's `.dockerignore` also excludes those paths from web images.
No application runtime module or baseline 0156 application file is omitted.

During packaging, the **original complete 0157 source** passed: source-package
SHA-256 manifest verification (2238 content entries), 1,288 Python file syntax
checks, 370 Jinja template parsing checks, 245 JavaScript syntax checks, and
432 migration integrity entries. All 430 migration-integrity entries inherited
from 0156 remained byte-identical. The clean output ZIP is integrity-tested
separately after creation. These are **offline checks**, not an independent
live DigitalOcean application/database or browser test.

See `START_HERE_0157.md` for functionality and the local migration workflow.
`DIGITALOCEAN_DEPLOY.md` remains the existing full infrastructure reference;
`DIGITALOCEAN_UPDATE_0156.md` describes the previous release. This 0157 update
note takes precedence for the new Healthcare revision and is not an instruction
to create a second deployment job or to overwrite the current DigitalOcean app
spec.
