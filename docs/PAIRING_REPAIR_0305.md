# Reviewed reciprocal pairing repair — Build 0305

This procedure repairs only the peer records connecting the already-existing
Healthcare and Sierra Life databases. Use it after the required 0305 forward
migrations are applied through the normal local or DigitalOcean deployment
process. Run the commands from the application root in the environment that
already contains the two approved database connections and existing keys.

It does not transfer Factory history, reset a database, change UUIDs, replace
permissions or create a separate database. Keep the existing connection and
signing values unless diagnostics establish a configuration error and the
correct existing value has been reviewed.

## 1. Inspect the actual state

```bash
python -m deploy.predeploy_gate --audit --require-pairing
python -m tools.pairing status
```

The first command is strictly read-only. It compares the identities and peer
records read independently from the two configured databases, checks database
ownership and reports signing configuration readiness. A missing or
conflicting pair gives exit code 2 when `--require-pairing` is selected.

The second command uses signed application communication. Its JSON output
identifies each actual database name, workspace, local instance UUID and
recognized peer. `authenticated_transport` and `event_signing_verified`
confirm both signing layers; `reciprocal` confirms the peer directions. It
does not expose credentials. Authenticated probes maintain the existing nonce
records; they do not change any peer or business record.

Expected relationships:

| Local database | Local workspace | Expected peer workspace | Expected peer UUID |
| --- | --- | --- | --- |
| `defaultdb` | `healthcare` | `life` | Actual permanent instance UUID read from `apex_sierra_life` |
| `apex_sierra_life` | `life` | `healthcare` | Actual permanent instance UUID read from `defaultdb` |

The UUIDs must be different. A wrong database connection, wrong ownership,
missing identity, shared/duplicate UUID or failed signing challenge must be
resolved before a peer repair is permitted. Never invent a UUID to make a
check pass.

## 2. Produce a reviewable plan

Use the permanent User ID of an existing active Healthcare Administrator:

```bash
python -m tools.pairing plan --admin-id YOUR_ADMIN_BIGINT_ID --reason "Reviewed the configured Healthcare and Life database identities" --file pairing-review-0305.json
```

Replace `YOUR_ADMIN_BIGINT_ID` with the actual ID. The command verifies the
administrator, checks both databases and signing layers, and checks existing
integration history for conflicting external identities. It then writes a
private review file with a new operation UUID and SHA-256 digest. It refuses
to overwrite an existing review file. No peer is changed.

Review the whole file, particularly:

- Each actual database name, workspace and permanent instance UUID.
- The exact old and new peer UUID in each `changes` entry.
- `unchanged`, `create` or `replace_conflicting_peer` for each direction.
- The administrator, reason and connection fingerprints.

The review binds the observed peer timestamps and connection fingerprints.
If these change before application, the tool requires a new review rather
than overwriting a later administrator's change.

## 3. Apply the exact reviewed operation

```bash
python -m tools.pairing apply --file pairing-review-0305.json --confirm SHA256_FROM_THE_REVIEW
```

For a plan that explicitly replaces a conflicting peer, add the separate
conflict approval after reviewing both exact UUIDs:

```bash
python -m tools.pairing apply --file pairing-review-0305.json --confirm SHA256_FROM_THE_REVIEW --approve-conflicts
```

The extra flag does not bypass history checks. If existing mappings, inbox or
outbox events, or the Life cutover record reference another database, the
tool stops. Those records remain unchanged. Such a situation requires
separate reviewed reconciliation of the actual historical connection; it
cannot be solved by retargeting saved events.

Life commits only its own peer/receipt/audit transaction through the signed
API. Healthcare then commits its own local transaction. The final response
contains both permanent receipt IDs, the original operation UUID and a fresh
authenticated reciprocal verification.

## 4. Recover pending access changes

After successful verification, reload Saved Access in the existing unified
User Access screen. Use **Retry Saved Access** for an existing pending change.
To recover a bounded group of saved access events from the application shell:

```bash
python -m tools.pairing recover-access --limit 25
```

The allowed limit is 1–100. The command selects existing unacknowledged
access-v1 events only, preserving their event IDs, stream revisions, users and
signed payloads. It does not retry unrelated shipment/order events. A saved
event for a different instance is retained and blocked rather than retargeted.
The result lists each operation and reports pending or signed rejected
results. A nonzero pending/rejected count produces exit code 2.

Once ready, administrators may grant View, grant Edit, change either level,
remove Life permissions or save both workspaces together. Edit includes the
applicable View/submodule activities. Ordinary Life submodule grants do not
require a Factory Account checkbox. Existing supplier scopes and protected
administrator rules remain enforced.

## Interrupted and failed operations

| Report | Meaning and action |
| --- | --- |
| `review_digest_mismatch` | Review/signature/confirmation differs. No approved mutation is accepted. Create and review a fresh plan. |
| `review_state_changed` | Connection, identity or peer changed after review. Inspect the current state before generating another review. |
| `conflict_approval_required` | Existing peer replacement lacks explicit conflict approval. Review the exact old/new identities. |
| `historical_identity_conflict` | Existing records identify another database. They are preserved; peer-only repair is blocked. |
| `transport_authentication_failed` | The integration transport did not authenticate. Restore the correct existing federation configuration. |
| `event_signing_mismatch` | Authenticated components disagree on event signing. Restore the matching existing intercompany key. |
| `repair_acknowledgement_pending` | Life may have committed, but its acknowledgement was interrupted. Retry the **same file and digest**, preserving the operation UUID. |
| `repair_completion_pending` | Life acknowledged; Healthcare completion failed or is unconfirmed. Retry the same reviewed operation after addressing the reported source failure. |
| `repair_final_verification_pending` | Both receipts committed; the final communication check failed. Run status or retry the same operation. |
| `pairing_busy` | Another transaction currently holds the peer correction lock. Retry the original access operation after that review completes. |

Exact repair retries return the existing durable receipt. Access retries use
the original outbox event and destination inbox receipt. Neither path should
be replaced with a new UUID merely because a network response was lost.

## Finish with the read-only release check

```bash
python -m deploy.predeploy_gate --check --require-pairing
```

The standard PRE_DEPLOY migration command remains compatible:

```bash
python -m deploy.predeploy_gate --migrate
```

Its existing `APEX_AUTO_MIGRATE=true` authorization is required in that job.
Migration application creates schema/indexes only, never a peer pairing.
Normal startup deliberately permits Healthcare administration while an
unresolved pair is being reviewed; affected Life permission changes remain
blocked until the actual signed pairing checks succeed.
