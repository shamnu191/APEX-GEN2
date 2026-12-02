# APEX GEN2 0253 — DigitalOcean deployment guide

**Source package:** `APEX_0253_Complete(1).zip`  
**Application release:** 0253 (the included Healthcare schema history extends through revision **0254**)  
**Preparation:** DigitalOcean-compatible application ZIP only; no deployment or production database changes.

## Architecture — keep the existing components

Use the existing `apex-gen2` Web Service, `apex-db-migrations` PRE_DEPLOY job,
`apex-gen2-db` managed PostgreSQL component, GitHub `main` workflow, and original
App Platform environment and secret values. There is **ONE application**, with **TWO
independent workspaces** and **TWO centralized business PostgreSQL databases**:

- Sierra Healthcare: `DATABASE_URL` -> `defaultdb`; `HEALTHCARE_MIGRATION_PROFILE=cloud`.
- Sierra Life: `SIERRA_LIFE_DATABASE_URL` -> `apex_sierra_life`, with its own migration history.

Every record / business line retains its existing canonical ID; no new parallel database
or stock ledger is created by packaging. **Never point both variables at the same database.**

## Migration heads verified in this ZIP

| Migration history | Verified source head |
| --- | --- |
| Healthcare cloud (`SIERRA_HEALTHCARE/migrations_cloud`) | `20261202_0254_ship_invoice` |
| Healthcare local (`SIERRA_HEALTHCARE/migrations`) | `20261202_0254_ship_invoice` |
| Sierra Life (`SIERRA_LIFE/migrations_life`) | `life_0012_stock_lifecycle` |

The **0254 Healthcare migration is NEW relative to the previous 0251 package**. It
backfills permanent `SBT-LEGACY-<ID>` Shipment Batch references, introduces batch
version lineage/active flags and triggers, and adds nullable Sales PO `currency`
with a format check. It changes database schema and may need locks during the
backfill. Do not skip or stamp its revision; back up and rehearse this change
with representative production data before an authorized deployment.

**Important:** the actual live migration level cannot be inferred from this ZIP.
Check the databases using a read-only audit first:

```sh
python tools/production_audit.py
```

Verify database names and existing revision state, then back up **both databases
separately** and test a restore. Rehearse the cloud and Life migrations on their
respective restored databases before the GitHub push.

## Keep existing deployment commands

Docker builds the combined application from the **repository root** using the
included `Dockerfile`. The Web Service remains:

```sh
gunicorn --config gunicorn.conf.py run:app
```

The existing authorized pre-deploy job remains:

```sh
python -m deploy.predeploy_gate --migrate
```

For migration runs, keep the job's `APEX_AUTO_MIGRATE=true` and
`HEALTHCARE_MIGRATION_PROFILE=cloud`. Keep encrypted `DATABASE_URL`,
`SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`,
`APP_BASE_URL` and verified expected database names in the existing approved
runtime configuration. Do not replace your working DigitalOcean App Spec with
`deploy/app.yaml.example`: **it is a conservative reference with a `--check`
job**, not the approved production `--migrate` job specification.

## Preserved timeout defaults

The uploaded application retains configurable DB pool wait **30 seconds**, DB
connect timeout **15 seconds**, Excel import-stage budgets **55 seconds** and
Gunicorn worker timeout **600 seconds**. Database statement-timeout and upload
budgets are still bounded; large uploads may need batching. You do not need to
add these variables if existing reviewed defaults are working.

## Deployment checklist

1. Run a read-only audit, then independently back up and verify restoration for
   Healthcare (`defaultdb`) and Sierra Life (`apex_sierra_life`).
2. Review/approve the Git diff and new 0254 Healthcare migration; run the
   migrations against separately restored test databases first.
3. Extract `APEX_GEN2/` **contents** into the existing GitHub repository root
   (`Dockerfile`, `run.py`, `SIERRA_HEALTHCARE`, `SIERRA_LIFE` at the root).
4. Confirm encrypted App Platform variables and the existing pre-deploy job are
   unchanged. Review any intentional tracked-file removals in the Git diff.
5. Push the approved source to `main` through the established release process.
6. Check the pre-deploy job logs and both workspace readiness checks, then
   smoke-test Invoice Upload, Shipment Batch corrections, ASN, Sales PO,
   Warehouse/Inventory, and Sierra Life isolation.

## Verification scope

The final ZIP retains all required application files and both migration histories.
Preparation included source checksum, migration dependency graph, Python, Jinja,
JavaScript, and ZIP integrity checks, plus parsing the included invoice template.
**Docker boot, live PostgreSQL migrations, and browser/end-to-end tests were not
performed by this packaging process.** No GitHub push or database write was made.
