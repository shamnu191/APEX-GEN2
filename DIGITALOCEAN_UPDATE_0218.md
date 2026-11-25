# APEX GEN2 0218 — DigitalOcean deployment update

## Complete release
This ZIP includes **one complete APEX GEN2 application**, not a patch. It preserves both `SIERRA_HEALTHCARE` and `SIERRA_LIFE`, their isolated PostgreSQL connections, every runtime module, templates and static assets, all migration directories and immutable manifests, the existing Docker/Gunicorn run configuration, and the existing PRE_DEPLOY migration job. It is based on the supplied `APEX_0218_Expired_Inventory_ASN_Staff_Fix_Complete(1).zip`.

## 0218 changes
- Expired inventory batches no longer contribute to **normal, operational Physical On Hand** in Inventory, Summary, Item Analysis, Warehouse location displays or related current-stock reports/exports. Current physical history, occupied locations, expired stock, holdings and true clearance continue to exist until authorized physical removal.
- Expired Stock remains the correct location for expired batches and their physical clearance. Expiring does **not** automatically release an ASN booking, a manual Warehouse/Operations Holding, a historical allocation or an actual warehouse position.
- Authorized Staff can create ASN bookings across Sales Areas using explicit ASN action permissions. PO and line identifiers retain leading zeros. The canonical Sales PO remaining quantity controls ASN creation; physical stock selection is a separate FEFO allocation step. Restricted Sales viewers remain scoped.
- The 0218 source introduces **no new Alembic revision**, and Sierra Life business code and migration trees remain unchanged from 0217.

## Release migration heads
| Target | Required profile | Packaged source head |
|---|---|---|
| Healthcare DigitalOcean (`defaultdb`) | `HEALTHCARE_MIGRATION_PROFILE=cloud` | `20261124_0217_inplace_holds` |
| Healthcare local | `HEALTHCARE_MIGRATION_PROFILE=local` | `20261124_0217_inplace_holds` |
| Sierra Life (`apex_sierra_life`) | independent Life migration tree | `life_0011_proposal_terms` |

**Important:** "No new 0218 migration" means no schema revision above these heads. If the live databases are behind 0217, the already configured `apex-db-migrations` job may still apply older pending migrations. The real database state must be audited; do not stamp revisions.

## Production packaging differences from the uploaded local ZIP
- Restores the **0212/0217 DigitalOcean timeout implementation**, which the supplied 0218 source reverted: `DB_POOL_TIMEOUT=30` seconds, `DB_CONNECT_TIMEOUT=15` seconds; all four Sales PO Excel request stages default to 55 seconds, and the import SQL statement budget defaults to 20,000 ms. The affected historical-opening modules in both workspaces are restored to their byte-for-byte 0217 DigitalOcean versions; they had no other 0218 changes. Each remains bounded and configurable; none bypasses DigitalOcean request/proxy limits.
- Restores the existing job's example component name, `apex-db-migrations`, and the timeout settings in the reference app spec. The reference file is **not** a replacement for your existing live app spec.
- Corrects the Docker/pre-deploy release label from 0155 to 0218 and refreshes the deployment guide with the actual migration heads; **no migration scripts or immutable manifests are altered**.
- Removes development-only test artifacts, verification reports, cache and obsolete local release guides from the production distribution. Retains `APEX_UPDATE.bat`, `apex_runtime/safe_update.py`, `tools/update_apex.py`, and their startup guidance for local workflows.

## Existing DigitalOcean components — no changes required
1. `apex-gen2`: Web Service running `gunicorn --config gunicorn.conf.py run:app`, port `8080`, readiness `/readyz` and liveness `/healthz`.
2. `apex-db-migrations`: existing **Before every deploy (PRE_DEPLOY)** job. Use its already authorized `python -m deploy.predeploy_gate --migrate` only when job-level `APEX_AUTO_MIGRATE=true` was intentionally enabled; otherwise use `--check`/`--audit` to inspect the databases.
3. `apex-gen2-db`: existing managed PostgreSQL with **separate** Healthcare and Life databases. Do not drop, rename or recreate either database.

Maintain the existing application-level encrypted `DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, signing/federation keys, OAuth/mail credentials and Spaces storage settings. Keep `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true` and the **real checked** `HEALTHCARE_EXPECTED_DATABASE` and `LIFE_EXPECTED_DATABASE`. Use the same deployment source revision for the job and web service. This release does not require new environment variables.

## Deploy from GitHub
1. Make separate restorable backups of **both** business databases before the update. Do not include backups or `.env` secrets in the repository.
2. Extract into a clean working directory. Copy **the contents of `APEX_GEN2/`**, including `SIERRA_HEALTHCARE`, `SIERRA_LIFE`, `apex_runtime`, `deploy`, both migration trees, manifests and runtime assets, into the repository root (not an extra `APEX_GEN2` subdirectory). Review Git changes. Remove obsolete tracked files only after review, especially old migration collisions; never delete applied migration history.
3. Run offline source validation: `python -m apex_runtime.migration_integrity`. With production env and appropriate connectivity, run the **read-only** `python -m deploy.predeploy_gate --audit` and verify both database targets, migration profiles and pending revisions.
4. After approval and backups, push the complete reviewed update to the configured GitHub deployment branch (`main` in the known original setup). DigitalOcean builds Docker, runs its existing pre-deploy job, and starts the new web service after checks. If any check fails, inspect logs rather than forcing a stamp/reset/rollback.
5. Verify `python -m deploy.predeploy_gate --check` (read-only), both workspace logins, Factory integration, current stock vs Expired Stock, exact warehouse racks and held/allocated quantities, ASN manual/Excel create/allocate, Staff permissions across areas, Sales-only scoping, Delivery Schedule, and Excel/PDF outputs.

## Verification scope
The source's own 0218 implementation report says **481 distinct cases: 464 passed, 7 pre-existing legacy reset failures, 10 skipped**; all 37 newly added 0218 cases passed. This is **upstream report evidence**, not a new run against your production database. Offline packaging syntax/integrity checks are recorded separately in the accompanying response. No production Docker build, live data migration, upload performance/throughput test, GitHub push or DigitalOcean deployment was performed when preparing this ZIP.

For additional safety and historical lineage details, read `DIGITALOCEAN_DEPLOY.md`.
