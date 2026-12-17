# APEX GEN2 0346 with complete 0345 functionality

17 December 2026

Second push. Built from the complete 0345 application, including the [0344 inventory, ASN and Celiac changes](RELEASE_0344.md) and [0345 invoice-quantity delivery notes](RELEASE_0345.md). The original three migration scripts are byte-identical to their reviewed versions. The Life runner now joins the coordinated transaction. Its integrity inventory is updated. The final business schema revisions are unchanged from 0345. Its readiness header is 0346.

Follow [DigitalOcean deployment and recovery](../DIGITALOCEAN_DEPLOY.md). Keep the current Stage 2 service and job. The two different Git commits are a one-time changeover for the original strict 0343 installation.

## What caused the incompatibility

The original 0343 service compared the applied database revision with the migration bundled in that container. Its readiness check also guarded normal application requests. On a local advanced pair the original code returned HTTP 503 from both readiness and login. Separately, the original 0345 migration job accepted only its immediate predecessor, and required a per-build environment value that differed from the older Stage 2 setting. The original 0345 job stopped at the 0343 upgrade-window check in the local reproduction. These are application findings. Production logs and routing were unavailable.

The new job verifies identities, reciprocal pairing, the verified Life factory cutover, source integrity, the complete pending sequence and existing schema capabilities before changing either target. The 0343 compatibility application understands the original schemas, the immutable 0344/0345 expansions and verified later additions. The full application requires every 0345 capability. The old application protects newer linked invoices, requests and reviewed adjustment records on ORM writes during rollback.

The first compatibility job has no pending migrations and skips notification reconciliation. The second job commits each reviewed step with its validation. A transaction that cannot get the required table locks backs off without waiting in the table lock queue. Session locks serialize the pair, and the migration process verifies the job's database lock before and after each production step. The existing listeners identify original strict sessions without introducing a new heartbeat connection.

For later additions the source checker derives the expansion sequence from the ordinary migration files. The database signs no arbitrary user input. The application authenticates the installed source ancestry in the same transaction that advances the revision. A running older release checks this evidence, its own required capabilities and the workspace identities. Unknown revisions, unsupported operations and altered histories do not qualify for the automatic path.

## Rehearsal results

All numbers below are from isolated, local PostgreSQL 17.12 and Gunicorn with two workers per release. Both independent databases were restored with pg_dump and pg_restore using synthetic APEX records and the Healthcare cloud migration profile. Clients sent requests through a local HTTP harness with the same forwarded HTTPS origin and kept cookies across releases. The harness moved traffic after readiness and sent SIGTERM during retirement. There was no live App Platform routing change.

| Final sequence | Responses | Failed | 95th percentile | Maximum |
| --- | ---: | ---: | ---: | ---: |
| Healthcare authenticated reads | 735 | 0 | 82.0 ms | 773.5 ms |
| Life authenticated reads | 741 | 0 | 65.6 ms | 184.9 ms |
| Liveness and readiness probes | 549 | 0 | 4.0 ms | 40.3 ms |

- The original 0343 release stayed active during compatibility startup. Both original revisions remained in place. An attempted upgrade while strict connections were still visible was blocked. Once the originals exited, one PRE_DEPLOY run applied two Healthcare and one Life migration. Original record identities and selected payloads matched in 30 table comparisons covering 158 existing records. This sample included stock, invoice, order, workspace identity and permission data. New submodule definitions were additive.
- The same authenticated clients moved from original 0343 to compatibility, to the full application, back to compatibility and forward again. All 1,476 authenticated reads and 549 probes returned normally. No forced login, dropped request or user-facing HTTP 503 occurred in this run.
- An existing session and CSRF token from the compatible application saved a single invoice remark on the full application. A new stock request left 100 units pending. Approval increased the position to 101. Replaying approval left 101 and one posted ledger link.
- Healthcare opened the new inventory and Celiac screens. Two invoices sharing an internal PO produced note 5555-1. A mixed-PO group and a second attachment of the same invoice were rejected. Replaying note creation and a two-unit past delivery left one note and one delivery event. The compatibility application refused to cancel quantity on an attached invoice. A code rollback check and repeat job preserved the new records.
- A separate blocked-Life run on a restored pair with existing Delivery Requests committed Healthcare, left Life on its original revision, rejected an early full startup and kept compatibility serving. Retry applied only Life. After adding bounded non-waiting lock claims, 399 Healthcare reads, 404 Life reads and 304 probes completed with zero failures. Maximum Life latency in that rehearsal fell from 2,778.2 ms in the exploratory run to 562.8 ms.
- A later trial release added two Healthcare revisions and one Life revision without changing either rollout or approval variables. It added nullable columns and a new indexed table. Both prior applications and the trial release verified the advanced pair. A pre-existing operator comment was preserved. These test revisions are excluded from both packages.
- A trial DROP COLUMN, concurrent coordinator, invalid signature, different database identity, incorrect peer, missing capability, unexpected branch and unknown revision were rejected in isolated checks. Liveness stayed available during deliberate negative readiness tests. Valid readiness recovered after each test. The intentional 503 responses on rejected targets were outside the traffic sample.
- The bundled App Spec policy passed local schema validation. The existing saved Stage 2 configuration was checked with private bindings sanitized. Its service, source, triggers and job needed no merge changes under the saved worker count or a two-worker configuration.

## Limits

No production database dump, App Platform account, production logs or live deployment was used. Real data volume, lock contention, managed database privileges, connection capacity, ingress drain, actual live environment settings and cutover timing remain to be verified on the installed service. Synthetic timings do not guarantee an outage-free platform deployment. No live emails or remote integrations were used. Keep the original keys and database identities and retain physical backups. No tests, test records or credentials are part of this distribution.

## Package verification

Keep the bundled .gitattributes at the repository root. It keeps the checked source files, invoice font license and versioned text assets stable on Windows and Linux. The release policy also verifies the required Git file rules.

From a clean checkout with the locked dependencies and doctl available, use a new output path outside the source folder.

```sh
python -m deploy.package ../APEX_0346_Full_0345_Automatic_Migrations_MDOR_Complete.zip
```

