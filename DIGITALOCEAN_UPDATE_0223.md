# APEX GEN2 0223 — DigitalOcean release update

## Release scope and changes

This is one **complete** application for the **existing** DigitalOcean App Platform service, pre-deploy job and managed PostgreSQL cluster. Extract the ZIP and place the **contents** of `APEX_GEN2/` at the Git repository root (containing `Dockerfile`, `requirements.txt`, `gunicorn.conf.py`, `run.py`). Do not create a third database, another service, or a separate booking ledger.

This release retains all 0222 functionality—including Expired Return, expired-stock handling, physical Inventory reports, the 0221 Excel booking foundation and both workspaces—and changes **Sierra Healthcare → Operations → Auto Allocation → Create Auto Allocation → Upload Excel**:

- A dedicated Excel upload page collects **Minimum PO Coverage (%)** and/or **Distribution (%)** (at least one required); the existing 5-column template remains `PO Number`, `Line Number`, `Item`, `Open Qty`, `Qty to Book`.
- The current canonical PO open/bookable quantity remains authoritative; the uploaded Qty to Book is the requested cap. Strategy controls the actual distribution within eligible stock. Shortfalls and invalid coverage block confirmation.
- Shared-stock FEFO planning, batch review, and exact hidden source/location reservations still use existing Auto Allocation and Operations Booking services. There is no new Inventory allocation ledger.
- Drafts and provisional reports persist the strategy. Historical Excel drafts that lack one require choosing a strategy before recalculation, without replacing existing identity and targets. Committed booking reports preserve original recorded snapshots.

Sierra Life remains isolated and unmodified by this feature. No runtime dependency has been added.

## Database migration heads

| Workspace | Production connection | Migration profile | Included source head |
| --- | --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` → `defaultdb` | `HEALTHCARE_MIGRATION_PROFILE=cloud`; `SIERRA_HEALTHCARE/migrations_cloud` | `20261125_0222_expired_return` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` → `apex_sierra_life` | `SIERRA_LIFE/migrations_life` | `life_0011_proposal_terms` |

**0223 adds no new database migration.** All historical migration files and manifests are retained exactly. However, a live installation still behind 0222 will need the already-included **0222 forward-only Healthcare migration** (and any older pending revisions). The package's source head is **not** evidence of the actual production database version. Do not stamp, delete, reset or downgrade migration history; do not alter database URLs or business data to make a check pass.

## Before releasing to DigitalOcean

1. Back up **both** production PostgreSQL databases independently, and verify they can be restored. For deployments still behind 0222, rehearse the forward migration against the correct **restored Healthcare database** first. Existing stock, Inventory positions and bookings must remain intact.
2. In a fully installed build of this exact package, run `python -m deploy.predeploy_gate --source-only`. This source-only check does not connect to the databases.
3. With the authorized production connections, use `python -m deploy.predeploy_gate --audit` to inspect **both** actual revision states and database identities. The audit is read-only. Resolve errors before releasing; do not assume 0222 is already applied.
4. Retain the existing DigitalOcean components: web **`apex-gen2`**, PRE_DEPLOY job **`apex-db-migrations`**, PostgreSQL **`apex-gen2-db`**. Keep existing instance sizes, GitHub branch, database attachments, DNS and domain settings, TLS and encrypted values.
5. Verify encrypted `DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY` and `APP_BASE_URL` are present as in the current deployment. Retain existing OAuth, email, Spaces and key-rotation settings. Use `HEALTHCARE_EXPECTED_DATABASE=defaultdb` and `LIFE_EXPECTED_DATABASE=apex_sierra_life` only after confirming the live database names.
6. Keep `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud` and `APEX_TRUST_PROXY=true`. The existing authorized PRE_DEPLOY migration job uses `python -m deploy.predeploy_gate --migrate` with `APEX_AUTO_MIGRATE=true` **on the job**, after backup and migration rehearsal. Web startup only checks schema readiness; it must not migrate on worker start.

**Do not replace the live DigitalOcean App spec with `deploy/app.yaml.example`.** It is a safe reference, not a snapshot of your running infrastructure. That example intentionally defaults its PRE_DEPLOY job to a read-only check; preserve your approved live job instead.

## Existing bounded timeout settings

| Variable | Existing production default |
| --- | ---: |
| `DB_POOL_TIMEOUT` | 30 seconds |
| `DB_CONNECT_TIMEOUT` | 15 seconds |
| `APEX_IMPORT_UPLOAD_SECONDS` | 55 seconds |
| `APEX_IMPORT_VALIDATE_SECONDS` | 55 seconds |
| `APEX_IMPORT_CONFIRM_SECONDS` | 55 seconds |
| `APEX_IMPORT_EXPORT_SECONDS` | 55 seconds |
| `APEX_IMPORT_DB_STATEMENT_MS` | 20,000 milliseconds |
| `GUNICORN_TIMEOUT` | 600 seconds |

These are bounded application-side settings. They cannot override upstream platform request limits, stock transaction concurrency rules, or application-specific upload size and row-count limits.

## GitHub and deployment procedure

1. Extract this ZIP and copy the **contents** of `APEX_GEN2/` into an up-to-date working copy of the `shamnu191/APEX-GEN2` repository. Review the diff and confirm that personal `.env` files and secrets have not been added.
2. Run the offline syntax/source tests and rehearse affected workflows against a restored Healthcare database, particularly Excel strategy validation, FEFO batch quantities, Draft Save (no reservation) and Confirm & Book (one canonical reservation), plus existing Auto Allocation without Excel.
3. After the authorized release review, push or merge the approved contents to `main`; the existing App Platform configuration builds the Dockerfile, runs the PRE_DEPLOY job and starts `gunicorn --config gunicorn.conf.py run:app`.
4. Check `/readyz`, logins, workspace switching, real Inventory and Sales PO balances, Auto Allocation, Excel upload strategy, FEFO previews, draft revalidation, booking and Delivery Schedule after deployment. Check Expired Return and that Sierra Life remains isolated.

## Verification limits

Source syntax, migration integrity and archive validation are **offline** checks. They do not guarantee Docker startup, a successful live migration, concurrency safety, or a correct real-data booking. Run end-to-end and concurrent-stock tests in a restored database before production use. This package is not deployed by its creation; no GitHub push or database mutation is performed.
