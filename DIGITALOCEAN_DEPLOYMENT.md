# APEX GEN2 — Historical Remaining — DigitalOcean-compatible release

## Scope and migration continuity

Source: `APEX_GEN2_0098_HISTORICAL_REMAINING_CANDIDATE(1).zip`.

**Production compatibility baseline:** the previous 0098 DigitalOcean-ready package
`APEX_GEN2_0097_HOLDING_STAFF_SALES_DIGITALOCEAN_COMPAT_0098.zip`, which is
based on the original 0088 multi-batch / 0089 PO-Ready / 0090 Hospital Master
branch used by the cloud (previously confirmed at `20261020_0090`).

The incoming Historical Remaining candidate reused revision ID `20261025_0098`
that already belongs to Physical Holdings on this production branch. To avoid
rewriting previous migration files, its additive new-tables migration was
rebased **only** as `20261026_0099_historical_order_openings.py`:

- Revision: `20261026_0099`
- Down revision: `20261025_0098`
- Total migration files: 99 (all prior 98 scripts byte-for-byte unchanged)
- Latest head: `20261026_0099` (one head)

The new 0099 migration defines six new historical opening/import/matching
history tables with BIGINT IDs and FKs, without inserting, deleting, or
rewriting existing Orders, Shipments, Invoices or Inventory rows.
It is forward-only (no automatic destructive downgrade).

## Feature summary

Adds **Operations → Order Tracking → Upload Excel** historical Remaining preview
and confirmation, with administrative review of existing invoice matches and
commitment quantities. New app code, templates and JS/CSS have been merged into
the previous DigitalOcean-ready baseline without dropping the prior physical
warehouse holding, Staff/Sales, sidebar, and multi-batch compatibility changes.
See the source candidate's `00_READ_FIRST_0098_HISTORICAL_REMAINING.md` for
functional usage and limitations; the actual migration in this package is **0099**.

The temporary 12-receipt MW Legacy Recovery admin screen was not present in the
previous baseline or incoming source and is NOT included here.

## DigitalOcean configuration and deployment safety

- Runtime: Python `python-3.12.13`.
- Existing Gunicorn run command is unchanged; see `DIGITALOCEAN_RUN_COMMAND.txt`.
- DigitalOcean-managed PostgreSQL `DATABASE_URL` (psycopg3) is mandatory.
- The original HTTPS proxy handling, runtime secrets protection and optional
  DigitalOcean Spaces product images remain.
- Gunicorn calls the read-only preflight in `app/core/predeploy_db_safety.py`,
  so even a production-only sync that retains a stale `tools/` folder will use
  the new 99-migration safety manifest.
- **Only if the preflight passes** Gunicorn executes `flask --app run.py db upgrade`.
- The preflight rejects both an incompatible 0088–0090 history and any leftover
  differently numbered 0098 migration files copied into the GitHub repository.
- The check also rejects partial/pre-existing historical opening tables at
  a revision below 0099.

Current configured run command:

```
gunicorn --worker-tmp-dir /dev/shm --bind 0.0.0.0:${PORT:-8080} --workers ${GUNICORN_WORKERS:-1} --threads ${GUNICORN_THREADS:-4} --timeout ${GUNICORN_TIMEOUT:-600} run:app
```

## Deployment gate — MUST perform before production push

1. Confirm the actual current cloud revision by `flask --app run.py db current`;
   the earlier confirmed revision was 0090, but may have advanced since.
2. Make a fresh, verified full PostgreSQL dump and keep the prior GitHub commit.
3. Restore the production dump into a truly **isolated staging PostgreSQL** DB
   (separate credentials, notifications/email disabled), then run the preflight
   and migration there. Confirm it reaches `20261026_0099` and test app login,
   Order Tracking, existing invoices, analytics and affected warehouse flows.
4. Review real business conditions, including existing invoice matching,
   cancellation, correction, concurrent imports and a large sample workbook.
   The incoming candidate itself was not production-accepted or cloud-tested.
5. Update the current local GitHub repository code (never delete `.git`).
   **Ensure the migrations/versions folder contains exactly the 99 supplied
   files, not stale old migration variants**. Only remove obsolete local code
   files; never drop/reset production database objects.
6. Commit and push to the DigitalOcean-connected branch after staging acceptance;
   verify migration output and live ERP behavior.

`gunicorn.conf.py`, `app/core/predeploy_db_safety.py` and
`app/core/migration_fingerprints.json` all must be kept in the pushed repo.
When manually replacing files, also replace `tools/predeploy_db_safety.py` and
`tools/migration_fingerprints.json`. A strict V5 deploy-manager sync may retain
its old tools files, but the Gunicorn startup now uses the *in-app* checker.

**This ZIP is a deployment candidate, not authorization to migrate live data.
Offline checks cannot prove live-data compatibility or import correctness.**
