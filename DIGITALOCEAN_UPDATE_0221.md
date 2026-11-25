# APEX GEN2 0221 — DigitalOcean deployment update

**Release date:** 25 November 2026. **Artifact:** complete application source ZIP. **Deployment status:** packaged for the existing DigitalOcean App Platform app; not deployed or connected to live databases.

## What's new in 0221

- Sierra Healthcare → Operations → Auto Allocation → **Excel Booking Upload**.
- Download a five-column XLSX template: **PO Number, Line Number, Item, Open Qty, Qty to Book**. Leading-zero identifiers and canonical Sales PO Bookable Quantity are handled by the Healthcare application.
- Exact requested quantities are planned using the existing FEFO and eligible-inventory services. Multiple batches are shown in the review; stock stored in multiple locations remains linked to exact underlying Inventory source IDs.
- A shared stock budget prevents independent lines from double-claiming the same inventory in the proposal; any shortage is shown as a blocking error for direct booking.
- **Save as Draft** uses the existing provisional Auto Allocation draft model without reserving stock. **Confirm & Book** revalidates against current stock and uses canonical Operations Booking, audit and source-allocation records, generating Booking References as needed. If the actual FEFO proposal has changed, the user must review it again.
- Existing Min Coverage / Distribution Auto Allocation, exclusions, ASN Booking, Warehouse holdings, Procurement, Inventory and Sierra Life are retained. All new UI and services are Healthcare-only.
- No additional Python package is required: the Excel workflow uses the existing pinned `openpyxl` dependency.

## Database migrations

| Workspace | Connection | Packaged revision head | Change since 0220 |
| --- | --- | --- | --- |
| Sierra Healthcare — production cloud history | `DATABASE_URL` → `defaultdb` | `20261124_0217_inplace_holds` | None |
| Sierra Life — independent database | `SIERRA_LIFE_DATABASE_URL` → `apex_sierra_life` | `life_0011_proposal_terms` | None |

The local Healthcare migration history ends at the same revision as the cloud history. **Both migration manifests and every existing migration file are byte-for-byte unchanged from 0220.** The pre-deploy job still audits both databases, applies only authorized pending migrations, and refuses unsafe target mismatches. If production is already at these heads, there should be no new schema change. If it is behind, earlier migrations may still be pending. Do not stamp or reset databases to bypass errors.

## Existing DigitalOcean components — no replacements needed

- Web Service **`apex-gen2`**: `gunicorn --config gunicorn.conf.py run:app`, port `8080`; `/readyz` readiness and `/healthz` liveness.
- PRE_DEPLOY Job **`apex-db-migrations`**: `python -m deploy.predeploy_gate --migrate`. Keep `APEX_AUTO_MIGRATE=true` **only on this job**, not globally on the Web Service.
- Managed PostgreSQL **`apex-gen2-db`**: keep separate, existing Healthcare and Sierra Life databases, identities, credentials and SSL settings.
- Retain existing encrypted `DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, `APP_BASE_URL`, OAuth, email and Spaces credentials. **Never upload a local `.env` or database backup to GitHub or the deployment ZIP.**
- Keep approved production settings including `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true`, and verified `HEALTHCARE_EXPECTED_DATABASE=defaultdb`, `LIFE_EXPECTED_DATABASE=apex_sierra_life`.

### Preserved production timeout behavior

| Limit | Current application default |
| --- | --- |
| Sales PO Excel upload/validate/confirm/export request budgets | 55 seconds each (bounded) |
| Sales PO import PostgreSQL statement timeout | 20,000 ms (bounded) |
| SQLAlchemy database pool wait | 30 seconds |
| PostgreSQL connection timeout | 15 seconds |
| Gunicorn worker timeout | 600 seconds |

These settings are already present in 0221; they are not new unlimited overrides. Larger files can still hit proxy limits, memory limits or database contention. The new Auto Allocation Excel route also enforces a bounded file-size/row limit (2 MB XLSX, 1,000 rows) with no partial booking on invalid input.

## Safe update steps

1. Obtain and verify separate, restorable **Healthcare and Sierra Life database backups**. Record the actual production migration revisions and retain a rollback copy of the current `main` source. Avoid business writes during a schema-changing release.
2. Extract the ZIP into a **clean temporary folder**. The **contents of `APEX_GEN2/`** form the repository root; `run.py`, `Dockerfile`, `requirements.txt`, `gunicorn.conf.py`, `apex_runtime/`, `deploy/`, `SIERRA_HEALTHCARE/`, `SIERRA_LIFE/` must all stay together.
3. Compare its contents with your local GitHub checkout and ensure the **complete source** is updated. Do not overwrite `.git` or real `.env` secrets, and do not keep obsolete tracked files from an older release by accident. This is not a patch ZIP to add alongside the application.
4. After reviewing the changes, push the approved source to the existing GitHub **`main`** branch when you intend DigitalOcean to deploy. This assistant has not pushed or deployed anything.
5. Check the build logs, `apex-db-migrations` logs and `apex-gen2` startup logs. Check `/readyz`, both logins/workspaces and that the web startup check is read-only.
6. In Healthcare, verify Auto Allocation's existing Create/Drafts/Excluded PO pages; download the new five-column template; upload one **test PO line on a disposable/non-production database**; verify FEFO multi-batch and same-lot multi-location summaries; save/reopen a draft without stock reservation; confirm on test data and verify the generated canonical Booking and exact physical source reservations.
7. Verify existing Procurement, Warehouse, ASN Booking, Inventory expiration, Sales PO Excel imports, access control and Sierra Life Factory functionality before reopening normal production workflows.

## Verification boundary

The package was checked offline for source syntax, Jinja parsing, JavaScript parsing, migration checksums and final ZIP integrity. This packaging operation does **not** claim a completed Docker build, live managed PostgreSQL migration, browser test or concurrent booking transaction test. Perform those checks against an isolated restored database before deploying to live stock. No data was changed.
