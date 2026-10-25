# APEX GEN2 — Holding / Staff / Sales — DigitalOcean production-compatible build

**Built from:** APEX_GEN2_0097_HOLDING_STAFF_SALES_CANDIDATE(1).zip

**Compatibility baseline:** existing DigitalOcean PostgreSQL revision `20261020_0090`
(the legacy multi-batch 0088 → PO Ready 0089 → Hospital Master 0090 branch),
NOT the similarly-numbered Variant B `0090_warehouse_stock_holdings` branch.

## Critical migration reconciliation

The incoming source used revision `20261025_0097` for Physical Holdings, Staff/Sales
access and sidebar preferences. That revision ID is *already used* by the
production-compatible prior package for **Global Table Layouts**.

This package therefore:
- Preserves **all 97** migration scripts from the previous production-compatibility
  package **byte-for-byte**. Historical IDs 0088, 0089 and 0090 are not rewritten.
- Adds the new Physical Holdings / Staff Sales / Sidebar migration as
  `20261025_0098_physical_holdings_dual_sales_sidebar.py`, parent `20261025_0097`.
- Preserves the previous production multi-batch inbound receipt uniqueness
  constraint in the ORM, rather than reverting to the original one-batch schema.
- Does not stamp, reset, drop database tables or automatically move physical
  warehouse stock. The new migration **does modify legacy Staff/Sales access flags**
  for existing non-admin users with Sales Profiles (sets `staff_access=FALSE`).

**Migration chain from production:** `20261020_0090` → `20261025_0091` →
`0092` → `0093` → `0094` → `0095` → `0096` → `0097` → `20261025_0098`.

## Deployment and database safety

- The unchanged DigitalOcean run command launches Gunicorn.
- Gunicorn `on_starting` first runs `tools/predeploy_db_safety.py` in read-only
  mode; only after passing it executes `flask --app run.py db upgrade`.
- Preflight validates the exact 98-file migration manifest and checks the live
  schema matches the original production 0090 history, including multi-batch
  constraint, PO Ready and Hospital Master objects.
- At revision 0097 it explicitly checks new Physical Holding / Staff columns
  are absent, so an earlier incompatible Variant B 0097 is blocked rather than
  accidentally applying the new schema twice.
- Do NOT set `alembic_version` manually, use `flask db stamp`, reset the DB,
  or bypass an error from the safety gate.

**Backup the full PostgreSQL database BEFORE pushing.** Automatic migration is a
schema change, not a substitute for your backup. Keep your last known-good Git
commit and a tested database restoration procedure. Test this package on an
isolated **restored copy of the production DB** before using it live. This ZIP
has been checked OFFLINE only; no live DB migration or stock transaction test
was performed here.

**NOTE:** Migrating the database and then reverting *only code* is not a safe
rollback. Migration 0098 is intentionally forward-only, and the physical
holdings feature can record inventory movements. A compatible data rollback
requires a corresponding database backup or approved forward correction.

## Features preserved

- Source build: Holding physical lineage and controlled reconciliation command;
  Staff + linked Sales Profile access; sidebar preference persistence.
- Prior deployment: all app modules and latest release files from the supplied
  0097 candidate, DigitalOcean PostgreSQL/psycopg, HTTPS proxy, persistent
  optional Spaces product images, gunicorn and runtime Python 3.12.13.
- Original 0088 legacy MW multi-batch constraint remains in place.

**The old, temporary 12-receipt MW Legacy Recovery administrator page is NOT
contained in this incoming 0097 candidate.** If the team still needs that
feature, it must be separately ported and tested before deploying this build.

## Before deployment

1. On the current live app, run `flask --app run.py db current` and verify the
   revision/branch. Confirm the earlier `20261020_0090` screenshot still matches.
2. Back up the full production database to a verified `.dump` file.
3. Restore a copy to an isolated PostgreSQL instance, with email/OAuth side
   effects disabled. Apply and smoke-test migrations to `20261025_0098`.
4. Replace your local GitHub project *application files*, preserving `.git`,
   but do not leave stale migration `.py` files alongside the package's ones.
   Check GitHub Desktop changes carefully; the new package contains exactly
   **98** canonical migration scripts.
5. Commit and push to the configured DigitalOcean deployment branch only after
   the restored-DB test succeeds, and monitor the deployment logs.
6. Verify `flask --app run.py db current` is `20261025_0098 (head)` and
   test Login, Warehouse Holdings, Inventory, Stock Activity, Transfer Out /
   Return, Staff/Sales account permissions, and Sidebar state.

## Holding reconciliation is NOT automatic

To inspect prior logical holdings safely (read-only dry run), run on a verified
staging setup:

```
flask --app run.py warehouse-holdings-reconcile --limit 100 --output holding-dry-run-001.json
```

Any `--apply` action must be separately reviewed and explicitly authorized.
Do not assume that all existing holdings have clean physical lineage.

## Current DigitalOcean App Platform run command

```
gunicorn --worker-tmp-dir /dev/shm --bind 0.0.0.0:${PORT:-8080} --workers ${GUNICORN_WORKERS:-1} --threads ${GUNICORN_THREADS:-4} --timeout ${GUNICORN_TIMEOUT:-600} run:app
```
