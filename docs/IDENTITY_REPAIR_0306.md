# Build 0306 — reviewed Sierra Life user identity repair

## Scope and safety

A reciprocal database pairing is not proof that individual user identities still belong to the same person. In the reported case, Life actor IDs 2 and 4 existed before the current Healthcare accounts, and their stored email owners disagree with their mapped Healthcare IDs. Both historical actors have existing permissions. Neither email matching nor the absence of audit events establishes historical ownership.

This limited repair retires stale active login bindings rather than moving historical accounts to another employee. It retains the original Life actor IDs, grant rows, role and supplier-scope rows, audit and business foreign keys. The old actor becomes inactive, its login email is cleared and its reserved username is released; the original binding/contact evidence is retained in a signed review receipt. Fresh Life projections are created only by the ordinary authenticated identity/access path, with no inherited historical grants. Administrators must explicitly review and grant the new access. The repair is not a general account merge or history transfer.

The tool rejects protected administrators, unresolved pending access, nonlegacy applied revisions, an incomplete conflict group, conflicting third-party actors and detected historical intercompany actor links or pending business events. Such cases require separate reconciliation. It rejects changed snapshots, mismatched UUIDs, invalid signatures/digests and unapproved retirement. A repair generation fences older access commands; an old signed request is not replayed as a new grant. Do not bypass a refusal using direct SQL.

## Deployment prerequisites

Use the normal independent workspace backup and migration workflow. Healthcare head: `20261211_0305_pairing_repair`. Life head: `life_0021_identity_repair`. No new Python dependency. The additive Life migration creates permanent BIGINT receipts and generation fences; it does not retire users. Confirm the configured database pair remains reciprocal with `python -m tools.pairing status`. The already successful pairing must not be repeated or reset. Run the migration and application checks against an independent restored/staging copy before updating production. Restrict console access to authorized deployment operators; the supplied active Administrator ID is validated by the application but the CLI requires trusted server-console access.

## Step 1 — inspect the actual conflict group

Use the same configured application console. For the reported four Healthcare IDs and reviewing Administrator ID 1:

```bash
python -m tools.identity_repair status --admin-id 1 --user-id 3 --user-id 4 --user-id 5 --user-id 6
```

This is a diagnostic read, not a repair. Check actual user creation times, mapped IDs, candidate Life actors, access revisions, pending status and blocking evidence. The command omits exact email addresses. The expected candidates from the earlier diagnostics are Life 2 and 4, but do not assume those remain the actual candidates. Review with the authorized Administrator before continuing. While unresolved, do not grant or use Life access for the affected accounts. If current evidence differs, stop and review.

## Step 2 — create a private review plan (only after Step 1 passes)

For the specific candidate group above, after confirming retirement is the correct choice:

```bash
python -m tools.identity_repair plan --admin-id 1 --user-id 3 --user-id 4 --user-id 5 --user-id 6 --retire-life-id 2 --retire-life-id 4 --reason "Reviewed retirement of stale Life login bindings; retain historical actors and grants" --file /tmp/identity-review-0306.json
```

The command refuses a conflicting or unsupported group and does not change mappings. The private plan contains account and permission evidence and must not be shared publicly or committed to source control. It is created exclusively with restricted permissions. Inspect the changes, reason, database instance IDs and review digest. Keep the file available in the same running console until completion. An unapplied plan expires after 24 hours. Do not change the file or its digest manually.

## Step 3 — explicitly approve and apply

Only after the authorized Administrator has reviewed the exact retirement and understands that old permissions will not transfer:

```bash
python -m tools.identity_repair apply --file /tmp/identity-review-0306.json --confirm REVIEW_SHA256 --approve-retirement
```

Replace `REVIEW_SHA256` with the actual plan digest. This is a Life-local audited transaction via the existing authenticated federation API, not a direct cross-database write. If interrupted, retry the exact same file/digest to obtain the existing receipt; do not create a different operation just because the acknowledgement was lost. A stale review requires a new inspection and plan. If historical references or other blockers are found, do not apply or force an identity correction.

## Step 4 — regrant and verify

Reopen User Access, reload each affected user, review actual saved Healthcare and Life permissions, select the intended Life View/Edit submodules, and submit a fresh authorized save. Do not blindly replay a previously rejected operation: a terminal failed update is not a pending grant. Pending access must be resolved before retirement; use the existing signed pending-access recovery workflow only for genuine still-pending operations. The retired historical actors remain inactive and their grants are retained for evidence. Current actors do not inherit those grants.

Check shared login, effective View/Edit, workspace visibility, logout/login, revocation, unaffected users, and original historical references. Use the existing strict pairing check to verify the database pair remains intact. Keep the repair receipt/audit history; do not delete original actors or downgrade the audit migration.

## Verification and limitations

The full source build was checked with 56 assertions using independent SQLite fixtures and adapters for PostgreSQL-specific SQL and application transport/runtime. These checks exercise the actual repair logic, tampered/stale review rejection, explicit approval, idempotence, blockers, preservation of 78 historical grant rows in the representative fixture, fresh actors without inherited permissions, and rejection of stale bindings. The offline PostgreSQL migration DDL was compiled; all migration source histories and packaged reference, PDF, Excel and business-cache asset checks passed. In a limited stable-actor lookup fixture, 100 lookups used 200 SQL statements in both 0305 and 0306; this is not a production performance benchmark. Additional bounded identity-repair reads and generation checks are intentional security costs. No live PostgreSQL migration, Flask/HTTP integration, browser workflow, or production database test was possible in this environment because the runtime dependencies were unavailable. The full deployment source gate could not complete for the same reason. This is a complete source build candidate, not a certification that the live user conflict has been repaired.
