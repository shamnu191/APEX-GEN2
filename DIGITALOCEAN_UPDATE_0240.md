# APEX GEN2 0240 — DigitalOcean Release Update

This is the **complete** APEX GEN2 application, packaged from the uploaded
`APEX_0240_ASN_Review_Dates_PO_Fixes_Complete(1).zip` source. The new 0240
application code and migration scripts are **unchanged** during packaging.
No files containing real database credentials or private `.env` values are included.

## Existing architecture — do not replace

- Keep one combined application with the existing `apex-gen2` App Platform web service.
- Keep the existing `apex-db-migrations` PRE_DEPLOY job and `apex-gen2-db`
  managed PostgreSQL cluster; do **not** create a new component or database.
- Sierra Healthcare connects through `DATABASE_URL` to **defaultdb**;
  use `HEALTHCARE_MIGRATION_PROFILE=cloud` on DigitalOcean.
- Sierra Life connects through `SIERRA_LIFE_DATABASE_URL` to the independent
  **apex_sierra_life** database. Neither connection may fall back to the other.
- The root `Dockerfile`, `requirements.txt`, `gunicorn.conf.py`,
  `run.py`, and `deploy/predeploy_gate.py` remain authoritative.

## Database revisions for this release

| History | Packaged head |
| --- | --- |
| Healthcare / cloud | `20261129_0240_asn_review` |
| Healthcare / local | `20261129_0240_asn_review` |
| Sierra Life | `life_0012_stock_lifecycle` |

The forward-only 0240 Healthcare migration follows `20261129_0239_po_quantity`
and updates `ck_asn_booking_status` to permit the controlled **Review** status.
The migration does not intentionally rewrite historical ASN rows.
The Life schema history has no new 0240 revision. Earlier pending migrations
must be applied in their existing lineage, in sequence; **never stamp, reset,
or swap database identities** to bypass a failed status check.

## Safe release procedure

1. Take **separate, tested backups** of both production databases. Restore them
   to non-production databases and rehearse any pending migrations, particularly
   the Healthcare 0240 ASN constraint change. Review live ASN status counts
   and important bookings before and after the rehearsal.
2. Extract this ZIP and place **the contents of `APEX_GEN2`** into the GitHub
   repository root. Do not put `APEX_GEN2` inside another `APEX_GEN2` directory.
   Review the Git diff; preserve the repository `.git` directory and all secrets.
3. Keep the current App Platform services, job, resource sizing, database
   attachment, region, domain, and encrypted environment variables. Do not
   blindly replace the live spec with `deploy/app.yaml.example`.
4. In the existing `apex-db-migrations` PRE_DEPLOY job, preserve the approved
   run command:

   ```bash
   python -m deploy.predeploy_gate --migrate
   ```

   Set `APEX_AUTO_MIGRATE=true` **only for the authorized migration job**, and
   retain `HEALTHCARE_MIGRATION_PROFILE=cloud`. The job must have both database
   URLs and expected database names, with `HEALTHCARE_EXPECTED_DATABASE=defaultdb`
   and `LIFE_EXPECTED_DATABASE=apex_sierra_life`, together with the established
   signing/secret configuration. A read-only audit can be run with
   `python -m deploy.predeploy_gate --audit` before approval.
5. Keep the existing Web Service run command:

   ```bash
   gunicorn --config gunicorn.conf.py run:app
   ```

   The Gunicorn master performs a **read-only** schema check before starting
   workers. It must not migrate the databases during ordinary startup.
6. Merge/push to `main` only after the backup/rehearsal/review is approved.
   Verify both `/readyz` and `/healthz` after deployment, then check ASN Review,
   New/Approved transitions, date input, and Sales PO Excel import/download.

## Existing timeout settings — retained

- Gunicorn worker timeout: **600 seconds**.
- PostgreSQL connection pool wait: **30 seconds** (configurable).
- PostgreSQL connection timeout: **15 seconds** (configurable).
- Sales PO upload/validation/confirmation/export request budgets: **55 seconds**
  each, with the existing bounded request behavior.
- SQL statement budget for the supported import flow: **20,000 ms**.

These are application defaults and do **not** remove DigitalOcean edge limits.
Do not raise timeouts or connection-pool sizes without load testing on the
current service plan.

## Offline packaging checks

- ZIP archive integrity and complete file inventory verified.
- 505 recorded migration source SHA-256 hashes verified.
- Single Alembic head per Healthcare local, Healthcare cloud, and Life history.
- 1,446 Python files compile; 445 Jinja templates parse; 292 JavaScript
  files pass a Node syntax check.
- Sales PO 38-column workbook successfully generated and validated in memory;
  a static XLSX file is no longer required at runtime.
- Development tests, caches, debug logs, database dumps and private secrets
  excluded from the production ZIP.

**Not run in this packaging environment:** the full dependency-backed
pre-deploy gate (`Flask`/`psycopg` were unavailable), Docker container startup,
live PostgreSQL migration rehearsal, and full end-to-end ASN/Stock concurrency
integration tests. Passing offline checks does **not** certify live readiness.

No deployment, GitHub push, migration, data reset, or database write was
performed when preparing this package.
