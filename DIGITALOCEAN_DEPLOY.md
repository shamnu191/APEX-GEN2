# APEX GEN2 0336 — DigitalOcean deployment package

Prepared 16 December 2026. The original 0336 application (centered module selector and removed top search), assets, runtime configuration and all migrations are preserved. Only the three root documentation files were updated during this packaging pass. Prior release notes below remain historical.

## Existing App Platform deployment

- Keep the existing app spec, one web service, both PostgreSQL databases, credentials, identities, signing keys, uploads and resource limits. Retain production HTTPS, same-origin workspace frames and Fetch Metadata.
- Back up both databases together; rehearse on an isolated restored pair. Healthcare cloud head: `20261215_0330_sync`. Sierra Life head: `life_0048_qa_0334`. No new migration over 0334/0335. An upgrade from 0333 or earlier must apply the inherited Life repair migration during a quiet window with production completion/QA posting paused. Review ambiguous lots rather than replaying stock movements.
- PRE_DEPLOY job: `python -m deploy.predeploy_gate --migrate` with `APEX_AUTO_MIGRATE=true` on that job only. Keep web startup read-only. Never stamp, reset or reverse the migration history.
- Web command: `gunicorn --config gunicorn.conf.py run:app`, port 8080. Verify `/healthz` and `/readyz` and run `python -m deploy.predeploy_gate --check --require-pairing`.
- Preserve the existing database pools, worker and thread settings, `HEALTHCARE_MIGRATION_PROFILE=cloud` and `INTERCOMPANY_AUTODELIVER=true`. Use direct or session-preserving database endpoints for the existing dedicated LISTEN sessions.

## Performance and independent checks

The supplied 0336 was compared byte-for-byte by file against the 0335 source. Only nine files changed: both workspaces' asset-release header, top-bar styling and template, base-layout release metadata, and the pre-deploy release identifier. All migration manifests and intercompany worker code are identical. Five-minute idle recovery, separate error backoff and event-driven synchronization remain unchanged.

All 3,349 original files are present. The archive passed CRC and path checks; 1,871 Python files and 373 application static JavaScript files passed syntax checks. All 669 migration-manifest entries and five migration graphs passed the independent verifier. Approved UOM catalog, invoice PDF fonts, Excel templates and cache registry passed the actual offline deployment asset checks.

The full dependency-based source-only gate cannot import the application dependencies in this packaging environment. Docker build, live database migration, production browser and network benchmarks were not performed. The Dockerfile retains the full source-only gate when dependencies are installed. No production changes or actual deployment were performed.

The earlier deployment history follows.

# APEX GEN2 0334 deployment

Keep the existing application, PostgreSQL database pair, approved Healthcare migration profile, identities, credentials, signing keys, storage and worker settings.

1. Back up both databases together and rehearse on an isolated restored pair. Schedule the Life migration while production completions and QA posting are paused.
2. Deploy the complete repository root, including both migration manifests, the new Life revision and the Life UOM catalog. Preserve the Git and Docker ignore exceptions.
3. Run the existing pre-deploy job with `python -m deploy.predeploy_gate --migrate` and enable `APEX_AUTO_MIGRATE=true` on that job only. Expect Healthcare cloud revision `20261215_0330_sync` and Life revision `life_0048_qa_0334`. Review ambiguous unlinked completions using their original batch and receipt references. Avoid repeating physical posting.
4. Run `python -m deploy.predeploy_gate --check --require-pairing`. Start `gunicorn --config gunicorn.conf.py run:app` on port 8080. Verify `/healthz` and `/readyz` and monitor both signed message queues. The idle recovery interval remains five minutes.
5. Serve the application over HTTPS on its existing origin. Keep same-origin workspace frames and browser Fetch Metadata headers available through the proxy. Existing permissions, live checks and CSRF protection apply to module requests. Check both workspaces and an authorized receipt with a representative non-administrator.

The [0334 release notes](docs/RELEASE_0334.md) distinguish local verification from production observations. The following deployment history is retained for earlier upgrade paths.

# APEX GEN2 0331 — DigitalOcean-ready package review

**Package:** 15 December 2026. Complete original 0331 application, based on 0330 and 0329.
No application code, UI, assets, configuration defaults, or migrations were changed by this packaging pass.

## Deploy to the existing App Platform application

Back up both existing PostgreSQL databases as a pair. Rehearse on a restored isolated pair before the production rollout. Retain the existing repository, one web service, database names/URLs, signing keys, workspace identities, uploaded files and runtime credentials; do not replace the live App Platform spec wholesale with the example. Keep the existing PRE_DEPLOY migration job:

- PRE_DEPLOY job: `python -m deploy.predeploy_gate --migrate`, with `APEX_AUTO_MIGRATE=true` **on this job only**.
- Web command: `gunicorn --config gunicorn.conf.py run:app`, port 8080, with auto-migration disabled.
- Healthcare cloud head: `20261215_0330_sync`. Life head: `life_0047_sync`. Build 0331 has no additional migration over 0330.
- Keep both existing connection pools, worker/thread settings, readiness `/readyz` and liveness `/healthz`. Preserve production settings, including `HEALTHCARE_MIGRATION_PROFILE=cloud` and `INTERCOMPANY_AUTODELIVER=true`.
- 0330 introduced one dedicated autocommit LISTEN connection per workspace per web process. Allow for these two additional database connections; use direct or session-preserving endpoints for reliable notifications. Do not use a transaction-pooled endpoint for the listeners. The durable recovery scan covers missed signals. Drain older workers during the upgrade; schedule a quiet window for index/trigger installation.
- Run `python -m deploy.predeploy_gate --check --require-pairing` after the migration and monitor the signed delivery queues.

## Performance review

