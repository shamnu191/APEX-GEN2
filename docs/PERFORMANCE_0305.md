# APEX GEN2 0305 — measured verification and performance

## Scope and environment

The baseline was the complete DigitalOcean-ready 0304 ZIP. Verification used
PostgreSQL 17.12 and two independent isolated databases named `defaultdb` and
`apex_sierra_life`, separate SQLAlchemy sessions, the real combined application
and its signed integration transport. Dependencies were installed from the
packaged requirements. Temporary tests and data were kept outside the release.

The Healthcare cloud history was fully migrated through 0304 and then through
`20261211_0305_pairing_repair`; the independent Life history was fully migrated
through `life_0020_pairing_repair`. Actual schema checks passed in both. The
packaged Healthcare local/cloud and retained histories were also checked for
integrity and single-head consistency. No migration was stamped, reset or
deleted. The source verifier covers 603 migration/input files in this release.

The fixtures included nonempty procurement, inventory, item, mapping and
pending signed shipment records. Permanent BIGINT identities above JavaScript's
safe integer range were used independently in both workspaces. Baseline and
post-repair records were compared to verify preservation.

Production database variables were not available. These results are actual
isolated functional measurements, not measurements from the user's production
DigitalOcean deployment. No production peer record, user or database was
changed. This focused update does not claim a new full-ERP cold/warm browser
cache benchmark; the unchanged 0304 cache measurements and their limitations
remain in `PERFORMANCE_0304.md`.

## Pairing checks: before and after

The realistic steady-state benchmark performs **100 independent transactions,
with two pair checks per transaction**, matching repeated validation/capture
within a save. Both builds were warmed before measurement. The final run
includes the savepoint-aware transaction cache and `FOR SHARE NOWAIT` lock.

| Measurement | Build 0304 | Final Build 0305 |
| --- | ---: | ---: |
| Pairing SQL statements, total | 400 | 100 |
| SQL statements per measured transaction | 4 | 1 |
| Database execution time, total | 24.395 ms | 7.910 ms |
| Elapsed time, total | 66.843 ms | 24.964 ms |
| Median measured transaction | 0.6083 ms | 0.2369 ms |
| 95th percentile | 0.8988 ms | 0.3243 ms |
| Python CPU time | 52.325 ms | 18.995 ms |
| Process peak RSS | 237,956 KiB | 234,396 KiB |

The structural improvement is a **75% reduction in pairing SQL statements**
for this pattern. This is the pairing portion of a save, not a claim that the
whole User Access screen executes one query. Timing varies with the runner,
database load and connection latency. The small RSS difference is recorded
for completeness and is not treated as an established RAM improvement.

The new query uses the database identity primary key and peer workspace
primary key. Its shared lock prevents a reviewed repair from changing the
peer during a permission transaction. The cached result is scoped to both
the root transaction and current savepoint; commits, rollbacks, savepoint
boundaries and an explicit fresh read cause revalidation. It is not a global
permission cache.

Explicit review-time historical-conflict checks use bounded indexed ranges
that skip records belonging to the correct instances. The new outbox
destination-expression index supports those checks; a partial pending-access
index supports access-only recovery. They do not load business registers,
calculate quantities or deserialize the complete outbox into application RAM.

## Request responsiveness and recovery

| Actual verification | Observed result |
| --- | --- |
| Healthy Healthcare-only `complete_update()` | 7.044 ms; no unnecessary Life reread |
| Measured healthy Life `complete_update()` calls | 47.988–96.066 ms |
| Real HTTP Save Access with a 3,500 ms injected signed-transport delay | Returned correct committed `PENDING` response in 2,061.808 ms |
| Completion of that delayed operation | Same event UUID acknowledged; retry returned `READY`; one destination inbox receipt |
| Actual pending access recovery through packaged CLI | One existing update recovered; zero pending/rejected; original payload/signature retained; pending shipment sentinels untouched |
| Recovery CLI total elapsed time | 11,824 ms including full application initialization |
| Pair check while a separate PostgreSQL transaction held peer `FOR UPDATE` | Returned actionable `pairing_busy` in 9.526 ms |

