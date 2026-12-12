# APEX GEN2 0305 — Database pairing and Sierra Life access

## Baseline and scope

This complete release continues `APEX_0304_DigitalOcean.zip`, SHA-256
`d929ac590c8117253ebe8b6119829792af17e75ca801c7fa8710c785b884a761`.
It preserves the full 0304 business cache, smart filters, allocation, invoice
remarks and deployment assets. The approved unified User Access interface is
retained. No Factory Account checkbox is restored.

The reported error was reproduced in isolated PostgreSQL by removing an
expected `intercompany_peers` row. The original `_access_pair()` converted
missing/self-referencing peer and identity failures into one generic message.
The original deployment check reported only a broad reciprocal-pair warning.
The two old standalone pairing commands could not perform an audited repair
of an incorrect peer in the combined application.

These findings establish the code path and a verified reproduction. They do
not identify which row is wrong in a deployed installation. Production
connection variables were not available during this build, so no production
database was inspected, paired, migrated or otherwise changed. The included
diagnostics establish the actual deployed state before repair.

## Corrections

### Specific pairing diagnostics

User Access now identifies the local workspace, permanent database UUID and
missing, self-referencing or invalid peer. Authenticated remote snapshot
comparisons identify the expected and observed UUID in each direction.
Missing schema remains a migration error, rather than being reported as a
permission validation failure.

`python -m tools.pairing status` checks the configured and actual database
names, workspace ownership, permanent identities and reciprocal peer values.
It uses the existing signed transport and a fresh challenge to verify the
event-signing key independently of the transport key. It never prints keys,
passwords or connection URLs. The existing administrator Intercompany Delivery
page also displays reciprocal pairing diagnostics and catches pairing failures
instead of returning an unhandled server error.

Runtime diagnostics do not change peers or business data. As with other
authenticated integration requests, replay-protection nonce records are
maintained. The deployment check described below is strictly read-only,
including nonce tables.

### Reviewed pairing-only repair

The new plan/apply workflow requires an existing active Healthcare
Administrator's permanent ID and a review reason. The signed review binds:

- Both configured connection fingerprints, database names, workspace owners
  and permanent instance UUIDs.
- Both exact previous peer records, including their timestamps, and proposed
  peer UUIDs.
- The reviewing administrator, reason, creation time, review digest and one
  immutable operation UUID.

Applying the plan requires its exact SHA-256 digest. Replacing an existing
conflicting peer additionally requires `--approve-conflicts`. Neither normal
startup, migrations, status checks nor a permission save auto-creates or
overwrites a peer.

The repair checks for references to an unrelated database in existing
intercompany mappings, inbox/outbox history and the Life Factory cutover
record. Such evidence blocks a peer-only repair. It is never reinterpreted,
retargeted or deleted. Correctly addressed pending events remain unchanged.

Life applies its own correction through the authenticated integration API.
Healthcare commits its own correction separately. Each database records a
permanent BIGINT repair receipt and audit event in the same transaction as its
local peer correction. No direct cross-workspace database write is introduced.

An interrupted acknowledgement or a failure after one side commits is reported
accurately. Retrying the original review recognizes the already-applied
receipt, completes the remaining local operation and rechecks reciprocity.
Exact duplicate retries do not duplicate repairs or audit events.

This workflow never invokes the Factory history transition, regenerates a
database UUID, remaps a business record, rotates a signing key, resets user
permissions or recreates an account. The old pairing command names delegate
to the reviewed combined-application tool; the unaudited legacy `pair` API
cannot modify peers.

### Reliable and bounded permission synchronization

The existing access-v1 signed outbox/inbox protocol, revision fences,
acknowledgements and administrator protections remain in place. Pending
access envelopes are checked against the current pairing before transmission.
An event belonging to another database is blocked and retained; the repair
never silently changes its destination.

