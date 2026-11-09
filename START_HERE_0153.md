> DigitalOcean package note: use DIGITALOCEAN_DEPLOY.md for deployment and migration-profile selection. This retained feature/local guide predates the cloud packaging changes. Verification reports and test fixtures are intentionally not included in the distribution.

# APEX GEN2 0153 setup and safe migration procedure

## What changed from 0152

You now run ONE application from the Apex root. The two source folders remain so Healthcare and Life business functionality can evolve independently. They are not two servers. Use one root `.venv`, one root `.env`, one `RUN_APEX.bat`, and one browser address.

Keep your existing PostgreSQL databases. For DigitalOcean, retain the existing encrypted variables exactly:

| Variable | Existing database |
| --- | --- |
| `DATABASE_URL` | `defaultdb` — Healthcare |
| `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` — Life |

These two databases already exist. Do not recreate them. No database URL or password is included in this download.

## Local Windows setup

1. Extract the complete ZIP to one new application folder, for example `C:\Users\Documentation\Desktop\Scripting\ERP\Apex`. Keep the existing source folder and backups available until verification completes. Do not mix selected old files with this build.
2. Run `SETUP_APEX.bat`. It installs the unchanged requirements into the root `.venv`. It does not create/migrate/copy/reset a database.
3. Put `.env` in the SAME folder as `RUN_APEX.bat`, `run.py`, and `requirements.txt`. Start with your existing settings, using `.env.example` only as a field-name reference. The files inside the two source folders are not loaded.
4. Set `DATABASE_URL` to your existing LOCAL Healthcare database and `SIERRA_LIFE_DATABASE_URL` to your existing LOCAL Life database. If your old local file used `HEALTHCARE_DATABASE_URL`, move that exact local connection value to `DATABASE_URL`. Do not use production connections for local tests.
5. Keep the existing `SECRET_KEY` and `INTERCOMPANY_SIGNING_KEY`. Retain `FEDERATION_SERVICE_KEY` if you already use it; otherwise a distinct internal key is derived from the existing application secret. To preserve the old Life session-signing setting, put its previous `SECRET_KEY` value in `LIFE_SECRET_KEY`; otherwise the application derives a separate Life cookie key. Never put secrets in a command, screenshot, report or ZIP.
6. Preserve existing mail, OAuth, timezone and storage settings in that root `.env`. Healthcare still accepts `PRODUCT_IMAGE_STORAGE_DIR`; explicit separate storage overrides are `HEALTHCARE_PRODUCT_IMAGE_STORAGE_DIR` and `LIFE_PRODUCT_IMAGE_STORAGE_DIR`. Existing uploaded files must remain on their corresponding persistent storage. There is no automatic file or stock copy.
7. Local `APP_BASE_URL=http://127.0.0.1:5000`. Port 5001 and separate Healthcare/Life origins are no longer needed by this combined runtime.
8. Open Command Prompt in the Apex root and run:

```bat
RUN_APEX.bat --check
```

If it reports pending migrations, use the explicit checks and previews below. If schemas are current but Factory cutover is incomplete, use the Factory section. A successful migration does not itself transfer historical Factory records.

## Read-only database checks

```bat
".venv\Scripts\python.exe" tools\database.py healthcare check
".venv\Scripts\python.exe" tools\database.py life check
".venv\Scripts\python.exe" tools\database.py healthcare status
".venv\Scripts\python.exe" tools\database.py life status
```

These report the actual database name, current database user, server address, stored workspace identity, applied revision, independent source head, pending revisions and required-column readiness. They do not print credentials or full URLs. Healthcare and Life have different valid Alembic lineages; their heads must NOT be made equal.

0153 retains Healthcare head `20261107_0151_federation` and Life head `life_0009_central_scope`. All existing revision files are preserved. An already-current 0152 database requires no new schema revision for this build.

