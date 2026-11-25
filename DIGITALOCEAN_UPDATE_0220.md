# APEX GEN2 0220 — DigitalOcean deployment update

**Release:** 25 November 2026. **Package:** complete application source for the existing DigitalOcean App Platform deployment, not a patch. Does not deploy or connect to production databases.

## What changed in 0220

- Sierra Healthcare: existing placed external-supplier PO lines documented by exact amendment/Order Request records may now be confirmed without a separate amendment email or issuance action. Initial PO communication and Sierra Life department routing remain unchanged. Missing or inconsistent provenance is still blocked.
- Existing canceled eligible item re-add, Full PO Ready quantity/date staging and separate Ready parent/reference behavior remain intact.
- Historical display references: Inventory `INV-` appears as `INT-` only for Inventory; Operations-origin `WHH-` appears as `OH-` only with canonical origin evidence. Warehouse `WHH-`, invoice references and stored keys/counters remain unchanged. Searches retain actual record IDs, and ambiguous visible suffixes do not merge records.
- Sierra Life app runtime remains unchanged except restored production timeout defaults common to both workspaces.

## Database migration status

| Workspace | Existing environment variable | Packaged head |
|---|---|---|
| Sierra Healthcare | `DATABASE_URL` | `20261124_0217_inplace_holds` (`HEALTHCARE_MIGRATION_PROFILE=cloud`) |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `life_0011_proposal_terms` |

**No new migration in 0220.** The original cloud/local and Life histories and integrity manifests are byte-identical to the verified 0219 DigitalOcean package. The existing PRE_DEPLOY job will be a no-op when both production databases are already at these heads. If older, it may have pending migrations from earlier releases. Do not stamp revisions, reset databases, or edit historical migration scripts.

## Keep the existing components and secrets

- Web Service: `apex-gen2`, using `gunicorn --config gunicorn.conf.py run:app`, HTTP port 8080, readiness `/readyz` and liveness `/healthz`.
- PRE_DEPLOY job: `apex-db-migrations`, using the existing reviewed `python -m deploy.predeploy_gate --migrate` command and `APEX_AUTO_MIGRATE=true` on **the job only** (if this is already your approved setup). Do not enable it globally on the web service.
- PostgreSQL: retain Healthcare `defaultdb` and Life `apex_sierra_life` on the existing managed cluster. The ZIP does **not** recreate databases, migrate Factory history, or reset data.
- Keep existing encrypted database URLs, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, email/OAuth tokens, Spaces settings and any approved environment variables. Keep `APEX_ENV=production`, `APEX_TRUST_PROXY=true`, `HEALTHCARE_MIGRATION_PROFILE=cloud`, and the verified `HEALTHCARE_EXPECTED_DATABASE` / `LIFE_EXPECTED_DATABASE` values.

### Timeout configuration retained from 0219 DigitalOcean

| Setting | Default |
|---|---|
| Excel upload, validate, confirm and export request budgets | 55 seconds each (bounded) |
| Per-statement import SQL timeout | 20,000 ms default (bounded) |
| SQLAlchemy database pool wait | 30 seconds |
| PostgreSQL connection timeout | 15 seconds |
| Gunicorn worker timeout | 600 seconds |

Those settings do not bypass upstream HTTP request limits, memory constraints or PostgreSQL locks. Do not set them to unlimited values. The configuration example lists the optional environment variables; the source defaults also include these values.

## Safe release procedure

1. Back up **both** databases separately and verify the backups. Record the current production Alembic revisions before deployment. Avoid user writes during schema-changing releases.
2. Extract the ZIP into a *new clean folder*. Its `APEX_GEN2` directory is the repository root and contains `run.py`, `Dockerfile`, `requirements.txt`, `gunicorn.conf.py`, `apex_runtime`, `SIERRA_HEALTHCARE`, `SIERRA_LIFE`, and `deploy`.
3. Review the diff in your GitHub checkout, including deletion of tracked obsolete files. Do not copy a ZIP as a ZIP into the repository, leave old migrations from a different release mixed in, overwrite `.env` secrets, or delete `.git`.
4. Push the reviewed complete 0220 source to the existing `main` branch **only when ready to deploy**. DigitalOcean uses that branch for the existing App Platform build; no new component is required.
5. Inspect build logs, the migration job log, then Web Service startup logs. The job should report no pending schema work when both databases are current. Confirm `/readyz` succeeds.
6. After successful deployment, verify both workspace sign-ins, Procurement: save addition → Pending Orders → confirm quantity (without amendment email), Ready staging, Inventory `INV`→`INT` display and Warehouse/Operations `WHH`→`OH` distinction, record links, Excel exports, and original persisted reference values.

## What was verified during packaging

Migration manifest checks, the code's static Python/Jinja/JavaScript syntax, retention of all 0219 runtime files, and the final ZIP integrity were reviewed. The source's own `docs/verification_0220` report states 275 selected tests passed (10 new 0220 cases); that selected test suite was **not** independently rerun against production in this packaging session. Docker startup, DigitalOcean deployment, production database migrations, and live email integrations were not performed here.

For the detailed original migration and environment safeguards see `DIGITALOCEAN_DEPLOY.md`.
