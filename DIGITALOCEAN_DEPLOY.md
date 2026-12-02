# APEX GEN2 0255 — DigitalOcean configuration

This complete release preserves the independent workspaces, Shipment Batch
corrections, immediate notification SMTP and approved universal Healthcare Invoice
workbook. One Notification bell now reads indexed pending state from existing
Notification records. The separate Action Required panel and its repeated global
scans are removed; fading reminders share the lightweight count coordinator.
Operational browser results remain stable until a deliberate user action.
The additive Healthcare head is `20261202_0255_notice_state` in both local/cloud
histories. The independent Sierra Life head is `life_0013_notice_state`.
Preserve the existing DigitalOcean pre-deploy job and its currently approved
`--migrate` command; do not replace the running App Platform specification
with the example file below.

The root run:app serves both independently configured workspaces. Preserve the existing App Platform application, web service, apex-db-migrations PRE_DEPLOY job, PostgreSQL cluster, encrypted variables, Gunicorn settings and connection pools. This package is prepared locally; no deployment is included.

## Read this before the first release

The retained local and historical GitHub cloud migration packages have different
historical migration chains. Some revision labels are reused. This package
retains BOTH histories, in separate directories, and never combines their
conflicting historical scripts in one Alembic tree.

| Target | Profile and directory | Current source head |
| --- | --- | --- |
| Existing DigitalOcean Healthcare lineage | `HEALTHCARE_MIGRATION_PROFILE=cloud`; `SIERRA_HEALTHCARE/migrations_cloud` | `20261202_0255_notice_state` |
| Existing local Healthcare lineage | `HEALTHCARE_MIGRATION_PROFILE=local`; `SIERRA_HEALTHCARE/migrations` | `20261202_0255_notice_state` |
| Independent Sierra Life | `SIERRA_LIFE/migrations_life`; separate `alembic_version_life` table | `life_0013_notice_state` |

The previously shipped Healthcare `20261202_0254_ship_invoice` revision follows `20261201_0253_invoice_remarks`. It adds permanent Shipment Batch references and retained version lineage, replaces the Shipment total trigger with a version-aware check, and adds nullable Sales PO currency without guessing historical values. Existing Ready and Factory lineage checks remain intact. Local and cloud histories remain independent; all previously shipped migration files are unchanged. Build 0254 used Life head `life_0012_stock_lifecycle`; this build adds `life_0013_notice_state` after that revision.
Migration checks verify file hashes, dependency graphs, revision/ownership,
schema contracts and review fingerprints. Do not stamp, reset, downgrade, or
delete migration records to bypass a stop.

GitHub source is not proof of the live database's revision or schema. This
package was not deployed, and no production database was modified. First audit
the actual production pair and rehearse on separately restored copies. The
source profiles do not authorize a production database change.

## 1. Inspect and back up the actual databases

Keep the current app settings and encrypted variables. Using this build in a
maintenance environment with the existing connections, the following is strictly
read-only, works even if Life is not yet configured, and prints no passwords:

```bash
python tools/production_audit.py
```

Confirm the actual Healthcare revision, database name, server and any ownership
identity. Do the same for Life. An old remembered revision such as
`20261026_0099` is not evidence of today's revision. If Life does not exist yet,
provision an independently named PostgreSQL business database as a separate
authorized setup step. Never point its URL at Healthcare to make startup pass.
If it already exists, preserve it and inspect its own revision.

Take a separate full `pg_dump` backup of EACH database before the authorized
upgrade. One database backup does not cover the other. Keep backups, credentials
and any restore files outside the repository and ZIP. Restore to separate test
databases and rehearse the selected cloud/Life migration paths, preserving real
row counts and important business relationships. Existing Factory/receiving
records with missing batches require their own review; this release does not
invent or repair historical stock data.

## 2. Use the complete application root