0331 retains 0329's selective browser cache, on-demand module navigation, bounded background workload and short defaults for database acquisition/connect waits. Transactional operational data remains live; browser capacity remains a maximum, not a download reservation. The lightweight 0330 Home launcher renders again with the original shared top bar and compact cards. Analytics data and widget calculations are loaded only on explicit Analytics entry. Schedule reconciliation and the signed intercompany delivery worker use committed PostgreSQL NOTIFY signals, pending-work queue heads, retry deadlines and a 90-second missed-signal recovery check. The new schedule publisher checks for pending work before attempting the nonblocking workflow lock. Other essential maintenance tasks remain scheduled.

The supplied 0330 release notes report zero idle SQL and schedule locks from the delivery workers during a 16-second post-backlog observation, versus 4 Healthcare and 8 Life SQL statements per earlier idle pass (one Life lock per pass). They report warm Invoice Excel Upload browser display median 924 ms, server 55–150 ms, and warm workspace switch medians 701 ms Healthcare and 1,432 ms Life. These are inherited 0330 isolated-environment measurements, not 0331 production benchmarks. A restored-pair staging test is needed for actual latency, concurrency, network conditions, listener delivery, and upgrade behavior.

## Independent preparation checks

- Input archive integrity verified; all 3,337 original files retained.
- All 1,867 Python files and 368 application static/js files passed syntax checks.
- All 668 reviewed migration-manifest entries and all five migration graphs verified. All 663 earlier 0328 manifest entries retain their original SHA-256 hashes.
- Actual offline deployment asset validators passed for the approved invoice PDF fonts, Excel templates, Life UOM catalog and cache registry.
- Selective cache default-deny policy, optional/heavy request admission, empty-queue behavior, pending-schedule dispatch and retry deadline logic passed isolated source-level checks (database/dispatch mocked for queue checks). These do not measure actual PostgreSQL or network latency.
- No dependency installation, Docker build, live PostgreSQL migration, browser benchmark or deployment performed. The full source-only gate cannot import SQLAlchemy in this preparation environment; its independent manifest and asset checks passed separately. The Dockerfile retains the installed-dependency source-only gate before image startup.
- HTTP 522 has not been reproduced here or proven resolved. If it recurs, collect the failed URL, exact UTC timestamp, CF-Ray and app-instance logs. The worker diagnostics identify capacity saturation and slow completed requests, but do not log every request's arrival. Check ingress connectivity separately; test local liveness and request timing on the affected instance during the failure.

The original release and deployment history follows.

# APEX GEN2 0331 — Original top bar and compact Home

Healthcare and Life Home use the shared application top bar again. The compact module cards retain the expansion, pinning and direct links introduced in 0330. Analytics remains on demand.

No new schema revision is needed over 0330. Keep the existing deployment checks. For upgrades from 0329 or earlier follow the migration instructions below.

# APEX GEN2 0330 — DigitalOcean deployment

## Upgrade from 0329

This build requires one new forward migration per database. Back up both, preserve their existing identities, and rehearse the upgrade on a separate restored pair. Drain older workers during the change so the former five-second scheduler cannot keep running alongside the listeners. Run the existing PRE_DEPLOY job with `APEX_AUTO_MIGRATE=true`. Keep that option off for the web component. If either history stops, resolve the reported cause and rerun the gate before deploying. Never stamp or reset a history to bypass a failure.

The migrations add a nullable Home pin list to each workspace's existing Quick Modules preference owner, transaction notification triggers and queue indexes. Plan for the lock needed to install them. The worker uses one dedicated PostgreSQL session per database per web process in addition to its existing pools. Allow for those two connections per process in the server connection budget. Use direct or session-preserving PostgreSQL endpoints for reliable LISTEN delivery. Transaction pooling cannot reliably retain subscriptions. Keep `INTERCOMPANY_AUTODELIVER=true` and the existing service and intercompany signing keys. A committed event remains in its own outbox until acknowledged. A missed wake-up is recovered from the database.

Check [release notes and measurements](docs/RELEASE_0330.md). After the gate succeeds, verify both workspace switches, the saved Analytics layout, the Home pins and an authorized GL preview. Monitor `apex_sync` and outstanding signed deliveries after deployment. Investigate the DigitalOcean ingress separately if another HTTP 522 occurs.

## Inherited 0329 settings

0329 is a source-only update over the complete 0328 DigitalOcean package. Keep both existing database URLs, signing keys, identities, assets and migration histories. Use the same PRE_DEPLOY gate; an already migrated pair has no new revision. Keep the existing instance size, Gunicorn workers/threads and pool size/overflow. The new defaults for pool acquisition and connection timeouts are 5 seconds each (previous defaults 30 and 15); explicit environment overrides still take precedence. Review existing values before deploying. See [0329 release notes](docs/RELEASE_0329.md) for the origin diagnostics and the unverified 522/latency acceptance criteria.



## Additional requirements when upgrading from 0327 or earlier

Back up both databases, preserve their original identities, keep the same secrets and select the existing Healthcare migration profile. Drain old web and background workers for the upgrade. Run the PRE_DEPLOY command before serving traffic. If only one history advances, address the failed step and rerun the same gate. Do not stamp, reset or reverse either database.

| History | 0327 head | 0328 intermediate head |
| --- | --- | --- |
| Healthcare local or cloud | `20261215_0327_perf` | `20261215_0328_stock` |
| Sierra Life | `life_0045_perf` | `life_0046_stock` |

Use the standard startup gate and check `/readyz` after deploying. Paired installations can also run `python -m deploy.predeploy_gate --require-pairing`. Keep `INTERCOMPANY_AUTODELIVER=true` for catalog recovery. If the scheduled worker overlaps briefly with a legacy publisher, only the new publisher can consume the recovery entries. Review intercompany errors in Admin if there is no progress. A new installation must complete the existing pairing procedure.

0328 adds independent Healthcare Stock UOM, signed raw-material and supplier synchronization, and exact decimal metric receiving. The 0327 performance changes remain included. No new external service is required. For the 0328 upgrade, retain the existing pool sizes and Gunicorn capacity. See the 0329 section above for bounded acquisition and connection timeouts. CSV output uses private temporary disk space during each download. See [0328 release notes](docs/RELEASE_0328.md) for stock UOM and migration requirements, and [0327 performance notes](docs/RELEASE_0327.md) for pool sizing, background work and benchmark limitations.