Save Access gives a healthy acknowledgement up to two seconds to complete.
There are at most two in-flight request deliveries per application process,
with duplicate requests for the same event sharing their existing future.
Additional work remains in PostgreSQL's durable outbox, rather than an
unbounded memory queue. A slow destination produces a precise saved/pending
response while the original operation continues or remains available for the
existing worker and Retry Saved Access.

The predecessor loop remains bounded and does not jump past an undelivered
earlier revision. Post-commit responses use the acknowledged permission
snapshot; they do not make an unnecessary Life read after a Healthcare-only
save. A terminal rejection retains the intended selections and requires an
explicit reload of the actual saved permissions before a corrected change.

`recover-access` retries a bounded set of existing access-v1 events only. It
does not create new grants, touch unrelated shipment/order events or suppress
signed business rejections. View/Edit grants and revocation still take effect
through live authoritative permission checks, without an ERP restart.

## Permanent rules

| Rule | Release behavior |
| --- | --- |
| Centralized databases | One application/shared login; Healthcare `defaultdb` through `DATABASE_URL`; Life `apex_sierra_life` through `SIERRA_LIFE_DATABASE_URL`. Independent ORM sessions, local transactions and migration histories remain intact. |
| Permanent identities | Existing database/integration UUIDs and all existing business IDs are preserved. New repair receipts use BIGINT identity primary keys, a unique operation UUID and appropriate local actor foreign keys. Cross-database administrator references remain explicit external BIGINT identities. Returned permanent IDs are strings. |
| Performance | Local pairing checks use one indexed query reused per transaction/savepoint scope, bounded lock handling and no global authorization cache. Review-only conflict checks use indexed ranges. Access synchronization has a bounded request wait and reuses durable events. Existing browser business caching is unchanged. |

The legacy peer table's existing workspace primary/unique keys are preserved
for compatibility. No existing integration key is renumbered.

## Migrations and DigitalOcean

| Database history | New forward revision | Parent |
| --- | --- | --- |
| Healthcare local | `20261211_0305_pairing_repair` | `20261210_0304_business_cache` |
| Healthcare cloud | `20261211_0305_pairing_repair` | `20261210_0304_business_cache` |
| Independent Life | `life_0020_pairing_repair` | `life_0019_business_cache` |

The revisions create local `intercompany_pairing_operations` receipt tables
and two targeted outbox indexes. They do not populate or change a peer record.
The immutable shared migration helper is covered by both source integrity
manifests. Previously packaged migration bytes remain unchanged.

Continue using the existing reviewed migration process and DigitalOcean
PRE_DEPLOY command. The deployment gate verifies the reciprocal pairing from
its two independent, read-only database reports. Ordinary startup prints
specific issues while keeping Healthcare and the reviewed repair tool
available. The strict check returns a failure if pairing or signing readiness
is unresolved:

```bash
python -m deploy.predeploy_gate --check --require-pairing
```

The gate checks signing configuration readiness without attempting a signed
round trip, which would write replay-protection nonces. Use the explicit
pairing status command to verify authenticated communication. See
[PAIRING_REPAIR_0305.md](PAIRING_REPAIR_0305.md) for the complete reviewed
procedure and [PERFORMANCE_0305.md](PERFORMANCE_0305.md) for measured results.

## Verification boundary

Verification used two separately migrated PostgreSQL databases, the combined
Flask application, real signed integration calls, actual saved grant records,
HTTP request tests and preserved nonempty procurement/inventory/event data.
It included lost acknowledgements, partial repairs, stale/conflicting plans,
revocation and deployment checks enforced read-only by PostgreSQL.

Fresh repair fixtures had no Factory transition record, proving that pairing
repair does not run that transition. Protected Life-page tests separately
used a fixture representing an already completed historical transition, so
the existing business-page safety guard could be exercised without changing
it. No production transition was run or simulated against user data.

The release contains production application files, migrations, deployment
configuration and operational documentation. Temporary verification scripts,
test fixtures, sample data, logs and Python bytecode are excluded.
