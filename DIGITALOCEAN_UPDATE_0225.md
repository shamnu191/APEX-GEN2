# APEX GEN2 0225 — DigitalOcean deployment update

## Release scope

This is the **complete APEX GEN2 0225 application**, not a patch overlay. It preserves Sierra Healthcare and Sierra Life, the existing `apex-gen2` Web Service, `apex-db-migrations` PRE_DEPLOY Job and `apex-gen2-db` managed PostgreSQL cluster. **Do not create additional DigitalOcean components or databases.**

### What's new in 0225

- **Healthcare → Operations → Auto Allocation → Upload Excel** offers **Sales PO Reference** and **Direct Entry**.
- **Sales PO Reference** retains the canonical five-column PO-line workbook and the existing FEFO, strategy, draft and booking workflow; no new PO Booking engine is created.
- **Direct Entry** uses its own four-column worksheet (`PO Number`, `Line Number`, `Product Name`, `Qty to Allocate`). An authorized upload is an immediate Inventory reservation action. It uses canonical physical stock positions and preserves exact source identities, shortfalls and audit history, with `PENDING_PO_LINK` status. It **does not create PO Bookings, ASNs or Delivery Schedule entries, and does not automatically change any Sales PO quantity**. Users can view and release/cancel these reservations through their authorized workflow.
- Both modes support source-traceable batch/location reporting, while prior Inventory, Expired Return and stock holding protections remain intact.
- No new runtime dependency is introduced.

## Database migration — required for 0225

| Workspace | Existing PostgreSQL database | Migration profile | Source head |
| --- | --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` → `defaultdb` | `HEALTHCARE_MIGRATION_PROFILE=cloud` / `SIERRA_HEALTHCARE/migrations_cloud` | `20261125_0225_direct_excel` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` → `apex_sierra_life` | `SIERRA_LIFE/migrations_life` | `life_0011_proposal_terms` |

Healthcare's **forward-only** `20261125_0225_direct_excel` migration follows `20261125_0222_expired_return` and adds `direct_excel_allocations`, `direct_excel_allocation_lines` and `direct_excel_allocation_positions`, with BIGINT stock-source references. The revision is included in both Healthcare migration profiles with updated immutable hash manifests. **Sierra Life migration history is unchanged.**

**Back up both databases and test restoration. Rehearse all pending Healthcare migrations against a separately restored production copy.** Do not stamp, reset, downgrade, force-create tables or bypass the migration safeguards. The packaged source head does not prove the live database is current.

## Keep your existing DigitalOcean configuration

- Web Service: `apex-gen2`; PRE_DEPLOY Job: `apex-db-migrations`; database component: `apex-gen2-db`.
- Root Docker build: `Dockerfile`; web command: `gunicorn --config gunicorn.conf.py run:app`.
- The approved migration job uses **`python -m deploy.predeploy_gate --migrate`** with **`APEX_AUTO_MIGRATE=true` on that job**. Web startup remains read-only. The included `deploy/app.yaml.example` is **reference only** and deliberately uses a safe `--check` example. **Do not overwrite your running App spec with that file.**
- Keep `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true`, `HEALTHCARE_EXPECTED_DATABASE=defaultdb` and `LIFE_EXPECTED_DATABASE=apex_sierra_life` when the latter two exactly match the independently audited live targets.
- Retain the existing encrypted values for `DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, `APP_BASE_URL`, OAuth/email/Spaces settings and signing keys. Never copy `.env` or database backups into the source repository.

### Preserved timeout defaults

| Setting | Default |
| --- | ---: |
| `DB_POOL_TIMEOUT` | 30 seconds |
| `DB_CONNECT_TIMEOUT` | 15 seconds |
| `APEX_IMPORT_UPLOAD_SECONDS` | 55 seconds |
| `APEX_IMPORT_VALIDATE_SECONDS` | 55 seconds |
| `APEX_IMPORT_CONFIRM_SECONDS` | 55 seconds |
| `APEX_IMPORT_EXPORT_SECONDS` | 55 seconds |
| `APEX_IMPORT_DB_STATEMENT_MS` | 20,000 milliseconds |
| `GUNICORN_TIMEOUT` | 600 seconds |

These defaults are bounded. They do not bypass platform request limits, grant extra database connections, or replace transactional concurrency checks.

## Deployment procedure

1. Back up **both** production databases and rehearse 0225 on a restored Healthcare database. Inspect schema ownership, applied revisions, stock counts and active reservations before any live upgrade.
2. In a fully installed environment, run `python -m deploy.predeploy_gate --source-only` and the read-only `python -m deploy.predeploy_gate --audit` with authorized target connections. Resolve all errors rather than altering migration history.
3. Extract this ZIP and copy **the contents of `APEX_GEN2/`** into the root of a clean GitHub checkout of `shamnu191/APEX-GEN2` on the approved release branch. Review the complete diff; do not include secret/local files.
4. Run restored-database and browser tests: schema migration, both Excel modes, Direct Entry immediate stock reservations and release, concurrent allocation/idempotency, FEFO, availability and expiry/holding exclusion, original Sales PO Booking/Drafts, Stock Availability and Expired Return, staff permissions, plus all three worksheets of the reports.
5. Only after verification, push the reviewed source to `main`. Keep the existing approved PRE_DEPLOY job and web components. Monitor the job, startup and `/readyz`.
6. Validate Healthcare and Life login/workspace isolation, active stock positions and reservation totals, and the Direct Entry Pending PO Link list before reopening normal work.

## Verification limits

This packaging pass checks offline source/ZIP integrity and migration manifests. It is **not** a Docker build, a successful live PostgreSQL migration, or proof of correct concurrent stock reservations. No GitHub push, DigitalOcean deploy, or production data modification is performed by packaging.

For the full architecture, migration safeguards and configuration, see `DIGITALOCEAN_DEPLOY.md`.