## Existing DigitalOcean installation

Use the existing repository and one App Platform web service. The complete application is at the ZIP root. Keep private runtime variables and existing uploads; do not replace them with temporary verification data.

| Setting | Value |
| --- | --- |
| Healthcare database | `defaultdb` through `DATABASE_URL` |
| Life database | `apex_sierra_life` through `SIERRA_LIFE_DATABASE_URL` |
| Healthcare migration profile | `HEALTHCARE_MIGRATION_PROFILE=cloud` |
| Healthcare cloud head | `20261215_0330_sync` |
| Life head | `life_0047_sync` |
| PRE_DEPLOY command | `python -m deploy.predeploy_gate --migrate` |
| Job-only migration setting | `APEX_AUTO_MIGRATE=true` |
| Web command | `gunicorn --config gunicorn.conf.py run:app` |
| Web port | `8080` |
| Readiness and liveness | `/readyz` and `/healthz` |

Keep `APEX_ENV=production`, `HEALTHCARE_EXPECTED_DATABASE=defaultdb` and `LIFE_EXPECTED_DATABASE=apex_sierra_life` when these are the verified database names. Preserve the reviewed signing keys, database instance UUIDs, reciprocal peer records, secure cookie/proxy settings and existing connection-pool limits. See `deploy/app.yaml.example` for the retained App Platform structure. No new mandatory environment variable, runtime dependency, extra database or service is introduced.

Back up both authoritative databases and rehearse on an isolated restored pair. 0328 changes raw-material receipt quantity column types; these ALTER TABLE operations can require exclusive locks. Schedule the upgrade during a quiet maintenance window, with old workers drained. Do not stamp a revision or bypass readiness. Deploy through the existing PRE_DEPLOY process and then run the read-only check:

```bash
python -m deploy.predeploy_gate --check --require-pairing
```

Confirm the actual heads above, distinct workspace identities and reciprocal pairing. Keep signed intercompany delivery enabled. Historical approved schedules are reconciled through the existing bounded signed processing path; ambiguous progress is marked Review Required instead of being guessed or discarded. Preserve pending event identities and use their original retry path after correcting the reported cause.

## Access and assets

An administrator who handles Quarantine must explicitly receive the Quarantine View or Edit grant in Admin → User Access. General administration or production-line membership alone does not authorize release. Warehouse Pending Allocation and dispatch retain their own access controls. Healthcare GL View/Create/Print and canonical ASN creation/allocation/status permissions remain separate.

Retain all bundled GL letterhead, stamp and font assets, the invoice fonts, existing Excel templates, Life UOM catalog, cache catalogs and both migration manifests. The GL PDF is rendered from its saved immutable snapshot. An unavailable print renderer can be retried without creating another letter or booking.

For an eligible NUPCO PO, the existing approved recipient context is used without new configuration. A non-NUPCO PO needs an explicitly approved recipient keyed by its exact local Sales PO ID in the optional server setting `GUARANTEE_RECIPIENTS_JSON`. Each entry must contain `approved: true`, `recipient`, `attention` and a real `approval_reference`. Configure only the approved customer wording; do not substitute an example ID or label. Browser-entered recipient text is not accepted as approval.

## Verification scope

See the 0330 release notes for the scope of isolated validation. The live production data, Docker runtime, Microsoft OAuth credentials and DigitalOcean infrastructure were outside that environment.

See [0326 changes and measured verification](docs/RELEASE_0326.md) and [factory operations](docs/FactoryFlow-Operations.md).

## Earlier releases • historical notes

### Build 0310

The previous release restored Life Home, synchronized eligible Healthcare finished products, simplified BOM units and production line staff, and corrected signed delivery ownership. Its heads were `20261213_0310_catalog` and `life_0024_factory`. Earlier installation requirements still apply when upgrading through that release.

### Upgrade from Build 0307

No new migration or dependency. Use the existing reviewed PRE_DEPLOY process. After staging verification, inspect the active Administrator identity bindings with `python -m tools.admin_identity_repair status --admin-id 1 --all` and follow [the signed 0308 review procedure](docs/ADMIN_IDENTITY_REPAIR_0308.md). Do not repeat ordinary user retirement or pairing. Applying the new reviewed Administrator anchor requires independent same-person verification; ambiguous bindings remain blocked.

### Upgrade from Build 0306

The additive Life revision creates the indexed historical actor archive and backfills already-reviewed retirements only. No permission, account binding, peer record or historical business foreign key changes automatically. Run `python -m tools.identity_repair status --admin-id 1 --all` (replace the administrator ID if appropriate). Follow [the reviewed 0307 identity repair guide](docs/IDENTITY_REPAIR_0307.md). Use a new reviewed plan; unapproved 0306 review files are not valid for the expanded 0307 scope. Full runtime/PostgreSQL integration testing remains necessary on an independent staging copy.

### Upgrade from Build 0305

The new Life revision adds account-incarnation anchors, repair audit receipts and identity fences. No account, database pairing, grant or business record is automatically reassigned by migration. The Healthcare migration head remains unchanged. Use [the reviewed identity repair guide](docs/IDENTITY_REPAIR_0306.md). This build was checked with isolated fixtures and offline PostgreSQL DDL compilation, not with a running PostgreSQL/Flask integration environment. Validate the normal migration gate and signed two-workspace login/save paths on an independent staging copy before production deployment.

### Upgrade from Build 0304 — pairing diagnostics and reviewed repair

Retain the existing `DATABASE_URL` and `SIERRA_LIFE_DATABASE_URL`, encrypted
`SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY` and any existing
`FEDERATION_SERVICE_KEY`. The two workspaces continue to own separate sessions,
transactions and migration histories. Do not rotate keys or replace permanent
database instance UUIDs to clear a pairing error.

