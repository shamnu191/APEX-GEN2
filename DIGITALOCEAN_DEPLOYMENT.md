# APEX GEN2 — Open Orders QTY / DISPATCHED / REMAINING — DigitalOcean-ready

**Baseline:** Latest user-provided Open Orders local candidate, with the previous
DigitalOcean multi-batch MW recovery feature carried forward.

## IMPORTANT — migration revision 0088 collision resolved

Two source packages independently used revision `20261019_0088` for different
changes. This package **keeps** the previously deployed MW multi-batch recovery
`20261019_0088` file byte-for-byte and moves the new PO-ready event/main-module
schema to `20261020_0089` (with checks for objects already present).

- Exactly 89 migration scripts, single Alembic head `20261020_0089`.
- No stock-data reset, table truncation or destructive migration added.
- If you deployed the alternate PO version of migration 0088 previously, check
  the current production schema and backup before applying this build; the new
  0089 includes compatibility checks but has not been tested against your live DB.
- MW recovery remains admin-only, opt-in, limited to RCV-000002—RCV-000013.
- **Do not recover stock with guessed batch, manufacturing or expiry details.**

## DigitalOcean configuration

Gunicorn run command (same as prior deployment):

```
gunicorn --worker-tmp-dir /dev/shm --bind 0.0.0.0:${PORT:-8080} --workers ${GUNICORN_WORKERS:-1} --threads ${GUNICORN_THREADS:-4} --timeout ${GUNICORN_TIMEOUT:-600} run:app
```

`gunicorn.conf.py` continues to execute `flask --app run.py db upgrade`
before starting its workers. There is no new automatic stock recovery. This
startup hook is suitable for the existing single-container app but it is not a
replacement for a dedicated one-at-a-time predeploy migration job if scaling
multiple containers later.

Python runtime: `python-3.12.13`. Keep existing DigitalOcean environment vars,
including the same production `DATABASE_URL`. Do not copy local `.env` or DB
files. Optional product images can use Spaces if configured.

**DEPLOY CHECKLIST**

1. Take and verify a FULL managed PostgreSQL backup and retain a matching old
   GitHub commit.
2. Make sure `APEX_LEGACY_MW_RECOVERY_ENABLED=0` while deploying.
3. In the tracked `APEX-GEN2` repo keep `.git`, replace application files with
   this ZIP content, and remove stale old files (not protected local data).
4. Check migration `0088` branch/state before the push if unsure, then commit,
   push, and inspect DigitalOcean startup logs for migration to `0089`.
5. On DigitalOcean Console run `flask --app run.py db current` to confirm `0089`,
   then check Open Orders and existing Receiving/Inventory/Shipment pages.
6. Use the temporary recovery page only after real batch records are verified.

This package has passed offline Python syntax, template syntax and static
migration-head/history tests. It has **not** been tested against the live DB.
