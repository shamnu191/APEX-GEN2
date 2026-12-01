# APEX GEN2 0251 — DigitalOcean Deployment Handover

This is a **complete application package**, not a production deployment. It contains the existing single Flask application and its two independent PostgreSQL workspaces. The release number `0251` is the application-package identifier; the included Healthcare migration history extends through the **0253** revision.

## 1. Database ownership — retain the existing databases

| Workspace | Environment variable | Database | Migration tree | Packaged head |
| --- | --- | --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` | `SIERRA_HEALTHCARE/migrations_cloud` (`HEALTHCARE_MIGRATION_PROFILE=cloud`) | `20261201_0253_invoice_remarks` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` | `SIERRA_LIFE/migrations_life` | `life_0012_stock_lifecycle` |

Retain the existing PostgreSQL cluster, independent database identities, SQLAlchemy sessions, BIGINT IDs, and signed intercompany outbox/inbox; never create a new database or merge workspaces for this upgrade. Keep all production secret and OAuth/mail/Spaces settings unchanged.

## 2. New Healthcare migrations since 0244

The application includes six newer revisions in **each of the separate Healthcare local and cloud trees**, chained after `20261129_0240_asn_review`:

1. `20261201_0249_invoicing` — persistent Operations Invoicing workflow.
2. `20261201_0249_drq_reopen` — Delivery Request reopening history and workflow cycle.
3. `20261201_0250_drq_cycles` — active response cycle handling.
4. `20261201_0251_drq_legacy_cycles` — legacy response identity guards scoped to cycles.
5. `20261201_0252_invoice_vat_review` — flags historical invoice lines without supported VAT evidence; performs a bounded-lock update.
6. `20261201_0253_invoice_remarks` — logged logical removal of invoice remarks (file: `20261201_0253_invoice_remark_removal.py`).

These are **forward-only** migrations. The actual production revision must be read from the production DB, not inferred from the ZIP name. If earlier migrations are pending, they are also applied in sequence. Pre-checks may stop if current schema/data does not meet the expected contract; do **not** stamp, reset, recreate or skip migration revisions.

## 3. Safely review and deploy

1. Create verified independent `pg_dump` backups of **both** databases, and rehearse the pending migrations on **separate restored copies** of the production data. Schedule a maintenance window for invoice and DRQ writes as appropriate.
2. Extract the ZIP. Copy the **contents of the `APEX_GEN2` directory** into your repository root, preserving `.git` and private `.env`/secrets outside the code tree. Review the Git diff before pushing.
3. Preserve the existing DigitalOcean application components: web service `apex-gen2`, `apex-db-migrations` PRE_DEPLOY job and `apex-gen2-db` PostgreSQL cluster. Keep the root Dockerfile, HTTP port `8080`, `/readyz` readiness check and `/healthz` liveness check.
4. Ensure the **existing** migration job uses the approved command `python -m deploy.predeploy_gate --migrate` with `APEX_AUTO_MIGRATE=true`, `APEX_ENV=production` and `HEALTHCARE_MIGRATION_PROFILE=cloud`. The web component must never run `--migrate` on startup.
5. Keep `HEALTHCARE_EXPECTED_DATABASE=defaultdb` and `LIFE_EXPECTED_DATABASE=apex_sierra_life` only after confirming the actual production database identities. Keep the same existing TLS-enabled `DATABASE_URL` and `SIERRA_LIFE_DATABASE_URL` in web and migration job environments.
6. After approval, push the reviewed complete source to your GitHub `main` branch to use the existing deployment trigger. Do not upload `deploy/app.yaml.example` as a replacement for the live App Platform spec; it is **reference only**.
7. Check the pre-deploy job result, `/readyz`, both migration status reports, Operations Invoicing, DRQ reopening/cycles, Invoice VAT review, Invoice Remarks, ASN/stock reservations and Sierra Life Factory routes.

## 4. Preserve existing timeout settings

| Variable | Default |
| --- | --- |
| `DB_POOL_TIMEOUT` | 30 seconds |
| `DB_CONNECT_TIMEOUT` | 15 seconds |
| `APEX_IMPORT_UPLOAD_SECONDS` | 55 seconds |
| `APEX_IMPORT_VALIDATE_SECONDS` | 55 seconds |
| `APEX_IMPORT_CONFIRM_SECONDS` | 55 seconds |
| `APEX_IMPORT_EXPORT_SECONDS` | 55 seconds |
| `APEX_IMPORT_DB_STATEMENT_MS` | 20,000 milliseconds |
| `GUNICORN_TIMEOUT` | 600 seconds |
| `GUNICORN_WORKERS` / `GUNICORN_THREADS` | 1 / 4 |

These settings do not override DigitalOcean request limits and do not guarantee large uploads will succeed.

## 5. Offline validation and limits

The migration manifest/graph verifier checks both Healthcare histories and both Sierra Life retained histories without connecting to the databases:

```bash
python -m apex_runtime.migration_integrity
```

The Dockerfile runs `python -m deploy.predeploy_gate --source-only` **after** installing pinned dependencies. Full source-gate execution in a base container without Flask/Werkzeug cannot replace a Docker build. The package must still be tested against restored PostgreSQL databases for migrations, live invoice/DRQ behavior, and concurrency before a production deployment.

**This ZIP was prepared offline. No GitHub push, DigitalOcean deployment or production DB modification is included.**
