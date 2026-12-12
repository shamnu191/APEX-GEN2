# APEX GEN2 0308 — Reviewed Administrator identity confirmation

## Why an ordinary permission save could still fail after 0307

The Life permission application resolves two local actors: the target employee and the reviewing Healthcare Administrator. The 0307 retirement tool correctly did not retire protected administrators. An existing administrator's unanchored local actor can predate the current Healthcare account even if its reserved actor name and email match. The unchanged incarnation check then rejects that actor. Retiring ordinary employees again will not resolve an administrator-side conflict.

Build 0308 labels the target-user and reviewing-administrator errors separately. It adds a distinct, explicitly reviewed same-person confirmation operation for existing Administrator bindings. An administrator whose old and new accounts cannot be independently established as the same person must **not** use this confirmation. Matching email, names and numeric IDs are eligibility checks, not proof of historical ownership. Use personnel records, an original review/backup, or other reliable independent confirmation. A conflicting established creation anchor, different email owner, noncanonical or ambiguous mapping, retired/blocked actor, inactive administrator, or pending local permission revision is not automatically repaired. The original 0307 retirement tool and its protections remain in place.

## Upgrade

Keep the existing database backups, signing keys, login system, database UUIDs, grants and repair receipts. From fully migrated 0307 no new migration or dependency is required. Healthcare remains at `20261211_0305_pairing_repair`; Sierra Life remains at `life_0022_retired_actors`. Verify on isolated restored PostgreSQL databases and use the existing PRE_DEPLOY gate. No account or identity is automatically changed by deploying 0308.

## Step 1: Read-only administrator discovery

Use the configured application console as a trusted operator authorized to review Healthcare Administrator identities. Substitute the actual reviewing Administrator ID when appropriate.

```sh
python -m tools.admin_identity_repair status --admin-id 1 --all
```

The command scans up to 25 active shared Administrators and lists their matching Life actor IDs, mapping IDs, creation dates and review status. For larger groups, use explicit `--user-id` values. The status `review_required` identifies an unanchored older actor whose existing reserved identity and email match the current Administrator. It does **not** independently establish identity. `already_verified` means no repair is needed. `no_existing_binding` means normal authorized creation can proceed. `blocked` means separate reconciliation is required. Do not override a blocker.

## Step 2: Private signed review plan

Only after independently confirming the same-person ownership of the exact accounts, create a new private review file. The example below is for a Healthcare Administrator ID 1 whose status output explicitly identifies Life actor ID 1 as a candidate; never infer the local ID from the shared ID. A second administrator can be included with an additional `--binding SHARED_ID:LIFE_ID` argument only after separate same-person confirmation. Do not include accounts that do not need repair.

```sh
python -m tools.admin_identity_repair plan --admin-id 1 --binding 1:1 --reason "Independently verified same-person ownership of the existing Administrator binding" --file /tmp/admin-review-0308.json
```

This command creates a signed review file (mode 0600) and prints a SHA-256 digest and the exact mapping changes, without changing business records. Review the proposed `before` and `after` anchors. Do not share the private review file, which includes account/contact evidence. It cannot overwrite an existing file. If a fresh review is needed, choose a new filename.

## Step 3: Apply only the verified binding

After the backup and independent ownership review, use the exact file and digest printed by Step 2. `--approve-same-person` is an explicit attestation that the selected old actor and current shared Administrator are the same person. Do not use it as a bypass for ambiguous ownership.

```sh
python -m tools.admin_identity_repair apply --file /tmp/admin-review-0308.json --confirm REVIEW_SHA256 --approve-same-person
```

The signed intercompany operation rechecks both database UUIDs, current active Administrator roles, local binding evidence, exact contact and reserved name, and the plan digest. The 24-hour plan is applied under the existing advisory identity locks, with row locks and compare-and-set of only a NULL `central_created_at` on the existing mapping. No existing non-null anchor is overwritten. A durable BIGINT repair receipt and audit event commit together in Life. The original local actor ID, mapping ID, roles, grants, supplier scopes, retirement fences, history and references remain unchanged. The same operation is safe to retry after an interrupted acknowledgement; never edit the review file. The Healthcare user table and existing database pairing remain unchanged. No direct cross-workspace writes are used.

The shared Administrator role is now projected in both directions for the current Life request: true for an authenticated central Administrator, false otherwise. This does not write the historical local role to PostgreSQL, and prevents a stale local role flag from being interpreted as a current central admin after demotion. The existing target identity guard and 0307 retirement generations remain authoritative. Signed access commands without an administrator creation identity are rejected rather than being applied against a newly reviewed administrator; resubmit those old commands after review. Previously terminal failed events remain historical failures; do not rewrite or replay them as new grants.

## Step 4: Verify the repair and fresh User Access save

Rerun Step 1; selected mappings should now be `already_verified`. Leave unrelated accounts unchanged. In Healthcare, reopen User Access, refresh the actual saved permissions, and make a **fresh** Sierra Life View/Edit selection for the target employee. Save Access and verify the authoritative Life acknowledgement, workspace visibility, login, permitted activities and revocation. Review the newly labelled error if a different target/reviewer conflict is reported. Keep previous 0307 retired actors and all existing procurement records; do not repeat pairing, Factory transition, or account recreation.

## Verification boundaries

- 64 targeted assertions using independent SQLAlchemy/SQLite databases and a PostgreSQL SQL-syntax adapter, simulated paired service transport, and the actual plan/signature and identity checks. They reproduced the administrator failure, exercised both exact reviewed anchors, rejected changed/tampered/expired plans and non-admin/conflicting bindings, and checked no change to existing account rows, 156 fixture grants, 1,000 historical order references, revisions, retired actors, and fences. The same receipt was reused without duplicate audit.
- All 56 prior 0307 fixture regression assertions passed again. Eight ORM role-projection assertions verified that the current shared admin role is projected without persisting a historical role change.
- 100 batched Life Administrator evidence snapshots used 100 SQL statements (35.72 ms in the local SQLite fixture run). The normal Save Access path retains its existing identity lookups; the new role-specific errors and creation-stamp check do not introduce additional database queries. No production performance estimate is inferred from these fixture results.
- All 605 immutable migration files across the five packaged histories passed the source-integrity gate. No new migrations or dependencies.
- This environment has no full Flask/Werkzeug/PostgreSQL runtime or live database connections. PostgreSQL advisory locking, actual signed HTTP integration, DigitalOcean deployment checks, and a complete live Save Access workflow could not be executed. The output is a complete source build candidate; the actual administrator identities must still be reviewed and permission saving verified on your staging/production environment.
