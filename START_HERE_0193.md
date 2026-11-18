# APEX GEN2 0193 — Local Healthcare Migration Repair

> For the **complete DigitalOcean-ready 0193 release**, see `DIGITALOCEAN_UPDATE_0193.md`. This guide covers the local Healthcare migration repair and is not a production deployment procedure.

**Complete APEX GEN2 application, continuing from 0192.** Local development only. Nothing in this package has been deployed, pushed, connected to, or applied to your Healthcare/Life databases.

## What was corrected

The Healthcare migration `20261118_0192_warehouse_rejection` has a **33-character revision ID**. Alembic's standard `alembic_version.version_num` is `VARCHAR(32)`. On that standard schema, Alembic cannot record the head after migration SQL succeeds; PostgreSQL rejects an overlong revision value, rolling the transaction back.

Both the existing **local** and **cloud-profile** Healthcare copies of the pending migration now widen **only** `public.alembic_version.version_num` to `VARCHAR(64)` when necessary, *before* adding the Warehouse rejection columns and constraints. The widening occurs inside the same migration transaction. The original 33-character revision name and all previous revisions are retained. Existing Purchase Orders, Warehouse requests, stock, bookings, users, relationships, and Sierra Life business data are untouched.

This is a reproducible source/schema incompatibility; **the exact original PostgreSQL traceback from the other chat was not available in this build environment**. If your original error had another cause, this release may not address it. Do not conceal further errors by stamping or resetting your database.

## Safe local instructions — review before apply

1. Keep a **verified local backup** of Healthcare and Life. Extract this complete ZIP into a **new** directory (do not merge migration folders with an older version). Keep your existing `.env`, credentials and signing keys separately; none are supplied here.
2. Activate your existing Python virtual environment, and select your **existing** Healthcare migration profile (`HEALTHCARE_MIGRATION_PROFILE=local` or `cloud`). Do **not** switch profiles to bypass a migration history check.
3. From the new `APEX_GEN2` root, run these commands individually:

```cmd
python -m apex_runtime.migration_integrity
python tools/database.py healthcare status
python tools/database.py life status
python tools/database.py healthcare preview --file healthcare-0193-preview.json
```

4. Confirm the preview's database identity is **healthcare** and the `database` name matches your actual local Healthcare database. In the other chat you reported `project_two` at `20261118_0190_factory_terms`, pending `20261118_0192_warehouse_rejection`. Your Life database was reported as `sierra_life`, current at `life_0011_proposal_terms`. Use **what the current preview actually reports**, not those historical values, if your local configuration has changed. Verify `schema_problems` and `missing_columns` are empty and only the expected migration is pending. Inspect `healthcare-0193-preview.json` and copy its actual `sha256` value.
5. Only after approving the preview, apply locally, substituting that exact SHA and the **actual reviewed Healthcare database name**:

```cmd
python tools/database.py healthcare apply --file healthcare-0193-preview.json --confirm YOUR_ACTUAL_PREVIEW_SHA256 --expected-database project_two
python tools/database.py healthcare verify
python tools/database.py life verify
```

`project_two` in this example is **not** a fixed application database setting. Substitute the actual `database` field from your preview if different. `healthcare status` and `life status` are useful even while a migration is pending; `check` / `verify` return a non-success exit code until their respective schema is fully current. Do **not** run a Life migration: this release introduces no Life changes.

If the migration reports an error again, stop. Keep the traceback or at least the SQLSTATE, exception type and failing statement; do not manually alter a partially migrated business schema. PostgreSQL's transactional migration typically rolls back the attempted DDL, but the local catalog must be checked before retrying.

**Do not** use `stamp`, `downgrade`, `reset`, a new database, `--allow-remote`, or the other migration profile as a workaround. Do not deploy this build until your standard local QA and database rehearsal have passed.

## Verification available in this ZIP

```cmd
python -m pytest -q tests/test_0193_migration_revision_width.py tests/test_warehouse_rejection_0192.py tests/test_warehouse_po_balance_0191.py
```

In the build environment: **59 passed**, including **6 new migration regression checks**. These executed source-level PostgreSQL SQL-generation, Alembic metadata, integrity, simulated service, and Chromium UI tests. They were **not** a PostgreSQL migration applied to a restored local Healthcare database. See `IMPLEMENTATION_REPORT_0193.md` and `docs/verification_0193/targeted_results.json`.
