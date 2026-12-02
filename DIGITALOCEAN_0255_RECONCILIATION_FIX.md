# APEX GEN2 0255 - DigitalOcean notification reconciliation hotfix

## Purpose

Fixes the `apex-db-migrations` pre-deploy failure after both database migrations pass but Sierra Life notification reconciliation cannot validate the central Healthcare identity.

Root cause: The prior reconciliation tool used an isolated workspace Flask app, which has `APEX_COMBINED` enabled but lacks the signed in-process federation transport. Sierra Life permission checks call Healthcare identity endpoints and may fail with a relative integration origin. The production runtime already uses `create_application()` to install this transport.

## Files changed

- `tools/reconcile_notifications.py`: use `create_application(overrides=...)`, selecting the workspace app after both apps and the existing signed `LocalTransport` are registered. Keep `INTERCOMPANY_AUTODELIVER` disabled for both workspaces.
- `deploy/predeploy_gate.py`: retain the sanitized inner `STOP:` line when a reconciliation subprocess fails so the specific error can be diagnosed without exposing database credentials.

No business modules, schema migrations, models, SQLAlchemy connections, historical notification email delivery, or database records are modified by packaging. The normal authorized pre-deploy job remains `python -m deploy.predeploy_gate --migrate`. The existing independently owned Healthcare `defaultdb` and Sierra Life `apex_sierra_life` remain unchanged. IDs are retained for all records.

## Deployment

1. Back up both databases (the prior failed job may already have applied migrations).
2. Replace the GitHub repository application code with the contents of `APEX_GEN2` and review exactly the two patched Python files.
3. Keep the existing `apex-db-migrations` PRE_DEPLOY job and all of its environment variables.
4. Push the reviewed source to `main`, force a fresh build, then inspect the new commit hash in the deployment and job logs.
5. Verify that the pre-deploy job completes, both workspaces become ready, and Action Required queries return correctly. If it fails again, the job now includes the sanitized underlying notification reconciliation `STOP:` line.

## Testing limitations

Static Python compilation and archive integrity can be verified offline. This environment has no live PostgreSQL credentials or full Flask dependency set, so database-backed reconciliation and web-service startup must be tested before declaring production success. Do not use `alembic stamp`, reset a database, or disable the migration job.
