# APEX GEN2 0188 — Local update guide

Complete Healthcare reporting/export update based on 0187. No new database migration or runtime dependency is added. All Sierra Life files, Auto Allocation/Excluded PO code, current thin header/launcher, existing migrations, DigitalOcean structure and `APEX_UPDATE.bat` are preserved.

**Verification level:** offline/source, synthetic SQLite query/service tests, generated Excel/PDF files and isolated Chromium components. Live Flask/PostgreSQL, native Windows updater/backup execution and DigitalOcean were not tested. Keep the working installation intact and use restored separate local database copies for first acceptance.

## Extract and preserve

Extract into a **new folder** and use the `APEX_GEN2` root containing `APEX_UPDATE.bat`. Preserve the existing root `.env`, stable signing/federation keys and separately stored uploads. Do not mix older migration scripts into this source.

Keep `DATABASE_URL` for Healthcare and `SIERRA_LIFE_DATABASE_URL` for Life. Existing cloud database names may be `defaultdb` / `apex_sierra_life`; local names may differ (`project_two` / `sierra_life`). The actual validated configuration is authoritative; do not rename databases to match examples.

## Install dependencies and check

```bat
SETUP_APEX.bat
APEX_UPDATE.bat --check-only
```

The existing migration heads are unchanged:

```text
Healthcare: 20261115_0187_exclusion_lines
Life:       life_0009_central_scope
```

An already-current 0187 pair requires **no schema change for 0188**. The 0186/0187 forward migrations remain included for older installations. Retain the correct existing Healthcare local/cloud migration profile; do not change histories merely to pass a check.

## Preview and safe apply if older revisions are pending

```bat
".venv\Scripts\python.exe" tools\database.py healthcare preview --file healthcare-0188-review.json
```

Review the actual database identity, server, migration profile, pending revisions and integrity/schema findings. A review is specific to that source and target; never reuse a hash from another PC, environment or database.

After validating restored local test targets and stopping other local ERP processes, run:

```bat
APEX_UPDATE.bat
```

The unchanged updater handles local target validation, verified backups before pending migrations, explicit confirmation, apply, post-check and startup. Do not bypass backup/identity/history failures. Do not reset, stamp or downgrade.

An administrator using the explicit apply path instead must take and verify backups first; that apply command does not back up automatically:

```bat
".venv\Scripts\python.exe" tools\database.py healthcare apply --file healthcare-0188-review.json --confirm ACTUAL_SHA256_FROM_THIS_PREVIEW --expected-database ACTUAL_REVIEWED_DATABASE_NAME
".venv\Scripts\python.exe" tools\database.py healthcare verify
RUN_APEX.bat --check
```

Replace the two uppercase placeholders with the actual preview values. Do not run a copied sample hash or guessed target. Stop on error.

## What to verify locally

Open Healthcare Procurement Order Request and use Export Excel → Filtered Data and Full Data. Verify applied filters and account scope; neither mode is limited to the current page. Compare the same PO line across Purchase Orders, Pending/Open, Ready, Shipment and Receiving exports: one main worksheet, both comment types, distinct Ready references and seven quantity/stage fields, with full identifiers.

Use a known partial dispatch/physical receipt, including multiple batches, damage/missing quantities, direct PO receipts and any reversal. Check that a missing canonical link is flagged rather than assigned to a guessed shipment.

**Remaining PO Qty deliberately follows this source's canonical ordered-minus-effective-cancellations rule**, not an invented ordered-minus-receipts balance. For ordered 1,000 / no cancellation / received 100, that canonical field is 1,000. Already Received and In Transit are separate. The existing dispatch-stage Remaining Qty column is also retained where present.

Download a current PO PDF and confirm branding, comment wrapping, readiness/transit/receipt values and existing approval/financial data. Historical issued versions remain historical; the current Factory document download can carry a fresh appended report supplement.

## DigitalOcean

No deployment was performed or requested. Preserve the existing separate web service, pre-deploy migration job, Gunicorn startup, environment variables and database profile. Do not run the local updater against production or bypass the pre-deploy gate.

For the production deployment process, consult `DIGITALOCEAN_UPDATE_0188.md`. Development implementation reports and the original upload manifest are excluded from this clean production distribution; all application and migration files are retained.
