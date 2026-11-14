# APEX GEN2 0185 — Complete DigitalOcean update

## Release summary

This is the **full APEX GEN2 application**, including both Sierra Healthcare
and Sierra Life, not an incremental patch. Version 0185 retains the existing
independent PostgreSQL business databases, intercompany/Factory integration,
Aurora ERP shell, all business modules, and the new **Thin Top Bar / compact
Modern Modules launcher** presentation in both workspaces. The UI changes are
present in the top bar, launcher styling/behavior, and My Profile preview.

No database migration is added by version 0185. Compared with the clean 0179
DigitalOcean distribution, all migration files, migration hash manifests,
Docker configuration, Gunicorn configuration, database routing, and SQL code
are unchanged. Version 0185 corrects the release identifier printed by the
deployment gate, and updates these production notes only.

Current packaged migration heads:

- Sierra Healthcare (DigitalOcean): `HEALTHCARE_MIGRATION_PROFILE=cloud`,
  `20261111_0159_auto_allocation` (133 cloud migration revisions).
- Sierra Healthcare local history: `20261111_0159_auto_allocation`
  (132 local migration revisions); do **not** select this profile on DigitalOcean.
- Sierra Life: `life_0009_central_scope` (9 independent Life revisions).

## Install into the EXISTING DigitalOcean application

1. **Back up both production databases independently** before updating the code.
   Preserve existing production environment variables, session/signing keys,
   Microsoft OAuth/email encryption, and storage secrets. Do not commit `.env`,
   passwords, `.dump` files, or local database state.
2. Extract this ZIP into a **new empty directory**. The full source is inside
   `APEX_GEN2/`. Copy the **contents** of that directory to your GitHub
   repository root, retaining the repo `.git` directory. Do not combine older
   migration histories or leave old tracked migrations in the checkout.
3. Inspect the Git diff and commit all application/source changes. On a PC used
   for development, synchronize against GitHub before pushing. Push to
   production `main` only after reviewing the complete new version.
4. Keep the existing DigitalOcean components (do not add another service):
   - Web service: `apex-gen2`.
   - PRE_DEPLOY job: `apex-db-migrations`.
   - PostgreSQL component: `apex-gen2-db` (the separate Healthcare and Life DBs).
5. Keep the current runtime contract:
   - Web run command: `gunicorn --config gunicorn.conf.py run:app`.
   - Pre-deploy job run command: `python -m deploy.predeploy_gate --migrate`
     with **`APEX_AUTO_MIGRATE=true` on the job only**, after separate migration
     authorization/backups; the web service stays read-only at startup.
   - Health endpoints: `/healthz` for liveness, `/readyz` for readiness.
6. Preserve the established production settings: `APEX_ENV=production`,
   `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true`,
   `DATABASE_URL` for the existing Healthcare database, and
   `SIERRA_LIFE_DATABASE_URL` for the separate Life database. Preserve the
   verified `HEALTHCARE_EXPECTED_DATABASE` and `LIFE_EXPECTED_DATABASE`,
   `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, `APP_BASE_URL`,
   `LIFE_SECRET_KEY`/`FEDERATION_SERVICE_KEY` if configured, and all other
   application secrets.
7. Check the DigitalOcean build, PRE_DEPLOY and web-service logs. In the
   authorized runtime Console, a **read-only** verification is:
   `python -m deploy.predeploy_gate --check`.
   It must report both databases `schema_ready: true` and correct separate
   workspace identities. Confirm both workspaces open, their Modules trigger
   and popup are compact and positioned correctly, My Profile preview matches,
   and existing Factory, inventory and approval workflows remain available.

## Important limitations and safety

If both production databases already match the packaged heads, the migration
job should make no new schema changes. If either database is behind, the job
may apply **previously pending** migrations; this release itself adds none.
A failed deployment does not reverse database changes already committed.
Never reset databases, stamp revisions, modify historical migration scripts,
or delete stock to bypass a migration stop. Existing Factory cutover state
must be preserved; this update does not transfer historical Factory records.

Offline verification for this package includes migration-manifest verification,
Python/Jinja/JavaScript syntax checks, original runtime-file comparison and
ZIP-integrity checks. Docker image build, PostgreSQL migration rehearsal and
live business flows were **not** tested against production credentials.

For background setup details see `DIGITALOCEAN_DEPLOY.md` (the original
installation guide, updated for the included migration heads).
