# APEX GEN2 0192 — Local Warehouse Rejection Update

Complete application archive, continued from APEX 0191. **Local development only. Do not deploy, push to Git, or reset a production database.**

## Local prerequisites

1. Extract the entire ZIP into a fresh directory with its `APEX_GEN2/` root. Back up the existing application and verify your normal local PostgreSQL backups first. Keep existing private `.env` files, OAuth/SMTP settings, installed users and signing keys outside this ZIP.
2. Verify you have the APEX 0190 and 0191 schema and source update history. If an earlier migration is pending, inspect it first rather than stamping or downgrading.
3. Set the existing **local** `DATABASE_URL` for Sierra Healthcare (`defaultdb`) and `SIERRA_LIFE_DATABASE_URL` for Sierra Life (`apex_sierra_life`). Keep your existing `HEALTHCARE_MIGRATION_PROFILE` (`local` or `cloud`) for the profile already installed. Do not swap profiles to bypass a migration check.

## Verify source and safely preview the Healthcare migration

From the new `APEX_GEN2` directory with your existing virtual environment activated:

```bash
python -m apex_runtime.migration_integrity
python tools/database.py healthcare check
python tools/database.py life check
python tools/database.py healthcare preview --file healthcare-0192-review.json
```

The new **Healthcare-only** revision is `20261118_0192_warehouse_rejection`, following `20261118_0190_factory_terms`. This revision adds three nullable fields, their actor FK and a status/decision consistency constraint to canonical `delivery_requests`. No table reset or historical row edits. **There is no Life migration.**

Read the preview and verify its local database identity, expected database name, active history profile, revision chain and preview digest. The filename must not already exist. Apply **only** after you approve those contents:

```bash
python tools/database.py healthcare apply --file healthcare-0192-review.json --confirm YOUR_ACTUAL_PREVIEW_SHA256 --expected-database defaultdb
python tools/database.py healthcare verify
python tools/database.py life verify
```

Replace the digest with the exact `sha256` from the actual Healthcare preview. If your intended local database has a different name, use that reviewed name instead of `defaultdb`. The tool checks for remote endpoints, schema ownership, digest drift and migration concurrency. Do not use `--allow-remote`, stamp, downgrade or delete DB records to work around a failed preview.

## Local functional smoke test (with real Flask + PostgreSQL)

1. Log in as an authorized Healthcare Warehouse user. Open **Warehouse → Delivery Requests**, choose an approved **Pending Warehouse Review** DRQ and confirm the right selected preview shows `View Request Details` and `Reject Request` side by side.
2. Open Reject from the preview. Verify the red outline/modal, request identity, empty-reason blocking, valid reason, and saved `Rejected by Warehouse` badge. Confirm the selected preview updates, while search, filters and pagination stay in place.
3. Open a different eligible request in **View Request**. Reject from that full-width page before preparing stock; verify reason/actor/timestamp, requester notification, Admin audit and the new Rejection Summary PDF. Check that the original requester sees the same decision under **My Delivery Requests**.
4. Attempt a repeated identical rejection and a conflicting second rejection; confirm idempotency/conflict behavior. Try a stale stock-response editor and ensure it cannot submit after rejection. Verify already-booked, completed, awaiting-first-approval, cancelled and submitted-offer DRQs are not rejectable.
5. Repeat on an authorized **Celiac**, ordinary **PO Delivery** and **Private/Cash** request. Verify normal non-rejected Warehouse preparation and the separate **Unable to Deliver** workflow are unaffected, as are Sierra Life and Inventory.

## Tests executed for this ZIP

```bash
python -m pytest -q tests/test_warehouse_rejection_0192.py
python -m pytest -q tests/test_warehouse_po_balance_0191.py
```

Result in this build environment: **35 + 18 targeted checks passed.** These are controlled mock-service/Chromium fixtures and migration graph/schema-source checks, **not** a full PostgreSQL application integration test. The broader retained 0189 browser fixtures could not navigate to the `apex.test`/`celiac.test` hosts due to environment policy. See `IMPLEMENTATION_REPORT_0192.md`.

All original runtime launchers, dependencies, DigitalOcean files and Aurora shell remain included. **No deployment was performed.**