The two-second bound applies to waiting for synchronization acknowledgement,
not to every preceding HTTP validation, database checkout or page-rendering
step. Request-triggered delivery allows at most two in-flight events per
application process, coalesces duplicate event requests and does not create an
unbounded in-memory work queue. PostgreSQL retains pending work across process
restarts. Existing signed events remain immutable.

## Verification inventory

| Suite | Passing checks | Main coverage |
| --- | ---: | --- |
| Pairing services, real PostgreSQL and signed transport | 43 | Missing/conflicting peers; exact review; active administrator; altered/stale plans; foreign-history refusal; both signing layers; duplicate, interrupted and partially committed repairs; original data/UUID preservation |
| Shipped pairing CLI | 6 | Status, signed plan, private file permissions, no overwrite, exact application, idempotent retry |
| Pair lock and administrator diagnostics HTTP | 12 | NOWAIT handling, rollback recovery, authorized status page, missing-pair page without 500, anonymous/nonadmin restrictions, interrupted signed acknowledgement |
| Final verification failure after both commits | 2 | Accurate committed-state report with both receipts; exact original retry |
| Actual two-database access lifecycle | 59 | Independent workspace grants, View/Edit transitions, same grant IDs, Life-only user, simultaneous save, HTTP save, shared BIGINT IDs, revisions/acknowledgements, failure/retry, immediate protected-request revocation |
| Delivery executor and fault handling | 12 | Capacity bound, coalescence, no unbounded queue, timeout response, resource recovery, predecessor order |
| Delayed real HTTP save and actual recovery CLI | 16 | Durable pending response, background completion, original event retry, one inbox/grant application, access-only recovery |
| Deployment evaluator and gate modes | 32 | Directional errors, invalid/noncanonical UUIDs, ownership/identity collisions, required indexes, secret exclusion, source-only and strict/ordinary behavior |
| Actual PostgreSQL read-only deployment checks | 4 | Correct strict pass; conflicting strict failure; ordinary startup warning; missing-peer strict failure |
| Additional PostgreSQL repair/capture concurrency | 3 | Capture holds peer until completion; repair proceeds afterwards; savepoint rollback reacquires lock |

The suites exercise overlapping safeguards from different interfaces; counts
describe executed assertions, not independent user journeys.

Access lifecycle verification read actual saved grants and workspace states in
both databases. It included granting Life access to an existing Healthcare
user, creating a new Life-only account, retaining different rights in both
workspaces, Edit → View → Edit changes, removal, simultaneous updates,
duplicate-save handling, signed rejection and interrupted acknowledgements.
Protected Life requests returned 403 after applicable revocation while
Healthcare grants remained unchanged. Existing JavaScript and the unified
matrix layout were not rewritten; the existing draft-preservation and
original-operation behavior remains in use.

The pairing suite verified no Factory cutover record was created. Separate
protected-page tests used a QA-only marker for an already completed historical
transition, preserving the existing production page guard. No Factory history
transition command was executed.

## Read-only deployment evidence

The four actual gate subprocesses ran with PostgreSQL's
`default_transaction_read_only=on`. Protected-table fingerprints before and
after each command were identical, including database identities, peers,
repair receipts, nonce records, outbox/inbox, mappings, users, grants and access
states. The configured database itself enforced the no-write condition.

Complete deployment checks took 6.17–6.57 seconds, including application
imports and the pre-existing full schema audits. The additional pure
reciprocal comparison measured about 0.0066 ms median and made **zero extra
SQL or network calls**: it reuses the collected independent database reports.

The strict gate exits with an error for unresolved pairing/signing readiness.
Ordinary startup emits precise diagnostics while keeping Healthcare and the
reviewed repair tooling available. Neither mode modifies peers. Authenticated
round-trip checks are deliberately separate because normal signed calls write
replay-protection nonces.

## Preservation and packaging

The complete baseline production file set is retained. Cache policies,
IndexedDB capacity settings, invoice calculations/remarks, allocation rules,
stock eligibility, existing migrations and required DigitalOcean assets are
unchanged except for the targeted pairing/access/deployment corrections.
No production dependency was added.

The final package is checked for migration-source integrity, Python syntax,
archive integrity, required deployment assets and absence of test fixtures,
temporary scripts, debug logs, secrets and bytecode. Verification scripts and
sample records are intentionally not distributed with the application ZIP.