This release adds one additive revision in each current history. The new
`intercompany_pairing_operations` table gives every reviewed repair a permanent
BIGINT record ID and a unique operation identity. The migration also supplies
bounded history lookup indexes used to assess a conflicting peer. Neither the
migration nor ordinary startup creates or overwrites an intercompany peer,
repeats the Factory history transition, changes grants or replays pending events.

The existing deployment command performs read-only reciprocal pairing checks
after the independent schema checks:

```bash
python -m deploy.predeploy_gate --check
```

Its `user_access_pairing` result identifies the actual connected database names,
permanent instance UUIDs, the peer recognized in each direction, missing peer
tables/rows, invalid or conflicting identities, lookup-key/unique-identity
constraints and signing configuration readiness. Existing database status
snapshots are reused; the comparison makes no additional database queries. The
read-only deployment check does not call a signed endpoint because normal
integration authentication persists replay-protection nonces. Its report says
`authenticated_round_trip: not_performed_read_only`; the separate pairing status
command performs the authenticated verification.

For a strict post-repair release check, require both reciprocal peer identities
and valid signing configuration:

```bash
python -m deploy.predeploy_gate --check --require-pairing
```

Without `--require-pairing`, a pairing defect is reported clearly but does not
prevent Healthcare and the authorized repair tools from starting. Sierra Life
access saves and protected integration operations continue to reject an
unverified pair. `--require-pairing` returns a failure exit code for an unresolved
pairing/signing problem. Both forms are read-only. `--source-only` verifies
packaged assets and migration sources without database access and cannot verify
the deployed pair.

Run the following from the deployed application source with the same existing
runtime environment supplied to the web service and PRE_DEPLOY job:

```bash
python -m tools.pairing status --json
python -m tools.pairing plan --admin-id ADMIN_USER_ID --reason "Reviewed database pairing correction" --file pairing-review.json
```

Use the permanent shared ID of an existing authorized administrator. Review the
plan's actual database names, both existing instance UUIDs, both current peer
values, proposed changes and retained-history checks. Store the plan privately
outside the source repository and web-served directories. Do not substitute a
newly created account or guess an instance UUID. A wrong connection, wrong
workspace owner or duplicated database instance identity must be resolved as a
connection/ownership problem; editing peer rows cannot safely correct it.

Apply only that reviewed plan using its exact SHA-256 confirmation:

```bash
python -m tools.pairing apply --file pairing-review.json --confirm PLAN_SHA256
```

An existing conflicting peer requires the explicit `--approve-conflicts` flag
after reviewing the plan, and still must pass all safety checks. The flag does
not bypass identity, authentication or retained-history validation. If either
side changed after the review, create a fresh plan; never edit its recorded
identity or digest. Retry an interrupted repair with the original plan and
operation identity, so a committed side is not duplicated.

After successful authenticated reciprocal verification, recover a bounded batch
of existing pending access operations:

```bash
python -m tools.pairing status --json
python -m tools.pairing recover-access --limit 25
python -m deploy.predeploy_gate --check --require-pairing
```

Recovery preserves original access operation IDs, stream ordering, signatures
and acknowledgement semantics. It does not recreate users, duplicate grants,
rewrite old envelopes for a different database or process unrelated procurement
and inventory events. The existing User Access retry remains available for an
individual saved operation. Review any event that remains pending instead of
deleting it or manually changing its destination.

Pairing repair is separate from the historical Factory cutover. An already
completed cutover must not be rerun. A separate cutover warning on an installation
that never completed that procedure is not permission to copy or transition
business history as part of this repair.

### Upgrade from Build 0302 or 0303 to Build 0304

Healthcare applies `20261210_0304_invoice_remarks` and `20261210_0304_business_cache`. Life applies `life_0019_business_cache`. The existing PRE_DEPLOY gate validates the immutable migration files and the real cache schema contract. It verifies BIGINT keys/FKs, unique/check constraints, source revision/change indexes, per-source statement triggers and the initially deferred commit-flush constraint. Keep both environment URLs and migration profiles exactly as already deployed.

The additive cache infrastructure does not copy authoritative business data. `browser_cache_sources`, `browser_cache_changes` and `browser_cache_pending` contain local revision/identity metadata; pending rows disappear within the committing transaction. Do not disable the triggers or force `apex_bc_flush_0304` IMMEDIATE in application traffic. Use a quiet migration window for trigger installation and the remarks fingerprint backfill. Existing service/database roles must retain the access supplied by the reviewed migration process.

No Redis instance, additional authoritative database, browser service worker, new runtime dependency or new worker is required. `BROWSER_CACHE_ENABLED` remains the optional global switch; trusted-device enablement and the 50 MB default capacity are controlled in My Profile. `BROWSER_CACHE_DEPLOYMENT_ID` can remain unset when the existing origin/database identity is stable. Preserve signing keys, proxy configuration, PostgreSQL TLS and existing database timeouts.

MDOR package verification: the previous Excel template Git exceptions and offline workbook checks have been restored; the build gate also validates the reviewed 0304 cache registry hash. Both cache catalogs are included in the root Docker build context. UOM and invoice font checks are retained. Build 0302 and 0303 have the same predecessor heads for this upgrade; a fully migrated 0302 or 0303 needs two Healthcare and one Life revision. The new cache is on the user's trusted device (IndexedDB), not a per-user server RAM allocation. Keep existing settings; no Redis or additional service is required. Strict schema readiness checks remain in effect, so a rolling deployment may still briefly return HTTP 503. The new trigger installation and remark backfill have a 5-second lock timeout; schedule a quiet window and do not disable migrations or bypass schema validation. On subsequent releases, review and update the registry hash if the reviewed registry changes.

The supplied Build 0304 release documentation reports that both full local histories and the full Healthcare cloud history were applied in isolated PostgreSQL 16.2 verification. This MDOR packaging pass independently verified the migration manifests and graphs, syntax and packaged assets, but did not repeat that database rehearsal or run a Docker build. Actual production pairing, data volume, network latency and deployed migration state must still be checked through the existing read-only status and PRE_DEPLOY jobs. No deployment or live DigitalOcean database mutation was performed while preparing this ZIP.