Extract to a new folder. In the review checkout, the repository root must contain
`run.py`, `requirements.txt`, `gunicorn.conf.py`, `Dockerfile`, `apex_runtime`,
`SIERRA_HEALTHCARE`, and `SIERRA_LIFE`. Do not select either workspace directory
as the App Platform source directory. Review the entire replacement on
the reviewed release branch; remove obsolete tracked files through the normal reviewed
Git diff, preserving `.git` and all secret/local data outside the code update.
Do not mix individual old migration files into this package.

The existing `main` branch triggers production deployment. Do not push or merge
to it until the source, database rehearsal and release settings are approved.
No push, merge, app-setting change or deployment was performed for this package.

## 3. Runtime variables

Keep the existing encrypted values rather than replacing them with placeholders.
The web service AND pre-deploy job must receive the same database configuration.

| Variable | Required production value |
| --- | --- |
| `APEX_ENV` | `production` |
| `HEALTHCARE_MIGRATION_PROFILE` | `cloud` for the preserved DigitalOcean lineage |
| `DATABASE_URL` | Existing Healthcare connection, retaining TLS settings |
| `SIERRA_LIFE_DATABASE_URL` | Separate Life connection, retaining TLS settings |
| `HEALTHCARE_EXPECTED_DATABASE` | Actual database name returned by the read-only audit |
| `LIFE_EXPECTED_DATABASE` | Actual Life database name returned by the audit |
| `SECRET_KEY` | Existing application key; at least 16 characters |
| `INTERCOMPANY_SIGNING_KEY` | Preserve the existing integration key; if none exists yet, establish one stable key for first setup, at least 32 characters |
| `APP_BASE_URL` | Existing public HTTPS origin, e.g. `https://apex-gen2-sierra-c4rwu.ondigitalocean.app` |
| `APEX_TRUST_PROXY` | `true` behind the single trusted App Platform ingress |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `2` / `1` per workspace and worker |
| `DB_POOL_TIMEOUT` | `30` seconds (default), configurable 1–120 per workspace; recommend 30 |
| `DB_CONNECT_TIMEOUT` | `15` seconds (default), configurable 1–30 per workspace; recommend 15 |
| `APEX_IMPORT_UPLOAD_SECONDS` / `APEX_IMPORT_VALIDATE_SECONDS` | `55` / `55` seconds (default, max 55) |
| `APEX_IMPORT_CONFIRM_SECONDS` / `APEX_IMPORT_EXPORT_SECONDS` | `55` / `55` seconds (default, max 55) |
| `APEX_IMPORT_DB_STATEMENT_MS` | `20000` milliseconds (default, supported 1000–25000) |
| `GUNICORN_WORKERS` / `GUNICORN_THREADS` | `1` / `4`, preserving the earlier baseline |
| `GUNICORN_TIMEOUT` | `600`, configurable |
| `INTERCOMPANY_AUTODELIVER` | Preserve existing setting; `false` during reviewed Factory transition, then `true` |
| `APEX_AUTO_MIGRATE` | `false` until the migration job is explicitly authorized |

Preserve `LIFE_SECRET_KEY`, `FEDERATION_SERVICE_KEY`, email/OAuth credentials,
`EMAIL_TOKEN_ENCRYPTION_KEY`, and storage settings if already configured. Keep
existing mailbox settings, redirects and encryption keys unchanged. Do not
regenerate established keys as part of copying the code. Production enables
Secure session and remember cookies; local development retains HTTP support.

### Notification SMTP

Notification emails are prepared within the business transaction and submitted
only after its outer commit. Submission starts immediately when one of the two
process-local SMTP slots is available. Capacity exhaustion or an SMTP failure is
logged without undoing the business operation. No waiting queue, delivery-history
record or automatic retry is created. Historical notification email queues remain
retained and inactive; the retained `email-outbox-dispatch` command does not send
them. Business integration delivery and explicitly initiated supplier PO document
email workflows retain their existing separate behavior.

