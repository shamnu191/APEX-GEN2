# APEX GEN2 0271 — DigitalOcean update

Complete 0271 application prepared locally. No deployment performed. Preserve the existing one application, two independent workspaces and two databases.

| Workspace | Connection | Migration head |
| --- | --- | --- |
| Healthcare cloud — defaultdb | DATABASE_URL | `20261205_0270_booked_staging` |
| Healthcare local | DATABASE_URL | `20261205_0270_booked_staging` |
| Sierra Life — apex_sierra_life | SIERRA_LIFE_DATABASE_URL | `life_0013_notice_state` |

Relative to 0267, Healthcare includes two forward-only revisions: `20261205_0268_booking_invoice` and `20261205_0270_booked_staging`. Previously packaged migration scripts remain unchanged. Sierra Life has no new migration. The actual production revision is unknown. Apply only pending revisions. The 0270 revision adds quantity/constraint changes, workflow-cycle backfill and staging relationships. Rehearse both database histories on separate restored copies before approval. Never stamp, reset, downgrade or delete history.

## Retain existing DigitalOcean settings

- Web service `apex-gen2`: repository `shamnu191/APEX-GEN2`, branch `main`, source `/`, root Dockerfile, port 8080, `gunicorn --config gunicorn.conf.py run:app`.
- Job `apex-db-migrations`: same source and **same release commit**, Before every deploy (PRE_DEPLOY), `python -m deploy.predeploy_gate --migrate`, `APEX_AUTO_MIGRATE=true` for the authorized job only.
- Keep `APEX_ENV=production`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, `APEX_TRUST_PROXY=true`, exact expected database names, APP_BASE_URL and existing encrypted database, signing, email, OAuth and storage configuration. Both service and job need their proper runtime settings. Preserve `apex-gen2-db` and both databases. No new components required.
- Readiness `/readyz`; liveness `/healthz`. `deploy/app.yaml.example` is a reference only, not a replacement for the live spec.
- Retain bounded timeouts: pool wait 30s, connect 15s, Sales PO request stages 55s, import SQL statement 20000ms, Gunicorn 600s. Existing environment overrides remain authoritative. These settings do not change provider limits.
- The notification reconciliation fix remains: combined application with signed internal transport, sanitized STOP diagnostics, committed checkpoints and no historical email submission.

## Release procedure

1. Audit the database pair using the matching release (`python -m deploy.predeploy_gate --audit`). Back up both databases independently and rehearse pending migrations against restored copies. Verify allocation, booking, invoice and holding quantity invariants, notification reconciliation and both workspace identities.
2. Extract into a clean folder and use `APEX_GEN2` contents as the GitHub repository root. Preserve all historical migrations, exclude secrets and review changes. Publish the approved complete source to main. Intermediate builds need not be deployed individually.
3. Verify service and job use the same commit. Let the authorized PRE_DEPLOY job complete; never bypass it. A successful migration in one database is not undone if the other fails. On failure inspect STOP and both statuses using the matching source before retrying.
4. Verify readiness, both logins, Delivery Schedule outcomes/history, invoice links, booked staging, partial dispatch/return, notification state and physical/available/booked/held stock quantities.

See DIGITALOCEAN_DEPLOY.md for the complete configuration procedure. Offline checks are not proof of live migration or application correctness.