### Upgrade to Build 0297 — consistent invoice follow-up

Build 0297 corrects workflow applicability and current manual actions for
historical and new Healthcare invoices. It adds no database revision,
dependency, environment variable or service. Existing historical references,
payment evidence, physical exemptions and delivery obligations remain intact.
The DigitalOcean font/license and Life UOM integrity checks from 0296 remain
included. Continue using the same PRE_DEPLOY command and database histories.

For the historical upgrade to 0297 only, the expected forward counts were:

| Last completed build | Healthcare | Sierra Life |
| --- | ---: | ---: |
| 0286 / 0287 | 5 | 3 |
| 0288 | 4 | 3 |
| 0289 / 0290 / 0291 | 3 | 3 |
| 0292 | 3 | 2 |
| 0293 / 0294 | 2 | 1 |
| 0295 | 1 | 0 |
| 0296 / 0297 | 0 | 0 |

The actual database status, not the build label, determines outstanding revisions.
If an earlier deployment stopped between workspaces, verify both statuses before
retrying. Healthcare 0295 and Life 0018 migrate existing user access snapshots;
Healthcare 0296 adds the optional E-Inv Number reference. The existing PRE_DEPLOY
job applies them in their independent histories. Check authorized users' access
and invoice preview/download on restored databases before publishing.

The root requirements file adds `arabic-reshaper==3.0.0`, `python-bidi==0.6.7`
and `num2words==0.5.14`. The existing root Dockerfile installs these automatically.
Retain all four bundled invoice fonts and their license, the frozen permission
catalog `apex_runtime/catalog_data/access_0295.json`, and the immutable Life UOM
catalog `SIERRA_LIFE/app/data/uom_catalog_0292.json`. The root Git and Docker
ignore exceptions for the UOM catalog must remain intact. The deployment gate
now checks invoice font and license integrity as well as the UOM catalog and
migration inputs before any database upgrades. No new environment variables,
services or databases are needed for this release. The strict schema readiness
check is unchanged; use a quiet deployment window.

### Upgrade from deployed Build 0294

Both workspace histories add local BIGINT submodule definitions, grants and
versioned access state. Healthcare also records idempotent Save Access
operations. Bounded migration batches preserve existing effective activity
snapshots, identities, credentials and record scopes. The integrity manifests
include the frozen migration catalog and helper. No business quantities or
financial records are changed.

Retain the existing signed intercompany pairing, outbox delivery and PRE_DEPLOY
configuration. Life permission changes are acknowledged independently; pending
revocations fail closed until synchronization succeeds. No new database,
service, dependency or environment variable is required.

### Upgrade from deployed Build 0293

Build 0294 changes only the Celiac shortage interaction, its existing draft
metadata and its response PDF projection. It introduces no new database revision.
Retain the PRE_DEPLOY migration job and both centralized database connections;
the existing gate also validates installations that need earlier revisions.

### Upgrade from deployed Build 0292

Both independent histories receive one forward migration. Healthcare adds
destination-owned handovers, permanent item mappings, explicit receiving-unit
evidence and nullable incoming lineage on the existing receipt structures.
Life adds versioned source routing and remote receipt acknowledgments. Both
outbox/inbox tables retain structured signed operation results for safe replay.
The migrations preserve existing receipts, inventory and item identities and
do not transfer physical stock between databases.

Retain the existing reviewed database pairing, signing keys, durable outbox
worker and PRE_DEPLOY command. Missing mapping or an unavailable remote service
does not roll back port clearance. Warehouse arrival requires successful item
validation and an exclusive source authorization; an interrupted authorization
must be retried using its saved date, warehouse and operation identity. The
source locks the destination as soon as authorization commits. No new service,
runtime dependency or environment setting is required.

### Upgrade from deployed Build 0291

Build 0292 includes the new Sierra Life revision `life_0016_item_units` after
`life_0015_stock_indexes`. The existing PRE_DEPLOY gate installs the integrity-
checked bundled official UOM catalog and canonical BIGINT Item/UOM relationship.
Legacy unit information and all existing Item IDs are retained; no quantity or
financial conversion occurs. Missing/ambiguous units are marked for authorized
correction. The migration uses the existing Life transaction and a five-second
lock-acquisition timeout. Apply it before starting the updated workers.

Healthcare has no new revision. Its Delivery Request changes preserve the
existing coverage and physical stock services. No new database, worker, service,
dependency or environment setting is introduced. Keep the current two database
URLs, independent histories, signing keys and PRE_DEPLOY command.

### Upgrade from deployed Build 0290

Build 0291 changes only standard Healthcare PO Delivery Request replacement
stock preparation. No database schema, dependency, worker, migration, or
environment setting changes are required. The existing PRE_DEPLOY verification
continues to use the same independent Healthcare and Life migration heads.

### Upgrade from deployed Build 0289

Build 0290 changes the first Delivery Request approval preview and Celiac Holding
creation, quantity display and release/cancellation controls. It derives usage
from existing accepted movement records and introduces no new database columns,
revision, worker, dependency or environment setting. Keep the existing PRE_DEPLOY
command: it verifies both independent databases and applies only genuinely
pending earlier revisions. A database already at the 0289 Healthcare and 0015
Life heads has no new migration to apply for this update.

### Upgrade from deployed Build 0288

Healthcare applies `20261208_0289_celiac_response` after the existing 0288 head.
It adds purpose metadata to existing holdings, nullable line replacement choices,
a false-by-default offer workflow flag, two BIGINT response-preparation/claim
relations and a normalized Delivery Note lookup index. Existing holdings remain
GENERAL; historical responses retain their original workflow. No physical stock,
booking, invoice, financial or completed-request rows are rewritten.

Use the existing PRE_DEPLOY migration gate before starting the new workers.
The revision is transactional and uses a five-second lock-acquisition timeout;
index creation is an ordinary transactional operation, so retain the established
quiet deployment window. Local and cloud histories each contain their own
matching additive revision. No new database, environment variable, dependency,
background worker or service is required. Sierra Life has no new migration.