Keep the existing Gmail SMTP host, port, sender credentials and TLS settings.
No credentials or provider settings are embedded in this release. Provider
acceptance does not establish inbox delivery, and ambiguous submission outcomes
are not automatically retried. The application does not claim that an email was
delivered merely because the business operation succeeded.

SMTP access from the actual DigitalOcean service remains unverified for this
locally prepared build. Local TLS/AUTH acceptance cannot establish production
egress reachability. Any later authorized environment verification must check DNS,
connection, TLS and authentication from that service using its existing approved
configuration; retain transport failures in application logs for diagnosis.

`postgres://`, `postgresql://` and `postgresql+psycopg://` are accepted and routed
through psycopg 3. Remote production connections must retain `sslmode=require`,
`verify-ca` or `verify-full` (including the provider's certificate configuration
when applicable). Life has no fallback connection to Healthcare.

These import budgets apply to the request-scoped Sales PO Excel workflow only, not
to the DigitalOcean edge proxy. They do not lift provider request limits.
The request still rolls back/returns a conflict if its bounded budget expires.
The raised database wait does not grant extra connections or unlimited queries.

With one worker the ordinary pools can use up to six database connections
across both workspaces. Migrations, checks and temporary deployment overlap need
additional connections. Preserve the current App Platform size until its actual
usage and the combined application's memory are measured.

## 4. Build, health checks and startup

Prefer the root `Dockerfile` and source directory `/`. It installs pinned
runtime dependencies and verifies both migration packages during the build
without using database credentials. Existing buildpack deployment can also use
`pip install -r requirements.txt`, with the production variables above.

Set the web run command to:

```bash
gunicorn --config gunicorn.conf.py run:app
```

The old explicit Gunicorn command remains compatible when run from the root;
`GUNICORN_WORKERS`, `GUNICORN_THREADS`, `GUNICORN_TIMEOUT`, `WEB_CONCURRENCY` and
`WEB_THREADS` are supported. The root `python deploy/run_web.py` and old
`python deploy/run_with_worker.py` entry points also start the combined app.
There is no extra import-worker service.

Use HTTP port `8080`. Set readiness to `/readyz`: it checks both databases,
their own heads and distinct ownership identities. `/healthz` is the lightweight
process liveness endpoint. The production Gunicorn master performs the deeper
read-only schema check before workers start; it never upgrades either database.

`deploy/app.yaml.example` is a reference to merge into the DOWNLOADED EXISTING
app spec. It deliberately has review-branch automatic deployment disabled and
does not create databases. Retain the actual live component name, instance size,
attachments, secrets, domain and other settings; do not upload the example as a
blind replacement for the existing app specification.

## 5. Automatic upgrades after the first release is approved

Create one App Platform job using the SAME source revision and root Dockerfile
as the web service, triggered **Before every deploy** (`PRE_DEPLOY`). Start with
this read-only command while inspecting configuration:

```bash
python -m deploy.predeploy_gate --check
```

Pending migrations correctly make `--check` fail. To inspect them without
requiring the schema to be current:

```bash
python -m deploy.predeploy_gate --audit
```

After the production audit, separate backups, successful restored-database
rehearsal and explicit release approval, set `APEX_AUTO_MIGRATE=true` on the JOB
and change its run command to:

```bash
python -m deploy.predeploy_gate --migrate
```

Each subsequent authorized deployment then performs its forward upgrades
automatically before new web workers start. Both database targets are checked
before either is written. Each upgrade uses a separate process, fresh matching
review, exact expected database name and per-database advisory lock. Missing
connections, unknown revisions, mismatched files, schema drift, wrong ownership
or a migration failure stop the deployment. Already-current schemas are no-ops.
After both schema checks pass, the same `--migrate` job prepares existing pending
notification state in bounded, independently committed batches. It writes only
existing Notification state and User checkpoints in the owning workspace, and
does not send historical email. An interrupted run resumes from its committed
checkpoint; a failure stops the job. Normal `--check` startup remains read-only.
The production job refuses to initialize an empty Healthcare database: this is
an upgrade of the existing ERP. Initializing an empty, separately verified Life
database is supported. Fresh isolated Healthcare test databases use the explicit
reviewed `tools/database.py` procedure.

