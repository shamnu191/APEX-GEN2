# APEX GEN2 0224 — DigitalOcean deployment update

## Release scope

This is a **complete application** for the existing DigitalOcean deployment, not a patch overlay. Keep the one web service (`apex-gen2`), one approved PRE_DEPLOY job (`apex-db-migrations`) and the existing PostgreSQL cluster (`apex-gen2-db`). The application still hosts Sierra Healthcare and Sierra Life with **two separate business databases**. Do not add a third database, merge the two connections, or create a second booking ledger.

0224 retains the 0223 Excel strategy workflow and all earlier modules, and updates **Sierra Healthcare → Operations → Auto Allocation**:

- Partial booking may proceed for its **actually proposed quantity**, below the original Excel `Qty to Book` target, **only when the final allocation meets the user's Minimum PO Coverage threshold**. The original Qty to Book remains the target/ceiling; the unallocated difference is not silently reported as booked. Coverage uses the canonical current PO remaining quantity.
- Mixed Excel uploads retain ineligible/skipped lines for explanation and allow **Review Eligible Lines** to proceed with valid selected rows only. Deselect and shortfall behavior must respect the shared-stock FEFO budget and permissions.
- Visible batch allocation groups the **same PO line, Item and printed Batch Number**, preserving all exact receipt/source/location identities underneath. Conflicting manufacture/expiry dates are shown as **Multiple Dates — See Location Allocation**, not arbitrarily merged into a false date.
- Current-page, proposed and committed downloads expose **PO Line Allocation**, **Batch Allocation** and **Location Allocation** worksheets. Each actual physical source remains traceable in the location sheet. Totals must reconcile; committed reports use saved booking allocations rather than fresh stock guesses.
- Existing Draft save (no stock reservation), final locked FEFO recheck, atomic canonical booking, and duplicate-reservation protections remain in use. Sierra Life's business implementation is unchanged.

No new runtime dependency or schema migration is introduced by 0224. Source checks are not a substitute for tests on real restored databases.

## Database connections and migration heads

| Workspace | Existing database | Migration profile | Included source head |
| --- | --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` → `defaultdb` | `HEALTHCARE_MIGRATION_PROFILE=cloud` / `SIERRA_HEALTHCARE/migrations_cloud` | `20261125_0222_expired_return` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` → `apex_sierra_life` | `SIERRA_LIFE/migrations_life` | `life_0011_proposal_terms` |

**0224 has no new migration.** All packaged migration scripts and hash manifests remain identical to 0223. If production has not yet applied the forward-only 0222 Healthcare migration (or an earlier one), its existing job may still have migration work. Source head is not proof of what the live databases have applied. Never stamp, reset, delete, downgrade or substitute credentials to bypass a migration check.

## Keep current DigitalOcean configuration

1. Retain web `apex-gen2`, PRE_DEPLOY job `apex-db-migrations`, cluster `apex-gen2-db`, existing GitHub branch (`main`), deployment triggers, domains, disk/storage integrations and component sizing.
2. Preserve encrypted `DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, `APP_BASE_URL`, existing OAuth/email/Spaces configuration and signing keys. Retain the verified exact `HEALTHCARE_EXPECTED_DATABASE=defaultdb` and `LIFE_EXPECTED_DATABASE=apex_sierra_life` where already correct.
3. Keep `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, and `APEX_TRUST_PROXY=true`. The approved PRE_DEPLOY job command remains `python -m deploy.predeploy_gate --migrate`, **with `APEX_AUTO_MIGRATE=true` on that job**. Web startup remains read-only; it must not migrate in application workers.
4. `deploy/app.yaml.example` is **reference-only** and intentionally defaults its example job to a safe read-only `--check`. **Do not overwrite the live DigitalOcean App spec with that example** or change your active migration job to it.

### Existing timeout settings (preserved)

| Variable | Packaged default |
| --- | ---: |
| `DB_POOL_TIMEOUT` | 30 seconds |
| `DB_CONNECT_TIMEOUT` | 15 seconds |
| `APEX_IMPORT_UPLOAD_SECONDS` | 55 seconds |
| `APEX_IMPORT_VALIDATE_SECONDS` | 55 seconds |
| `APEX_IMPORT_CONFIRM_SECONDS` | 55 seconds |
| `APEX_IMPORT_EXPORT_SECONDS` | 55 seconds |
| `APEX_IMPORT_DB_STATEMENT_MS` | 20,000 milliseconds |
| `GUNICORN_TIMEOUT` | 600 seconds |

These settings do not bypass DigitalOcean's upstream limits, upload size limits, or booking/stock concurrency validation. Avoid increasing process memory or worker concurrency without separately verifying database pool capacity.

## Safe release procedure

1. Back up **both independent production databases**, and test restoration to isolated databases. Rehearse any pending Healthcare migrations on the correct restored copy. Preserve all production receipts, holds, bookings and stock history.
2. In a Python environment with all dependencies installed, run `python -m deploy.predeploy_gate --source-only`. Then, with only authorized connections, run `python -m deploy.predeploy_gate --audit` to inspect real migration state and identities. Resolve blockers before approving the release.
3. Extract this ZIP. Copy the **contents of `APEX_GEN2/`** to the root of a clean, up-to-date working copy of `shamnu191/APEX-GEN2` containing `Dockerfile`, `requirements.txt`, `run.py` and `gunicorn.conf.py`. Review the entire diff. Do not commit `.env` or private credentials.
4. Run the full Flask/PostgreSQL and browser regression tests against the restored Healthcare and Sierra Life databases before releasing. Test 0224 partial coverage, skipped lines, batch aggregation with conflicting MFG/EXP, all three report sheets and reconciled totals, stock locks, concurrent changes and old drafts, as well as manual Booking and ASN Booking.
5. After your own approval, push the reviewed source to `main`. Keep the live approved migration job and web settings unchanged. Monitor migration job completion, application startup and readiness before sending traffic.
6. After deployment, verify `/readyz`, authorized login and workspace switching; Stock Availability, Expired Stock and Expired Return; Excel FEFO previews, draft reopening, direct Confirm & Book; all three batch report sheets and committed snapshots; and Sierra Life isolation.

## Verification boundaries

This packaging action does **not** deploy, run live database migrations or change production data. Archive, syntax and migration-manifest checks are offline checks only. Docker startup, live PostgreSQL tests and transaction/concurrency correctness must be verified on a restored database and during release acceptance. See `DIGITALOCEAN_DEPLOY.md` for the detailed two-database migration and cutover precautions.
