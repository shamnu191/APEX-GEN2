# APEX GEN2 0193 — DigitalOcean-ready complete release

This is a **complete** APEX GEN2 application, not a patch. Deploy the contents of
`APEX_GEN2/` at the GitHub repository root; keep all application, migration and
static files together. No change to the live managed PostgreSQL component, new
App Platform component, new database, or new secrets is required for this release.

## Release difference: corrected pending Healthcare 0192 migration

Version 0193 repairs the existing Healthcare migration
`20261118_0192_warehouse_rejection`; it does **not** introduce a new Alembic
revision ID. Both the `local` and `cloud` Healthcare migration trees carry the
same repair. The migration now widens `public.alembic_version.version_num` from
Alembic's default `VARCHAR(32)` to `VARCHAR(64)` when necessary **inside the
reviewed migration transaction**, before Alembic records its 33-character head.
It retains the existing three Warehouse rejection fields, foreign key and
constraint. The revision and its parents are unchanged. The migration integrity
manifests have the matching updated hashes.

The earlier reported local `project_two` database was at Healthcare revision
`20261118_0190_factory_terms`, with one 0192 migration pending; Sierra Life
was already at `life_0011_proposal_terms`. Those are **historical local reports**,
not proof of the current DigitalOcean database state. Always check production
separately before deploying.

## Migration heads shipped with this package

| Workspace | Production profile / revision table | Shipped head |
| --- | --- | --- |
| Sierra Healthcare | `HEALTHCARE_MIGRATION_PROFILE=cloud`, `public.alembic_version` | `20261118_0192_warehouse_rejection` |
| Sierra Life | independent Life history, `public.alembic_version_life` | `life_0011_proposal_terms` |

The original separate local Healthcare history is also retained, for local
use only. Do not switch production from `cloud` to `local`.

## Keep your existing DigitalOcean components

- **Web Service:** `apex-gen2` — `gunicorn --config gunicorn.conf.py run:app`
- **Before every deploy job:** `apex-db-migrations` —
  `python -m deploy.predeploy_gate --migrate`; `APEX_AUTO_MIGRATE=true` must be
  scoped to this job only **when the production migration is authorized**
- **Managed PostgreSQL:** `apex-gen2-db` — existing separate Healthcare and
  Sierra Life business databases; no reset or re-creation

The example spec at `deploy/app.yaml.example` is **not** the live app spec.
Do not replace your existing App Platform spec with that example.

Dockerfile and source directory are both at the application root. The web
service listens on port `8080`, readiness is `/readyz`, and liveness is
`/healthz`. The two workspace apps have distinct session cookies and database
connections.

## Keep the existing production settings

The web service and migration job must receive the existing `DATABASE_URL`
(Healthcare), `SIERRA_LIFE_DATABASE_URL` (Life),
`HEALTHCARE_EXPECTED_DATABASE`, `LIFE_EXPECTED_DATABASE`,
`APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`,
`APEX_TRUST_PROXY=true`, `APP_BASE_URL` (public HTTPS origin), `SECRET_KEY`,
and `INTERCOMPANY_SIGNING_KEY`. Preserve Life/federation keys, OAuth, email,
Spaces and other settings already configured; never commit real secrets.
Do not add `APEX_AUTO_MIGRATE=true` at the app or web-service level.

## Safe release procedure

1. Verify backups of **both** production databases and preserve the existing
   working deployment. Coordinate a maintenance window for schema-changing
   releases. Test on a restored copy when possible.
2. Review the complete extracted tree and Git diff before pushing to production
   `main`. Do not mix old Alembic files from another ZIP into this tree.
3. From a trusted environment with the exact production configuration, run
   these **read-only** commands before permitting a migration:

   ```bash
   python tools/production_audit.py
   python -m deploy.predeploy_gate --audit
   ```

   Check the actual database names, distinct identities, revisions, pending
   migrations and schema contracts. No errors or incompatible older revisions
   should be present.
4. Only after the reviewed backup and migration approval, push to `main` and
   allow your existing authorized `PRE_DEPLOY` job to upgrade any pending
   database(s), followed by the Gunicorn read-only startup check. The job does
   not automatically repair unexpected schema problems and does not downgrade
   either database. For a migration already at head, it should do nothing.
5. In the completed deployment logs verify the successful migration-job result
   and web service readiness. To verify separately, use:

   ```bash
   python -m deploy.predeploy_gate --check
   ```

   Both databases should report `schema_ready: true`, with the expected heads.
   Check the existing user login, workspace switching, PO / Factory / Warehouse
   rejection screens, inventory, reports, PDFs, and notifications.

**Important:** A successfully committed migration is **not automatically rolled
back** by an App Platform code rollback. If a job fails, stop, capture the
first `STOP` / database error, and inspect both revisions before retrying.
Never stamp, reset, downgrade or restore automatically to bypass a failure.

## Verification scope for the packaged ZIP

Offline validation checks Python syntax, Jinja parsing, JavaScript syntax,
Alembic migration source integrity, and ZIP completeness. The shipped 0193
migration also has an offline regression suite for the long revision ID.
This package does **not** claim a successful Docker build, an upgrade against
an actual production backup, or a deployed production application.

For the full existing DigitalOcean architecture and optional Spaces settings,
see `DIGITALOCEAN_DEPLOY.md`. For the detailed local 0192 migration fix, see
`START_HERE_0193.md`.
