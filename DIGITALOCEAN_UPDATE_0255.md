# APEX GEN2 0255 — DigitalOcean deployment update

This ZIP contains the **complete APEX GEN2 application**. Copy the **contents of `APEX_GEN2/`** into the root of the reviewed GitHub repository, not the outer folder. It is not a delta patch. Nothing in this ZIP changes your DigitalOcean resources or production database by itself.

## Existing architecture — preserve exactly

- ONE Flask application running in the existing DigitalOcean web component `apex-gen2`.
- TWO independent workspaces and TWO centralized PostgreSQL business databases. No per-module databases.
- **Sierra Healthcare:** `DATABASE_URL` -> `defaultdb`; cloud migration profile `HEALTHCARE_MIGRATION_PROFILE=cloud`; target head `20261202_0255_notice_state`.
- **Sierra Life:** `SIERRA_LIFE_DATABASE_URL` -> `apex_sierra_life`; independent Life migration history; target head `life_0013_notice_state`.
- Retain `apex-db-migrations` (PRE_DEPLOY) and the existing `apex-gen2-db` PostgreSQL cluster, data, BIGINT IDs and FKs, credentials, instance size, email configuration, OAuth, Spaces, signing keys and existing services.
- Local Healthcare migration head is also `20261202_0255_notice_state`; never replace the cloud history with local migrations.

## What is new in 0255

- Healthcare has a new forward migration `20261202_0255_notice_state`, after `20261202_0254_ship_invoice`.
- Sierra Life has a new forward migration `life_0013_notice_state`, after `life_0012_stock_lifecycle`.
- Both migrations add indexed action-state fields to existing Notification records and reconciliation cursors to existing Users. They do **not** create a separate business database.
- Existing Notification / action-required workflows and small fading reminders now use the new indexed state; email notifications use immediate best-effort delivery after commit (no historical email replay during reconciliation).
- The authorized pre-deploy `--migrate` job now runs resumable, bounded Notification-state reconciliation for **both** workspaces after successful schema checks. Its checkpoints commit independently. A partial failure stops the deployment; review its logs and each database's actual state before retrying. This step can take additional time with existing notification history.

## Before release

1. **Back up both actual production databases separately** (`defaultdb` and `apex_sierra_life`). Verify that the backups can restore and preserve the data.
2. Review the actual production revision/identity for each independent database using `python tools/production_audit.py` (read-only) in the approved environment. The included source head is **not** evidence that production is already migrated.
3. Rehearse pending cloud Healthcare and Life migrations and Notification-state reconciliation on independently restored copies. Check the current statuses, permissions, outstanding actions and the reconciled count.
4. Keep encrypted `DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, and configured name checks (`HEALTHCARE_EXPECTED_DATABASE=defaultdb`, `LIFE_EXPECTED_DATABASE=apex_sierra_life`) unchanged.
5. Keep the existing, authorized PRE_DEPLOY job command:

   ```bash
   python -m deploy.predeploy_gate --migrate
   ```

   The migration job must retain `APEX_AUTO_MIGRATE=true`. Normal Gunicorn startup calls the **read-only** `--check` gate. **Do not replace the live app spec with `deploy/app.yaml.example`; it is a reference, and its PRE_DEPLOY job deliberately shows `--check` with `APEX_AUTO_MIGRATE=false` until explicitly authorized.**
6. Preserve your existing import and database timeout configuration. The source defaults are 30 seconds for DB pool wait, 15 seconds for connection establishment, 55 seconds for Excel import stages, and 600 seconds for Gunicorn worker timeout. Preserve the `DB_POOL_SIZE=2`, `DB_MAX_OVERFLOW=1`, one-worker/four-thread sizing already approved for your container.
7. Review the complete source changes in GitHub. Push the approved application to `main` only after the backup and rehearsal. Do not commit `.env`, passwords, production dumps or credential files.

## After deployment

- Check the **PRE_DEPLOY job** for successful Healthcare and Life migrations, schema verification and **both** Notification reconciliation summaries.
- Verify `/readyz` and the two workspace login/home screens before allowing normal business traffic.
- Check **Notification bell**, Action Required, fading reminders, action counts and direct module links for each role. Confirm completed actions disappear and permissions do not expose unrelated tasks.
- Trigger one **new** authorized notification email and confirm SMTP delivery, without replaying old notifications. Immediate best-effort SMTP does not guarantee delivery if the email provider or process fails.
- Verify Sales PO Excel upload, ASN, Procurement, Inventory, Holdings, and Factory workflows after the schema change.

## Release verification scope

The ZIP preparation checks source syntax (Python/Jinja/JavaScript), schema history references, 522 migration-manifest hashes, essential runtime files and archive integrity. These are **offline source checks**, not a Docker build or a real PostgreSQL migration test. Actual production migration, new mail delivery, and browser interaction are **not** performed by packaging.

The archive intentionally excludes tests, caches, diagnostics and verification reports. It retains required application modules and operational maintenance commands (including `tools/reconcile_notifications.py`). No application business code, migrations, or migration hash manifests were edited to produce this release.

For additional detail, see `DIGITALOCEAN_DEPLOY.md` inside this ZIP.