Unknown revisions, wrong workspace identities, untagged nonempty Life databases, missing required columns at the current head, or a wrong optional expected-database setting stop the tool. Never use `stamp`, delete migration rows, or reset either database to bypass an error.

## Explicit, reviewed migrations

Stop ordinary ERP writes for the target and take the normal database backup first. Use a new review filename each time. Preview is read-only and refuses to overwrite an existing review file.

For Life:

```bat
".venv\Scripts\python.exe" tools\database.py life preview --file life-schema-review.json
```

Review its actual `database`, `identity`, `revisions`, `pending`, and `source_heads`. Copy the printed `sha256` only after checking the target. Then, replacing BOTH placeholders with the reviewed values:

```bat
".venv\Scripts\python.exe" tools\database.py life apply --file life-schema-review.json --confirm REVIEWED_SHA256 --expected-database YOUR_ACTUAL_LOCAL_LIFE_DATABASE
".venv\Scripts\python.exe" tools\database.py life verify
```

For Healthcare, only if its own check reports pending revisions:

```bat
".venv\Scripts\python.exe" tools\database.py healthcare preview --file healthcare-schema-review.json
".venv\Scripts\python.exe" tools\database.py healthcare apply --file healthcare-schema-review.json --confirm REVIEWED_SHA256 --expected-database YOUR_ACTUAL_LOCAL_HEALTHCARE_DATABASE
".venv\Scripts\python.exe" tools\database.py healthcare verify
```

Apply rechecks the original review and source fingerprint, actual database name and workspace, and obtains a per-database advisory migration lock. An opposite workspace manifest or stale review is rejected. No table reset, stamp, automatic history copy or downward migration occurs.

## Reviewed Factory history transition

An existing verified cutover in the configured Life database is preserved; upgrading source does not erase it. Do not reimport historical records into an already-live Factory just to clear an unrelated error.

For a database pair which has not completed cutover, keep both workspaces quiescent and set `INTERCOMPANY_AUTODELIVER=false` for maintenance. Verify both schemas first. Resolve outstanding integration deliveries before creating the review.

```bat
".venv\Scripts\python.exe" tools\factory_transition.py audit
".venv\Scripts\python.exe" tools\factory_transition.py plan --file factory-review-0153.json
".venv\Scripts\python.exe" tools\factory_transition.py validate --file factory-review-0153.json
```

Read the JSON locally. It contains business-history review data, so store it securely and do not include it in the application ZIP. Confirm:

- Both database instance identities and the eligible Sierra Healthcare PO IDs.
- All order/line/response/confirmation/quantity-decision/Ready/dispatch/batch counts and fingerprints.
- Factory identity and supplier-scope grants for the initial cutover.
- Receipt acknowledgement counts.
- Relevant Factory audit/notification history and linked task threads. These are preserved as a read-only historical archive in Life Audit History; the original actionable tasks and original audit records remain in Healthcare. Generic tasks without a reliable Factory relationship are not guessed or copied.
- `source_records_deleted: 0` and `healthcare_stock_copied: false`.

Apply using the NEW plan digest:

```bat
".venv\Scripts\python.exe" tools\factory_transition.py apply --file factory-review-0153.json --confirm REVIEWED_PLAN_DIGEST
```

Apply verifies the entire reviewed source, pins the database pairing, locks PO records while producing transactional outbox events, delivers them through the authenticated integration, and reconciles mapped relationships, quantities, statuses and receipt acknowledgements before committing the cutover marker. A pre-cutover verification failure leaves Life business pages blocked and retains source records. Do not edit hashes or create an empty plan to hide missing mappings.

If events were queued but delivery failed, retain the SAME review file, correct the reported cause and use:

```bat
".venv\Scripts\python.exe" tools\factory_transition.py retry --file factory-review-0153.json --confirm REVIEWED_PLAN_DIGEST
".venv\Scripts\python.exe" tools\factory_transition.py verify --file factory-review-0153.json --confirm REVIEWED_PLAN_DIGEST
```

