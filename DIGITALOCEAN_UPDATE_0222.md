# APEX GEN2 0222 — DigitalOcean release update

## Release scope

One complete application for the **existing** DigitalOcean App Platform service and pre-deploy job. No new resources, database, or Sierra Life schema change are required. The repository root must be the contents of `APEX_GEN2/` (the folder containing `Dockerfile`, `requirements.txt`, `gunicorn.conf.py` and `run.py`).

This release preserves the 0221 Excel Booking Upload and earlier functionality. It adds:

- **Inventory → Expired Return**: physical receipt of customer-expired items, their canonical Inventory location allocations, and Expired Stock visibility.
- **Inventory exports**: physical stock output including eligible inventory lineage and a shelf-life percentage field.
- **Auto Allocation adjustments**: explicit Excel entry in Create Auto Allocation and expired-stock handling corrections.

## Database changes — IMPORTANT

| Workspace | Connection | Migration history | Included head |
| --- | --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` → `defaultdb` | `SIERRA_HEALTHCARE/migrations_cloud` | `20261125_0222_expired_return` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` → `apex_sierra_life` | `SIERRA_LIFE/migrations_life` | `life_0011_proposal_terms` |

The 0222 Healthcare migration creates `expired_returns` and `expired_return_lines` with links to canonical Inventory receipt records. Its predecessor is `20261124_0217_inplace_holds`. **This migration is forward-only.** The source checksum manifests cover both the cloud and local Healthcare chains and the separate Sierra Life history. The migration job must be configured to use `HEALTHCARE_MIGRATION_PROFILE=cloud` for the deployed Healthcare lineage.

**Do not change** the existing database names, connections, credentials, identities, migration histories or Sierra Life data. A source head does not establish that production is already at that revision.

## Before deploying

1. Make **independent, restorable backups** of both PostgreSQL databases. Rehearse the cloud Healthcare migration against a restored copy, including existing Inventory receipts, locations and expired stock.
2. Run `python -m deploy.predeploy_gate --source-only` in a fully installed runtime to verify the packaged migration sources without connecting to either database.
3. Run `python -m deploy.predeploy_gate --audit` with the actual production connections in a controlled environment to identify pending revisions and validate database identity. This is read-only.
4. Keep the existing DigitalOcean web component **`apex-gen2`**, pre-deploy job **`apex-db-migrations`** and PostgreSQL component **`apex-gen2-db`**. No extra component is necessary.
5. Verify encrypted `DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, optional OAuth/SMTP/Spaces settings, and `APP_BASE_URL` are retained. Expected database names remain `HEALTHCARE_EXPECTED_DATABASE=defaultdb` and `LIFE_EXPECTED_DATABASE=apex_sierra_life` **only if the audit confirms those actual names**.
6. Keep `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true`. Maintain your existing pre-deploy command `python -m deploy.predeploy_gate --migrate` with `APEX_AUTO_MIGRATE=true` **on that job**, after a successful migration rehearsal and approved release. Web startup remains a read-only schema check.

## Upload timeout configuration retained

| Variable | Production default |
| --- | --- |
| `DB_POOL_TIMEOUT` | `30` seconds |
| `DB_CONNECT_TIMEOUT` | `15` seconds |
| `APEX_IMPORT_UPLOAD_SECONDS` | `55` seconds |
| `APEX_IMPORT_VALIDATE_SECONDS` | `55` seconds |
| `APEX_IMPORT_CONFIRM_SECONDS` | `55` seconds |
| `APEX_IMPORT_EXPORT_SECONDS` | `55` seconds |
| `APEX_IMPORT_DB_STATEMENT_MS` | `20000` milliseconds |
| `GUNICORN_TIMEOUT` | `600` seconds |

These are bounded application-side settings, not overrides of DigitalOcean platform request limits.

## GitHub / App Platform deployment

Back up both databases first. Copy the contents of this package's `APEX_GEN2/` directory into a reviewed working copy of the `shamnu191/APEX-GEN2` repository. Review the Git diff, especially the **new Healthcare migration** and 0222 Inventory/Auto Allocation changes. Push/merge to `main` only after the release is authorized. The existing DigitalOcean App Platform deployment setup should build the unchanged root Dockerfile and run the approved pre-deploy job before switching to the new web build.

**Do not replace the current DigitalOcean app spec with `deploy/app.yaml.example`**: it is a safe reference only. Keep existing names, resource sizes, database attachments, network/TLS settings and secrets.

## Post-deployment acceptance

Verify `/readyz`, Healthcare and Life login/workspace switching, and database migration status. In Healthcare test an authorized Expired Return with multiple batches/locations, its Expired Stock visibility, physical stock Excel exports and valid Auto Allocation Excel booking without expired stock. Confirm that the new return is represented once in Inventory, that existing bookings/holdings do not double-reserve, and that Sierra Life remains isolated.

**Limitations:** ZIP and source-integrity verification alone cannot establish live PostgreSQL migration success, full Flask startup or concurrency safety. Test those against restored databases before production use. No deployment, GitHub push or database mutation is performed by packaging this ZIP.
