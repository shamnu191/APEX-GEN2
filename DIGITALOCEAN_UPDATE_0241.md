# APEX GEN2 0241 — DigitalOcean update

This is a complete application release for the existing **one app, two isolated PostgreSQL databases** configuration. The source is taken from `APEX_0241_3D_Warehouse_Open_Orders_Complete(1).zip`. The two application workspaces, migration histories, and business logic are retained without alteration.

## What changes in 0241

- 3D Warehouse enhancements in Healthcare and Sierra Life.
- Procurement Open Orders progress reporting, including the new `open_progress.py`, `open_progress_report.py`, and `open_order_progress.css` modules in both workspaces.
- Existing Excel import timeout and database pool/connection timeout improvements retained.
- Deployment release labels and this production update guide corrected to 0241.

## Existing infrastructure — no new components

Keep the existing `apex-gen2` web service, `apex-db-migrations` PRE_DEPLOY job, and `apex-gen2-db` managed PostgreSQL cluster. Use the **complete `APEX_GEN2` contents** as the GitHub repository root, preserving the current production `.env` secrets, domain, database attachments, runtime memory plan, and actual DigitalOcean component configuration. Do not deploy this ZIP by creating a second app or by uploading the example app spec as a live replacement.

| Workspace | Connection | Migration profile / included head |
| --- | --- | --- |
| Healthcare | `DATABASE_URL` → `defaultdb` | `HEALTHCARE_MIGRATION_PROFILE=cloud`, `20261129_0240_asn_review` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` → `apex_sierra_life` | separate Life history, `life_0012_stock_lifecycle` |

0241 itself introduces **no new database migration**. Previously pending revisions still must be applied in order. Do **not** use `alembic stamp`, reset, or manually bypass migration integrity checks.

## Deployment steps

1. **Back up both databases separately**, check their live revision heads using `python tools/production_audit.py`, and preserve the encrypted production environment settings. Rehearse any outstanding revisions against restored database copies.
2. Extract this archive, copy the **contents of the `APEX_GEN2` folder** into your reviewed GitHub working copy (not the enclosing folder), and review the complete Git diff before merging to `main`. Keep `.git` and your local secret files unchanged.
3. Keep the root `Dockerfile`, startup command `gunicorn --config gunicorn.conf.py run:app`, and HTTP port `8080` with `/readyz` and `/healthz` checks.
4. Retain the existing approved job: `python -m deploy.predeploy_gate --migrate` and **`APEX_AUTO_MIGRATE=true` only on the PRE_DEPLOY job**. The job and web process must have access to both proper database URLs. The sample app YAML intentionally uses `--check` as an initial-review example; do not overwrite your already-approved live job with that sample.
5. Deploy only after approval and back-up verification. Review build/job and web logs, then test 3D Warehouse, Procurement Open Orders progress, Sales PO Excel import, Inventory stock figures, and both workspace switches.

## Preserved timeout defaults

| Setting | Preserved default |
| --- | --- |
| `DB_POOL_TIMEOUT` | 30 seconds |
| `DB_CONNECT_TIMEOUT` | 15 seconds |
| `APEX_IMPORT_UPLOAD_SECONDS` | 55 seconds |
| `APEX_IMPORT_VALIDATE_SECONDS` | 55 seconds |
| `APEX_IMPORT_CONFIRM_SECONDS` | 55 seconds |
| `APEX_IMPORT_EXPORT_SECONDS` | 55 seconds |
| `APEX_IMPORT_DB_STATEMENT_MS` | 20000 milliseconds |
| `GUNICORN_TIMEOUT` | 600 seconds |

Keep these values as set for the existing production app. Increasing a request budget does not change DigitalOcean edge limits or guarantee successful very large imports.

## Validation and limitations

Source syntax, manifest hashes, migration-head integrity and final ZIP CRC are checked during this packaging process. There was no access to the production database or a running DigitalOcean app. **A live PostgreSQL migration rehearsal, full Flask/Gunicorn startup, and browser-based end-to-end regression testing were not performed**, so use a staging/restored environment before promotion.

This archive contains the complete runtime source, assets, required migrations and deployment instructions; it excludes test evidence and temporary verification files. No production push, deployment or database mutation occurred during packaging.
