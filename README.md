# APEX GEN2 0155 — complete DigitalOcean application

Start with **DIGITALOCEAN_DEPLOY.md** for cloud setup, source-history selection,
read-only production audit and the guarded two-database pre-deploy job.

This package contains the full supplied 0155 application, both independently
scoped workspace packages, all required assets and all original migration files.
The exact historical GitHub cloud migration chain is included separately.

- One root application and Gunicorn process; existing login/workspace switcher.
- Healthcare: `DATABASE_URL`; independent Life: `SIERRA_LIFE_DATABASE_URL`.
- Existing Aurora shell, no sidebar, 0155 requester Review & Decide and Warehouse
  approval-policy behavior preserved.
- Forward migrations run only in an explicitly enabled pre-deploy job.
- Production startup verifies both schemas without changing them.
- Optional existing DigitalOcean Spaces image storage is retained with separate
  Healthcare and Life object paths.

No production deployment, GitHub push/merge or production database mutation was
performed. Live database compatibility requires a current read-only audit and
rehearsal against independently restored copies of the actual databases.

## Local use

Use the root `SETUP_APEX.bat`, `RUN_APEX.bat --check`, and `RUN_APEX.bat`.
Keep the existing root `.env`; `.env.example` is a placeholder reference only.
For the uploaded local Healthcare history keep `APEX_ENV=development` and
`HEALTHCARE_MIGRATION_PROFILE=local`. A cloud database restored locally must use
`HEALTHCARE_MIGRATION_PROFILE=cloud`, even though it is running on a local PC.

`START_HERE_0153.md` retains the detailed reviewed schema and Factory transition
procedures. `START_HERE_0154.md` and `START_HERE_0155.md` describe the supplied
feature workflows. The DigitalOcean guide supersedes their older cloud setup
sections. Tests, verification reports, secrets and database backups are excluded
from this clean distribution.