### Upgrade from deployed Build 0287

Healthcare applies `20261208_0288_po_routing` after the existing 0286 reference
revision. This additive migration introduces the Marketplace ASN PO flag,
retains individual PO Type IDs through Sales approval requests, and records
commercial type and effective workflow snapshots on existing invoice lines.
All existing Marketplace PO flags start false. A one-time invoice history entry
records the established routing; existing references, decisions, financials,
quantities and physical stock relationships remain intact. Established explicit
Direct Customers invoices retain their direct workflow, including genuine
PO-linked invoices.

Apply this revision with the existing PRE_DEPLOY gate before starting the new
application workers. The revision uses the existing transaction and a five-second
lock-acquisition timeout. Keep the current migration profile and deployment
window. No additional database, worker, service, environment variable or package
dependency is introduced. Sierra Life has no new migration or functional change.

### Upgrade from deployed Build 0286

Build 0287 changes only 3D Warehouse navigation and its reversible Full View
presentation. It reuses the authorized viewer routes, existing renderer and
loaded inventory in each workspace. No schema revision, dependency, service,
background task or environment variable was added by 0287. To reach this 0296
release from 0286, apply all pending Healthcare and Life revisions through the
existing gate as described above. Keep the existing deployment job and database histories.
Earlier invoice, navigation and performance improvements remain included.

### Upgrade from deployed Build 0285

Healthcare applies `20261208_0286_reference_empty` after the retained 0285 head.
This one-time migration permits unset reference decisions, adds a nullable
invoice-owned Marketplace Added Date, initializes existing reference decisions
and archives genuine orphan approval/date evidence before clearing active values.
Actual references and dates remain authoritative; unknown historical reference
dates stay blank. Independent manual decisions survive, and downstream-derived
approvals remain reversible. Invoice identities, financial data, payment records,
cancellations, deleted records and inventory relationships are preserved.

The revision uses set-based SQL in the existing migration transaction with a
five-second lock-acquisition timeout; that timeout is not a maximum migration
duration. Use the established quiet deployment window. No initialization runs on
ordinary page loads. Sierra Life has no new revision. The navigation change is
shared presentation code and requires no new service or database query.

For older deployed builds, apply their pending revisions below, the 0286
reference revision, the 0288 PO routing revision and the 0289 Celiac response
revision through the same gate.

### Upgrade from deployed Build 0284

Healthcare first applies `20261208_0285_invoice_delete`, following
`20261208_0284_reference_status`. It adds retained deletion audit metadata and
builds a conditional unique index before removing the previous unconditional
Invoice Number constraint. Only explicitly Deleted invoices release their number;
existing active and ordinary cancelled invoices remain protected. Original invoice
numbers, identities, dates, financial values and connections are retained.
Sierra Life has no new revision and remains at `life_0015_stock_indexes`.
The 0285 revision uses transactional table changes and ordinary unique-index
creation. Its five-second lock timeout limits waiting to acquire a lock, not
the total migration duration. Invoice writes may wait while the transaction
holds its table lock; apply this revision during the established quiet window.

### Upgrade from deployed Build 0281, 0282 or 0283

Healthcare first applies `20261208_0284_reference_status`,
following `20261207_0281_stock_indexes` in the existing selected history. It adds
manual reference-decision fields to the existing invoice and Marketplace tables,
expands the canonical Marketplace status constraint to include Rejected, and
preserves existing business columns and identities. Existing independent
Marketplace approvals are retained separately from later-evidence approvals.
It then applies the 0285 deletion and 0286 reference revisions described above. Life has no new
revision and remains at `life_0015_stock_indexes`.

No database, dependency, worker or service is added. Page Info and Quick Modules
retain their existing permanent user/workspace preference owners. The existing
pre-deployment gate verifies retained migration checksums and actual database
identities. Preserve the existing environment and Gunicorn settings.

### Upgrade from deployed Build 0279

If the live databases are already at the Build 0279 heads, Healthcare first applies the following six revisions (`20261207_0280_invoice_paging`,
`20261207_0281_stock_indexes`, `20261208_0284_reference_status`,
`20261208_0285_invoice_delete`, `20261208_0286_reference_empty` and `20261208_0288_po_routing`);
Sierra Life first applies `life_0015_stock_indexes`. Then apply all later
revisions described above. The retained 0280/0281 revisions add
non-unique Invoice and internal-stock indexes; 0284 adds reference statuses and
0285 adds retained deletion metadata with conditional number uniqueness; 0286
normalizes reference decisions and preserves historical evidence as described above.
The reviewed production path uses concurrent creation for the 0280/0281
non-unique indexes. The 0285 conditional unique index uses the transactional
upgrade described above. Actual pending revisions must be determined by the
database gate, not the build label.

**Deployment availability:** This build retains the existing strict schema-head
readiness checks. Concurrent index creation reduces disruption from index
building, but does not eliminate the possibility of HTTP 503 between committing
the new Healthcare revision and the new web instance becoming ready. Schedule a
quiet deployment window; do not disable either the migration gate or readiness
checks. Zero-downtime schema compatibility requires a separately reviewed
application change, including compatibility of the previously deployed version.

### Upgrade from deployed Build 0280

Build 0281 adds `20261207_0281_stock_indexes` after Healthcare 0280 and
`life_0015_stock_indexes` after Life 0014. Each creates the same two partial
covering indexes on its own `stock_activities` table, scoped to non-null internal
quantities. The reviewed path uses concurrent index creation and a short lock
wait, reuses equivalent valid indexes, and safely rebuilds a matching interrupted
index. The guided external-transaction updater retains its atomicity with ordinary
index creation. No business records or constraints change. The migration gate
checks every retained migration and each actual database identity. Do not add a
new database or replace the live App Platform specification. Keep the existing
`apex-db-migrations` PRE_DEPLOY command, scheduler, SMTP, signing keys, worker,
thread and connection-pool settings.

Complete local application and browser validation before publishing. A local
PostgreSQL rehearsal is distinct from a DigitalOcean deployment; verify the live
database status and use the established deployment procedure when a release is
authorized. This package does not deploy itself or reset business data.