`verify` performs reconciliation and may commit the cutover marker, so it also requires explicit confirmation. It does not copy missing order rows. `retry` delivers already-queued events; it does not create a new order snapshot. Older format-2 plans need a newly generated/reviewed format-3 plan before initial apply. Never reuse a digest from another computer or database pair.

After cutover, return `INTERCOMPANY_AUTODELIVER=true` and restart. Healthcare Admin → workspace access controls manages Life permissions and integration retries. Healthcare permission grants never silently become Life operational grants. Repeated verification does not overwrite newer Admin grants.

## Start and verify locally

```bat
RUN_APEX.bat --check
RUN_APEX.bat
```

Open `http://127.0.0.1:5000`, log in once, and use the existing workspace dropdown. Keep the launcher window open. Life is mounted under `/life`; all Life business sessions use its own engine. A disconnected Life database returns an error with Retry, with no Healthcare fallback. Healthcare can start when only Life is unavailable. An incomplete Life cutover blocks its business pages until reviewed reconciliation is complete.

If a brand-new LOCAL Healthcare database needs its first Admin, the existing interactive command is available through:

```bat
".venv\Scripts\python.exe" tools\healthcare_cli.py create-admin
```

Existing users must not be recreated. Clear ordinary browser page cache if needed; versioned assets update automatically. Server-stored personal table settings are retained. Local browser state now has workspace AND identity prefixes; unscoped old browser drafts are deliberately not loaded into the other workspace.

## Separately authorized DigitalOcean deployment — instructions only

No deployment, production connection or production migration was performed for this build.

After separate authorization and a verified backup/maintenance plan:

1. Keep ONE existing App Platform web component. Use the complete application root as its source directory. Use root `Procfile`/`Dockerfile` with `gunicorn --config gunicorn.conf.py run:app`.
2. Keep the existing encrypted `DATABASE_URL` for `defaultdb` and `SIERRA_LIFE_DATABASE_URL` for `apex_sierra_life`, with the managed cluster's TLS settings. Keep existing signing/OAuth/mail secrets. Do not create another app or another pair of databases.
3. Use one worker and four threads initially. Default per-process pools are two connections plus one overflow PER database (six maximum across the two pools per worker). Extra workers multiply those limits. Set `APEX_TRUST_PROXY=true` only behind the trusted single App Platform ingress proxy. Set `APP_BASE_URL` to the existing public HTTPS application origin.
4. There is no migration or cutover in container startup. In an authorized maintenance console, run `python tools/database.py healthcare check` and `python tools/database.py life check`. Confirm the ACTUAL database names match `defaultdb` and `apex_sierra_life`. These particular production identities were NOT checked by this local build.
5. If a schema needs migration, create a fresh preview as above. Only after reviewing it, use the corresponding explicit apply with `--expected-database defaultdb` or `--expected-database apex_sierra_life` and `--allow-remote`. This flag allows a remote target; it does not replace operational authorization or the digest check.
6. Verify both schema checks. If cutover is not already verified, keep operational writes stopped, audit/plan/validate the Factory transition, then explicitly apply with the reviewed digest and `--allow-remote`. Keep source history and review files for reconciliation. Do not reset, stamp or delete old Factory rows.
7. Confirm actual Admin and non-Admin access, both Factory queues, an authorized intercompany test flow, stock ownership, exports/PDFs, notifications and both switch animations before reopening normal writes. Only then enable ordinary delivery workers.
8. For a code rollback, stop writes, retain both databases and deploy a database-compatible build; do not point a legacy shared-database runtime at live independent Life records. A database rollback or cutback needs its own reviewed reconciliation plan.

Use `python tools/deliver_intercompany.py healthcare --limit 50` and the same command with `life` for explicitly bounded delivery recovery, or use the existing Healthcare Admin integration screen. These commands process durable queued events; they do not bypass source/destination ownership or idempotency checks.
