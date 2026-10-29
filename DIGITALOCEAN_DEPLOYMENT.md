# APEX GEN2 0112 - Cloud 0099-lineage compatibility package

**Deployment readiness: staging only until a migration rehearsal passes on a restored cloud backup.**

- Current confirmed production revision (29 October): `20261026_0099` = Historical Order Openings.
- All 99 already-applied migration scripts from the last working DO 0099 build retained **byte-for-byte**.
- The alternate 0088-0099 migration branch found in the 0112 candidate is **not** included.
- Added nine pending revisions for Durable Import through Supplier Response as `20261029_0100_import` ... `20261029_0108_response`.
- Migration schema-operation bodies in all nine new revisions are unchanged; their `revision`/`down_revision` metadata alone is reparented.
- Existing `DATABASE_URL` / PostgreSQL, Gunicorn, HTTPS and optional Spaces settings are retained.
- The `deploy.predeploy_gate` startup check strictly verifies one migration chain and checks existing database schema **read-only**, failing closed on unknown states.
- Automatic Alembic upgrade remains configured at Gunicorn startup; therefore **DO NOT PUSH TO PRODUCTION until tests have passed on a separate restored copy**.

## Important local GitHub cleanup

Copying the ZIP on top of an existing repository is **not enough** because stale migration files persist.
After saving a Git commit/backup of the repo, replace the complete LOCAL `migrations/versions` directory with this ZIP's `migrations/versions` directory.
Keep the repository `.git`, local `.env` and all production PostgreSQL data untouched. Do not run the old V5 deploy-manager migration-preservation mode for this one-time lineage correction.
Review GitHub Desktop changes before pushing.

**Never** delete, stamp, reset, downgrade, truncate, or recreate production database tables to resolve an Alembic collision.

## Verification prerequisites

1. Back up the full production PostgreSQL database and ensure restore is possible.
2. Restore it into an ISOLATED TEST PostgreSQL database (never connect staging tests to production).
3. Test all nine forward migrations, inspect SQL output and test login, Inventory, Warehouse, Delivery Requests, Operations/Imports and Supplier responses.
4. If any failure occurs, repair the source; do NOT bypass the read-only predeploy check.
5. Only then replace the existing GitHub working-tree application files, with the migration-folder cleanup described above, and push to deploy.

Run command remains in `DIGITALOCEAN_RUN_COMMAND.txt`. No production deployment or production DB access performed in preparation of this ZIP.
