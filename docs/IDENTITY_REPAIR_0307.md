# APEX GEN2 0307 — Global Life identity review and historical actors

## Scope and protection

Build 0307 continues 0306. It does not reset the databases, repeat Factory cutover, change the reviewed intercompany peer UUIDs, delete historical accounts, transfer old grants, or automatically merge current employees with retired Life actors. The previous account-incarnation and permission-generation fences remain in effect. The Healthcare login accounts and grants remain untouched by retirement. Current users receive a new independent Life actor when authorized through the normal User Access flow, with only newly reviewed grants.

The new archive `life_retired_actors` keeps a permanent BIGINT receipt-linked record of each retired local actor, its former shared User ID, and its former mapping ID. The local user and all existing foreign keys, grant rows, role records, and audit records remain intact; the retired login is blocked and its email is released from the old projection. Already reviewed retirements from 0306 are backfilled into the archive by the additive migration. No new retirement is performed by deployment.

The reviewed repair can now retain actor references in the existing mirror-only order and master tables (including items, suppliers, purchase orders and purchase-order cancellation requests). In signed Life-to-Healthcare order messages these archived actors are represented only as historical dependencies, never resolved as a current Healthcare login or used to create a new account. Healthcare still requires the mirrored rows to exist and does not write them from Life. When incoming Healthcare snapshots name a reused shared ID, eligible historical Life actor foreign keys are preserved. Genuine writable Factory dependencies, explicit user integration mappings, affected pending business events, protected accounts and accounts with acknowledged nonlegacy access require separate reconciliation; the tool stops rather than guessing. A historical reference is not itself evidence that two people are the same.

Global discovery examines all non-retired Life actors in bounded keyset pages. It detects account-incarnation conflicts even when email has not changed, identifies missing or ambiguous central mappings, and reports connected conflict groups. A global candidate is not permission to retire it. The detailed plan verifies the full affected group, ownership, current revisions, related email owners, pending events, and the permanent paired database identities. Conflicts requiring manual review are not silently repaired. The explicit combined plan is bounded to 25 shared IDs; larger or unresolved cases must be reviewed as complete connected groups.

## Upgrade

Use the normal reviewed DigitalOcean PRE_DEPLOY process on a staging copy first. Back up both databases. From 0306, Healthcare stays at `20261211_0305_pairing_repair`; Life advances to `life_0022_retired_actors`. Keep all current environment variables, signing keys, peer identities and migration histories. No new Python dependencies are introduced. Do not downgrade the archival migration or re-run the Factory transition.

## One global review

Run from the configured application component console using your authorized central Administrator's permanent ID (1 in the reported installation):

```sh
python -m tools.identity_repair status --admin-id 1 --all
```

This is a read-only scan. Check `candidates`, `manual_review`, and `review_groups`. The scan does not alter grants or logins. For detailed review of the earlier four-user conflict, the existing `status --admin-id 1 --user-id 3 --user-id 4 --user-id 5 --user-id 6` still works. Historical mirror references are listed under `retained_historical_references`; unresolved references remain under `blocking_evidence`.

After reviewing the global diagnostic, create a new private review file:

```sh
python -m tools.identity_repair plan --admin-id 1 --all --reason "Reviewed retirement of stale Life login bindings; preserve original historical actors" --file /tmp/identity-review-0307.json
```

This command changes nothing in either business database. If a combined review cannot be validated, use a complete conflict group from the diagnostic with explicit `--user-id` and `--retire-life-id` arguments, or resolve the reported blockers first. Never change the generated digest or the review JSON. Keep the file private; it contains account/contact and permission evidence. Old unapplied 0306 v1 review files cannot authorize 0307's expanded scope. A fresh v2 plan is required.

Only after an active administrator has verified the exact candidates, retained historical references, and intended consequences, apply that exact file and digest:

```sh
python -m tools.identity_repair apply --file /tmp/identity-review-0307.json --confirm REVIEW_SHA256 --approve-retirement
```

Use the actual digest printed by the plan. No historical permission is carried into a new login binding. Retry an interrupted operation only with the same file and digest. An unapplied review expires after 24 hours. Reopen User Access after a successful retirement, reload the actual permissions, and explicitly select the Life View/Edit permissions for each affected current user. Do not retry terminal rejected access changes as if they were pending; the identity-generation check rejects pre-repair permission commands. Continue to use the existing pending recovery for genuinely pending unaffected operations. Verify sign-in, View/Edit, immediate revocation and procurement workflows on staging before applying to production. `python -m deploy.predeploy_gate --check --require-pairing` remains the strict read-only pairing check.

## Verification boundaries

The targeted fixture checks use real SQLAlchemy/SQLite data and PostgreSQL-specific SQL adapters, a simulated authenticated transport/source, and actual pure identity-review and historical-actor functions. They verify the reported six reference types, global conflict classification, complete group and explicit approval, changed-plan rejection, idempotent retirement, preservation of 78 example legacy grant rows and original order foreign keys, historical marker validation, and stale permission rejection. The archive migration compiles to PostgreSQL DDL and all five migration source histories and asset checks pass. The archive is looked up by user ID for retired outbound actors only; ordinary outbound actor graphs do not make an extra archive query. A batched inbound archive/fence lookup replaces the former fence-only lookup. Historical foreign-key discovery uses one SQL statement with bounded existence probes, not full per-user business scans. These are targeted fixture measurements, not production performance or integration certification. The environment lacks the full Flask/Werkzeug/PostgreSQL runtime, so actual migrations on PostgreSQL, signed HTTP integration, complete procurement round trips, and live user saves must be verified independently. No live account or database was modified here.