The 0279 Quick Modules revisions add only the two initially empty preference
tables in each workspace. An upgrade from the previously packaged Build 0275
heads (`20261206_0273_dn_po_corrections` and `life_0013_notice_state`) also
includes the intervening Healthcare invoice migrations. The migration gate
checks actual applied revisions; it applies only pending revisions.

Expected forward sequence if the live databases are still at those 0275 heads:

| Workspace | Pending revisions in application order |
| --- | --- |
| Healthcare | `20261206_0276_line_workflow`, `20261206_0276_line_provenance`, `20261207_0277_invoice_header`, `20261207_0278_header_evidence`, `20261207_0279_quick_modules`, `20261207_0280_invoice_paging`, `20261207_0281_stock_indexes`, `20261208_0284_reference_status`, `20261208_0285_invoice_delete`, `20261208_0286_reference_empty`, `20261208_0288_po_routing`, `20261208_0289_celiac_response`, `20261208_0293_arrival_routing`, `20261209_0295_user_access`, `20261209_0296_e_inv_number`, `20261210_0301_approval_area` |
| Sierra Life | `life_0014_quick_modules`, `life_0015_stock_indexes`, `life_0016_item_units`, `life_0017_shipment_arrival`, `life_0018_user_access` |

The intervening Healthcare migrations include invoice tracking backfills and
reference-evidence corrections, not just new preference tables. Back up both
production databases and rehearse the complete pending sequence against restored
copies before pushing to the live branch. Do not reset or stamp either database.
Apply pending revisions through the existing authorized pre-deploy job. Do not
change the existing deployment configuration merely to match the review-only
example spec (which intentionally defaults to read-only `--check`).




This complete release preserves both independent workspaces, the existing
approval and delivery workflows, indexed Notification state, immediate SMTP,
Celiac denomination snapshots, ASN Proforma references, Direct Entry proposals
and Inventory Entry List history. Warehouse Stock Response now uses the approved
four-step interface with temporary page memory and final-submission-only stock
commitments. Exact original responses retain automatic approval. New Private
responses hold their accepted sources until explicit Delivered confirmation.
New invoice snapshots default missing source currency to SAR; explicit source
currency and historical snapshots remain authoritative. Invoice Number Check is
on demand, with transactional uniqueness retained at final creation.

Build 0264 keeps Add to Response on the current item or replacement group,
supports repeated Add More Stock operations and restores an unsubmitted Summary
PDF on final review. Preparation, navigation within a selection and PDF generation
create no stock commitments or physical transfers. Only final Send commits the
response; physical Transfer Out remains a separate authorized delivery action.
It adds canonical Remaining Qty to applicable preparation views and permits
partial Celiac coverage while preserving the full original denomination
quantities, snapshots and partial-response approval rules. Replacement planning
requires an explicit eligible choice; Small Box appears before Big Box.
New customer deliveries require an Invoice or Delivery Note and use the same
stock preparation interface. Replacement retains separate actual physical and
original covered quantities. Delivery Notes support later PO/invoice connections
and conversion through the existing invoice service. This update adds normalized
Healthcare ledgers through additive migrations, without new runtime dependencies,
databases, containers or background services.

Build 0273 adds nullable Delivery Note descriptions and explicit planned PO
source relationships through `20261206_0273_dn_workflow`. Existing confirmed
physical rows and reconciliation identities remain unchanged. Delivery Note
corrections and invoice conversion use the existing shared services. Invoice
Excel Upload adds a bounded, paginated preview without another database, worker
or service. Temporary preview data is local to the application instance; after
an instance restart or expiry, revalidate the selected workbook before confirming.

Build 0272 adds explicit Invoice Excel Upload classification, original ASN
authorship and the read-only Operations Request Report using existing tables.
It introduces no new migration, runtime dependency, service or database.

Build 0271 includes source-backed Delivery Schedule outcomes and movement history,
plus the preceding booked-stock staging and partial-issue progress update. As of
Build 0280, the Healthcare head is `20261207_0280_invoice_paging` in both local/cloud
histories. The independent Sierra Life head is `life_0014_quick_modules`.
The existing Build 0260 Healthcare revision adds one default-false flag on the response
header, preserving historical fulfillment behavior and all business identities.
Retain the existing migration gate and apply only pending revisions from the
correct history.
Preserve the existing DigitalOcean pre-deploy job and its currently approved
`--migrate` command; do not replace the running App Platform specification
with the example file below.

The root run:app serves both independently configured workspaces. Preserve the existing App Platform application, web service, apex-db-migrations PRE_DEPLOY job, PostgreSQL cluster, encrypted variables, Gunicorn settings and connection pools. This package is prepared locally; no deployment is included.

## Build 0280 Invoice paging index

Healthcare adds `20261207_0280_invoice_paging` after the retained Quick Modules
revision. It adds one non-unique index matching Invoice Date, creation time and
permanent Invoice ID ordering. The existing reviewed `apex-db-migrations` path
creates it concurrently while retaining the session advisory migration lock.
An equivalent valid index is reused; an interrupted matching invalid index can
be rebuilt safely. A conflicting definition stops with an actionable error.
No invoice rows, relationships, financial quantities or Life schema are changed.

The legacy guided local update path keeps its external transaction atomic and
uses ordinary index creation with a short lock wait. Keep the existing selected
migration profile and apply only revisions reported as pending. The application
requires no increased worker count, pool size, timeout or additional service.

## Build 0279 Quick Modules migrations

Healthcare adds `20261207_0279_quick_modules` after
`20261207_0278_header_evidence`. Life adds `life_0014_quick_modules` after
`life_0013_notice_state`. Both create `user_quick_module_preferences` and
`user_quick_module_shortcuts` with BIGINT IDs and workspace-local user foreign
keys. No existing shortcuts are copied or seeded. Preferences are created only
when the user saves a selection or moves the tab. No new environment variable,
container, worker or database is required. Existing invoice corrections,
permissions and signed intercompany messages are preserved.