The two databases are independent transactions. If Healthcare succeeds and Life
later fails, Healthcare remains at its successfully committed forward revision.
The job stops; it does not downgrade either database. Review both statuses before
retrying. App Platform keeping an older web version does not roll back databases.
The final schema validation also runs after a successful migration transaction
commits; a final validation failure must be investigated from the resulting state.
For the first 0131-to-two-database transition, quiesce business writes during
the authorized maintenance window and retain the backups and old code.

For an explicitly reviewed manual upgrade, use the retained `tools/database.py`
status, preview, apply and verify commands with the correct cloud profile. The
local example in `START_HERE.md` uses the local migration history and is **not**
a production command sequence. No Factory cutover or historical stock repair
is performed by the migration job.

## 6. Factory transition and final acceptance

Schema readiness is separate from Factory-history cutover. If
`factory_cutover_verified` is false, Life business pages remain safely blocked
by the existing application. With both schemas verified, follow the existing
`tools/factory_transition.py` audit, plan, validate, and explicitly reviewed
apply/verify commands; check their current help before use. Preserve an existing verified
cutover; never manufacture a marker or reimport live Factory history.

## Optional persistent product images

Keep the previous global `SPACES_BUCKET`, `SPACES_REGION`,
`SPACES_ACCESS_KEY_ID`, `SPACES_SECRET_ACCESS_KEY`, `SPACES_ENDPOINT_URL` and
`SPACES_PREFIX` values. Prefix defaults to `apex-gen2` only if never configured.
All four bucket/region/access-key/secret values must be supplied together.
Healthcare retains its existing `PREFIX/product_images/...` object names.
Life uses `PREFIX/sierra_life/product_images/...`. Optional `HEALTHCARE_` or
`LIFE_` prefixes on the environment-variable names configure separate buckets
or credentials while keeping workspace image ownership separate.

Images are served through the logged-in ERP image route with private cache
headers. Configure the Spaces bucket to be private; application code does not
change the access policy of an existing bucket.
Configured Spaces failures never silently save to container disk. Local image
directories remain supported for local development. App Platform's container
filesystem is not durable storage: preserve/export existing local product images
before replacing the old deployment. This build does not automatically migrate
existing image files into a bucket.

## DigitalOcean references

- [Deploy-time jobs](https://docs.digitalocean.com/products/app-platform/how-to/manage-jobs/)
- [Health checks](https://docs.digitalocean.com/products/app-platform/how-to/manage-health-checks/)
- [App specification](https://docs.digitalocean.com/products/app-platform/reference/app-spec/)
- [Environment variables](https://docs.digitalocean.com/products/app-platform/how-to/use-environment-variables/)

## ASN maintenance process

The existing root run:app starts the Healthcare maintenance thread after worker startup. Keep preload_app=False and the existing single Gunicorn worker/four-thread configuration for the current 1 GB instance. Per-database and per-ASN PostgreSQL locks coordinate additional workers safely. The same loop processes Sales response deadlines and overdue ASNs, wakes at the next Asia/Riyadh midnight, and catches up immediately after restart. A bounded backlog drains between normal cycles. APEX_RESPONSE_MAINTENANCE_SECONDS retains its existing default of 60 seconds and range 10–300. Manual physical Holdings are never expired. No separate scheduler, database or resource is needed.

Healthcare overdue processing commits each ASN independently; ambiguous physical evidence is left unchanged for review and its canonical ID is logged without credentials. Automatic Review releases reservations and PO commitments only, never creates inventory movements. Reopening is restricted to the dedicated authorized action; Returned remains permanently closed.
