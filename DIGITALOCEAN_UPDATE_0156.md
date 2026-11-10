# APEX GEN2 0156 — Update the existing DigitalOcean deployment

## Scope

Complete application for Sierra Healthcare and Sierra Life (Factory), with
0156 identity-display, compact Excel export dialogs, and pagination changes.
This is an incremental **code release** on the existing production architecture;
no migration files or database schema changes are introduced in 0156.

## What to keep unchanged

- One root web component `apex-gen2` and the existing `apex-db-migrations` PRE_DEPLOY job.
- The **existing** managed PostgreSQL business databases: Healthcare
  `defaultdb` via `DATABASE_URL`, and Life `apex_sierra_life` via
  `SIERRA_LIFE_DATABASE_URL`. Never interchange these values.
- `HEALTHCARE_MIGRATION_PROFILE=cloud` for the known DigitalOcean Healthcare lineage.
- `APEX_ENV=production`, `APEX_TRUST_PROXY=true`, current HTTPS `APP_BASE_URL`,
  correct `HEALTHCARE_EXPECTED_DATABASE` / `LIFE_EXPECTED_DATABASE` names.
- Keep original `SECRET_KEY`, `LIFE_SECRET_KEY` (when set),
  `INTERCOMPANY_SIGNING_KEY`, `FEDERATION_SERVICE_KEY` (when set),
  email/OAuth tokens, and external Spaces/object-storage settings.
- Preserve a completed and verified Factory history cutover. Do not rerun the
  one-time Factory transition for this display/UI-only release.

## Deployment procedure

1. Back up both production databases separately. Verify that each backup completed.
2. Extract this ZIP to a **new** directory. Its root is `APEX_GEN2` containing
   `run.py`, `Dockerfile`, `requirements.txt`, `gunicorn.conf.py`,
   `apex_runtime/`, `SIERRA_HEALTHCARE/`, and `SIERRA_LIFE/`.
3. Update your checked-out GitHub repository carefully; review additions,
   deletions and migration history rather than merging old migration trees.
   Commit and push only after the update is reviewed. GitHub `main` is live.
4. Reuse the existing App Platform source directory `/`, Dockerfile build,
   HTTP port 8080 and web run command:

   `gunicorn --config gunicorn.conf.py run:app`

5. Reuse the existing PRE_DEPLOY job, with run command:

   `python -m deploy.predeploy_gate --migrate`

   Only this job should have `APEX_AUTO_MIGRATE=true`; the web service
   startup remains read-only. A database already at the release head should
   be a no-op for migrations. Never turn on migration permission in the web
   component.
6. On deployment, review job logs, web runtime logs and `/readyz`. Before
   releasing normal work, confirm both database identities and version heads
   through a read-only `python -m deploy.predeploy_gate --check`.
7. Confirm login and workspace switching, user display names, filtered/full
   Excel exports, First/Last pagination, and the retained 0155 approval,
   Factory dispatch and Healthcare warehouse receiving behavior.

## Database safety

Expected migration heads included: Healthcare
`20261107_0151_federation` (cloud) and Life `life_0009_central_scope`.
This release requires no additional 0156 migration. If the deployment check
reports a pending migration or incompatible schema, **stop and inspect**; do
not stamp, reset, downgrade, reinitialize, or overwrite either live database.

A successful code rollback does not undo database changes. For the general
configuration requirements and safety gates, see `DIGITALOCEAN_DEPLOY.md`.

## Offline validation and limitations

The two preserved migration integrity manifests verify 430 files and five
revision graphs. Packaging checks compiled 1,267 Python sources, parsed 366
Jinja templates and syntax-checked 244 JavaScript files in the uploaded
0156 source. All 12 critical deployment/migration-runtime files compared
unchanged with the validated 0155 DigitalOcean source.

Pinned application dependencies could not be installed in this isolated
environment, so an end-to-end Flask/Gunicorn/PostgreSQL runtime, production
DB migration and browser acceptance run were **not** executed for this
repackaging. The uploaded development source reports separate synthetic
0156 testing, but those tests were not independently rerun here.
No deployment, GitHub push, migration, production DB modification or backup
was performed by this packaging task.
