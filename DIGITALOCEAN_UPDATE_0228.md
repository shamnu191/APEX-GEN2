# APEX GEN2 0228 — DigitalOcean deployment update

## Release scope

This is the **complete APEX GEN2 0228 application**, not an incremental patch. It retains both Sierra Healthcare and Sierra Life, the existing `apex-gen2` Web Service, `apex-db-migrations` PRE_DEPLOY Job and `apex-gen2-db` PostgreSQL cluster. **Do not create or replace any DigitalOcean resources or databases.**

### Changes retained in 0228

- **Operations → ASN Booking → ASN detail**: the unified **Update** action commits authorized Delivery Date, ASN Status and staged physical batch/source reservation changes as one transaction. Removing/replacing physical allocations does not independently alter Booked Qty; existing status cancellation rules remain.
- **Complete Delivery** routes through the existing Transfer Out workflow per eligible ASN line. The app must not mark an entire multi-line ASN Delivered until all necessary lines have been delivered.
- The 0227 Delivery Request stock-visibility restrictions for Salesman/Supervisor and the 0226 Sales PO Remaining/Delivered Excel corrections are preserved.
- Dual-Mode Auto Allocation Excel, Direct Entry reservations, Expired Return, FEFO, Inventory, Warehouse, Factory and all existing ERP modules remain present.
- No new 0228 runtime dependency or migration script. The package includes the **earlier 0226** Healthcare revision for deployments upgrading from 0225 or older.

## Database migrations

| Workspace | Existing database connection | History to use | Packaged head |
| --- | --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` → `defaultdb` | `HEALTHCARE_MIGRATION_PROFILE=cloud` → `SIERRA_HEALTHCARE/migrations_cloud` | `20261126_0226_po_corrections` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` → `apex_sierra_life` | `SIERRA_LIFE/migrations_life` | `life_0011_proposal_terms` |

The **forward-only 0226** Healthcare revision follows `20261125_0225_direct_excel`. It adds non-null BIGINT `operations_order_lines.historical_remaining_adjustment` with a zero default and new-record PO/line status defaults. It does **not** reset, overwrite or backfill existing business quantities. Both Healthcare local and cloud profiles include the revision with updated immutable migration hash manifests. Sierra Life is unchanged.

**Important:** If the live Healthcare DB already has 0226, there is no new schema work for 0228. If it is at 0225 or earlier, pending revisions must be reviewed and rehearsed; do not assume production's state based solely on the packaged head. The pre-deploy job must use the **existing production cloud lineage**, not the local history. Never stamp, reset or downgrade to bypass a failed migration.

## Keep the current DigitalOcean App Platform setup

- Web Service: `apex-gen2`; PRE_DEPLOY Job: `apex-db-migrations`; PostgreSQL component: `apex-gen2-db`.
- Build from the **repository root** with `Dockerfile`; web command: `gunicorn --config gunicorn.conf.py run:app`; port: `8080`; readiness `/readyz`, liveness `/healthz`.
- Existing authorized pre-deploy job command: `python -m deploy.predeploy_gate --migrate`, with `APEX_AUTO_MIGRATE=true` on the job. This migrates only after both database identities and sources pass the existing verification gate; web startup always checks read-only. For testing, run `python -m deploy.predeploy_gate --source-only` or `--audit` in a fully installed environment. The example `deploy/app.yaml.example` deliberately uses `--check` and is **not a replacement app spec**.
- Retain `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true`, plus the independently verified `HEALTHCARE_EXPECTED_DATABASE=defaultdb` and `LIFE_EXPECTED_DATABASE=apex_sierra_life`.
- Keep all existing encrypted environment values (`DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, `APP_BASE_URL`, M365/OAuth/email/Spaces settings). Do not package any actual `.env`, keys or backups.

### Preserved timeout defaults

| Setting | Value |
| --- | ---: |
| `DB_POOL_TIMEOUT` | 30 seconds |
| `DB_CONNECT_TIMEOUT` | 15 seconds |
| `APEX_IMPORT_UPLOAD_SECONDS` | 55 seconds |
| `APEX_IMPORT_VALIDATE_SECONDS` | 55 seconds |
| `APEX_IMPORT_CONFIRM_SECONDS` | 55 seconds |
| `APEX_IMPORT_EXPORT_SECONDS` | 55 seconds |
| `APEX_IMPORT_DB_STATEMENT_MS` | 20,000 milliseconds |
| `GUNICORN_TIMEOUT` | 600 seconds |

These defaults are deliberately bounded. They do not extend DigitalOcean's ingress limits, eliminate physical DB constraints, or make large spreadsheet imports asynchronous.

## Safe release procedure

1. Back up **both** production databases, verify the backups, and rehearse pending 0226 (and any earlier) Healthcare migrations on a restored production-like database. Record schema versions, Inventory balances and reservation totals.
2. Run offline `python -m deploy.predeploy_gate --source-only` and the read-only `--audit` against the separately verified database connections, in a fully dependency-installed environment. Resolve failures before approval.
3. Extract this ZIP; copy the **contents of `APEX_GEN2/`** into the root of a clean GitHub checkout of `shamnu191/APEX-GEN2` on an approved release branch. Preserve `.git` and private configuration outside the source tree. Review the full Git diff.
4. Verify end-to-end ASN date/status changes, stage/remove/replace allocations across batches and locations, whole-transaction rollback, stale/retry behavior, Booked Qty stability, role checks, Complete Delivery → Transfer Out through Step 4, and multi-line delivery status. Regression-test Sales PO corrections and stock visibility, Direct Entry reservations, Auto Allocation, Expired Return, Inventory and Life Factory isolation.
5. Only after review and approval, push to `main` for your existing DigitalOcean workflow. Watch the migration job, service readiness, and the connected database/schema and stock metrics. Do **not** upload `deploy/app.yaml.example` as a live app-spec replacement.

## Verification limitations

An offline source/package syntax and migration-manifest check is **not** a Docker build or a successful live PostgreSQL upgrade. It also does not prove ASN Update/Transfer Out concurrency correctness. Perform those checks against a restored environment before using this release with production stock.

No GitHub push, DigitalOcean deployment, App Platform setting change or production database operation is performed by preparing the ZIP.

For the full architecture and existing guarded release procedure, see `DIGITALOCEAN_DEPLOY.md`.