## Read this before the first release

The retained local and historical GitHub cloud migration packages have different
historical migration chains. Some revision labels are reused. This package
retains BOTH histories, in separate directories, and never combines their
conflicting historical scripts in one Alembic tree.

| Target | Profile and directory | Current source head |
| --- | --- | --- |
| Existing DigitalOcean Healthcare lineage | `HEALTHCARE_MIGRATION_PROFILE=cloud`; `SIERRA_HEALTHCARE/migrations_cloud` | `20261210_0301_approval_area` |
| Existing local Healthcare lineage | `HEALTHCARE_MIGRATION_PROFILE=local`; `SIERRA_HEALTHCARE/migrations` | `20261210_0301_approval_area` |
| Independent Sierra Life | `SIERRA_LIFE/migrations_life`; separate `alembic_version_life` table | `life_0018_user_access` |

Build 0273 adds `20261206_0273_dn_workflow` after `20261205_0270_booked_staging`.
It adds nullable facility, city and customer reference descriptions to Delivery
Notes, a default-false planned flag to PO connections, and a constrained choice
between confirmed physical sources and issued Delivery Note line sources on the
existing PO assignment table. It preserves existing rows and identifiers; planned
assignments never fabricate Transfer Out records. The independent Life migration
head is unchanged. Apply the revision through the existing pre-deploy migration
job and retain the selected Healthcare lineage. The following
`20261206_0273_dn_po_corrections` revision adds nullable BIGINT creation and
revocation references from existing PO links to the existing correction ledger,
plus an indexed active-link lookup. Authorized corrections preserve the old
connection records and reuse their reviewed source capacity atomically. It
changes no original physical movement or financial quantity.

The preceding Healthcare `20261205_0270_booked_staging` follows `20261205_0268_booking_invoice`. It adds delivered coverage and issued quantities, workflow-cycle identity, booked staging relationships and named Warehouse Holding locations, and updates constraints and indexes. Existing records receive migration-defined defaults and workflow-cycle backfill. Rehearse pending forward migrations on a restored database before production deployment.

The preceding Healthcare `20261205_0268_booking_invoice` revision follows `20261205_0267_invoice_links`. It adds nullable approved offer-line and correction references to the existing booking invoice allocation table, allowing either an existing Operations booking line or an approved Private/Cash offer line as its source. Unique active source/line indexes prevent duplicate live relationships while retaining superseded connection rows. Existing identities, values and stock allocations are preserved. The revision requires no new dependency, service, database or Life migration.

The preceding Healthcare `20261205_0267_invoice_links` revision follows `20261205_0266_direct_customers`. It adds a correction audit table with permanent BIGINT identities, nullable revocation/creation references on existing reconciliation associations, invoice-line amendment provenance references and cancellation filter indexes. It retains original issued values, physical movements, all existing records and foreign keys. Earlier added invoice lines are linked only where existing amendment audit evidence proves their identity. Amend Invoice, Transfer Out connection correction and Delivery Note connection management share one validation service and preserve the physical stock ledger. Cancelled Invoices uses the existing application and database.

The preceding Healthcare `20261205_0266_direct_customers` revision follows `20261205_0264_recon_cont`. It adds nullable customer name, city and reference fields with indexes; makes the existing PO foreign keys nullable as an exact pair for Direct Customers without a PO; and widens Transfer Out destination text to 500 characters. It preserves every existing row and foreign key, creates no extra database or service, and requires no Life migration. Retain current environment variables, signed intercompany settings and saved user preferences.

The Healthcare `20261205_0264_delivery` revision follows `20261204_0263_invoice_amend`. It adds permanent BIGINT identities for Delivery Notes, arrangements, physical stock, coverage, reconciliation and explicit booking/invoice overlap. The following `20261205_0264_recon_cont` revision permits authorized additional Replacement stock to retain a connection with zero new invoice coverage. Existing financial quantities and stock movements remain unchanged. Delivery classification is backfilled only from unambiguous original upload evidence; dates and later opening-invoice matches do not create a historical exemption. These revisions add no Life migration.

The preceding Healthcare `20261203_0260_private_delivery` revision follows `20261203_0259_direct_proposals`. It adds `requires_delivery_confirmation` to existing Warehouse response headers with a false default. Only newly submitted Private/Cash responses opt in; no historical response, physical stock, ID or relationship is rewritten. Accepted opt-in responses use their existing exact source allocations until the established Delivered or Cancelled action consumes or releases the commitment. No new table, database, booking stage or background service is introduced by that earlier revision.

The preceding Healthcare `20261203_0259_direct_proposals` revision follows `20261203_0258_asn_proforma`. It expands the existing Direct Entry status constraints for informational proposals. It releases only active availability reservations whose original creation audit, actor, parent and inventory source relationships agree. Each correction retains the original parent, line and position IDs and snapshots, records a permanent audit event, and changes no physical stock, movement, ASN, Delivery Request or Sales PO rows. Reservations with ambiguous evidence remain active and visible for authorized reconciliation. Reapplying the correction cannot release a reservation twice. Entry List and manual invoice improvements use existing business tables; no extra database or background service is introduced.

The preceding Healthcare `20261203_0258_asn_proforma` revision follows `20261203_0256_celiac_categories` and adds nullable `proforma_number` to the existing ASN parent. It performs no backfill or uniqueness change; existing ASNs retain their identities, relationships and lifecycle. Application validation requires the real text reference for new manual bookings and new Excel submissions.

The preceding Healthcare `20261203_0256_celiac_categories` revision follows `20261202_0255_notice_state`. It adds Celiac configuration and revision identities, binds the canonical Celiac Tender type while retaining legacy references, and stores independent request counts and frozen calculations. It preserves existing denomination values and historical request quantities. Existing categories remain unassigned until an authorized user saves them in Celiac Denomination; complete this configuration before submitting affected new requests. Local and cloud histories remain independent; all previously shipped migration files are unchanged. This update adds no Life migration.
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
