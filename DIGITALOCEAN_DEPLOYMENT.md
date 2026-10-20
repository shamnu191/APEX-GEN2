# APEX GEN2: Global Excel Performance - DigitalOcean Ready

## What's included
- New Global Excel Performance improvements (workbook calculation settings and DB-computed report KPI metrics).
- New Hospital Master & Hospital Codes module from the incoming candidate.
- Existing Open Orders QTY / Dispatched / Remaining and MW legacy multi-batch recovery features retained.
- DigitalOcean PostgreSQL URL normalization, optional Spaces for product images, reverse proxy handling, and safe TestConfig.
- Gunicorn App Platform runtime, Python 3.12.13.

## Migration continuity (important)
The incoming candidate independently reused revision 0088 for PO readiness and 0089 for Hospital Master.
The last deployed-ready package already has 0088 (MW multi-batch recovery) and 0089 (PO readiness + compatibility).
This package **preserves those exact old migration files** and adds Hospital Master as:
`migrations/versions/20261020_0090_hospital_master_codes.py`
`revision = 20261020_0090`, `down_revision = 20261020_0089`.
This is an additive migration for the hospitals and hospital_item_codes tables.

## Deployment
1. First take a verified full backup of the existing DigitalOcean PostgreSQL database.
2. Extract the ZIP contents directly into your existing APEX-GEN2 GitHub repository, keeping the hidden `.git/` folder.
3. Delete old development clutter (verification reports etc.) and review all Git changes before pushing. Keep your existing `.env` and local-only folders.
4. Commit & push to the branch linked to DigitalOcean App Platform. Keep DATABASE_URL bound to the **same existing managed PostgreSQL database**.
5. The existing `gunicorn.conf.py` runs `flask --app run.py db upgrade` at Gunicorn master startup. Verify deployment logs confirm 0090; test the web app, exports, Hospital Master and the MW Recovery page (only if explicitly enabled).
6. Never reset/drop/recreate your production database as part of an update.

**Caution:** Startup-based Alembic upgrades run before new web workers start; they are not an App Platform pre-deploy job and can impact the prior running app if incompatible migrations are introduced. For stricter deployments, configure a true PRE_DEPLOY migration job in DigitalOcean separately and remove the startup migration hook after confirming the job operates properly.

## Temporary MW recovery feature
The administrator-only recovery tool remains disabled until `APEX_LEGACY_MW_RECOVERY_ENABLED=1` is set for runtime. Do not create inventory until genuine batch, MFG, EXP and quantities are verified.

## Checks performed
- Python compilation, 94 Jinja template parses
- Full byte-for-byte old migration preservation; single Alembic head `20261020_0090` (90 version scripts)
- No local database, customer data, .env, test artifacts or test reports in the ZIP

Not tested against live production PostgreSQL; take a database backup before pushing.
