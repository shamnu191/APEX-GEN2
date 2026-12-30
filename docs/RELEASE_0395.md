# APEX GEN2 0395

Based on the 0394 CMDOR application. This release changes four workflows.

## How to use the changes

- **Healthcare → Delivery Notes**. Open a fully delivered note. Below Physical Deliveries, choose or drop one signed proof. The stored name uses the note reference. Editors can remove and replace a proof. Preview and download use the saved file. Proof remains optional and separate from the generated PDF, invoice documents and transfer verification. Earlier delivered notes qualify even before reconciliation. An amendment retains the file history.
- **Tasks in both workspaces**. Cancelling the picker keeps the task draft open with queued files and returns focus to Add files. Cancelling the dialog itself still closes it.
- **Healthcare → Transfer Out → Customer Delivery**. Select invoices and delivery notes across searches and pages and choose Load Selected Documents. Expand an item to review or change its included amount on each source line. Ordinary picking combines compatible quantities. Source allocations, restricted stock and replacement coverage stay traceable. Resolve any warning about shared invoice and note coverage before combining those documents. This protects against issuing the same obligation twice.
- **Healthcare → Warehouse → Delivery Requests → Reject**. For a delivery already made, check Mark as Delivered and enter at least one of the invoice reference, actual delivery date or remarks. The action closes the current cycle and replies to the requester. The invoice number is only a reference. Confirmation time is recorded separately. This action creates no stock issue, booking, sales or financial document. With the box clear, the ordinary rejection still requires its reason.

## Deployment and rollback

Use the existing paired PRE_DEPLOY job and App Spec in `deploy/app.yaml`. Keep database bindings, profiles, secrets, signed messaging and the web startup command unchanged. The job applies the Healthcare revision `20261230_0395_delivery` after `20261230_0394_task_files`. Both Healthcare migration profiles contain the same change. It adds proof links and a Warehouse confirmation table with one entry per request and cycle. There is no Life schema change or historical data rewrite.

Allow normal readiness checks on both databases before switching traffic. After cutover, check the two workspaces and the four flows above. In Healthcare **Document Storage Settings → Delivery Notes → Delivery Note Proof**, assign the approved folder under the workspace OneDrive root and verify the allowed types and size before the first upload. A missing destination does not prevent delivery. Use an authorized test note to verify the signed file, viewer access and removal. If rollback is necessary, redeploy the 0394 application with its original bindings and keep the additive tables and revision intact. Earlier code lacks the new controls. Retain 0395 records for use when returning to this build.

## Three permanent rules

1. **One application, one login, two independent workspaces and two centralized PostgreSQL databases.** Healthcare uses `defaultdb` via `DATABASE_URL`. Life uses `apex_sierra_life` via `SIERRA_LIFE_DATABASE_URL`. Separate sessions, transactions, permissions, caches and Alembic histories remain in place. Intercompany changes use signed outbox and inbox messages.
2. **Permanent identities.** New records use BIGINT primary and foreign keys. Browser IDs travel as strings. Document kind and ID, line ID, position and request cycle determine the affected records. Stable technical control IDs and existing business references are retained.
3. **Performance and accurate results.** Searches use explicit submission, scoped counts, deterministic ordering and ten candidates per page. Selection spans pages. The server batches the selected document load, keeps per-line coverage and revalidates permissions, eligibility and balances under lock. File metadata is local to the selected note. Content loads on demand. Request updates use the existing commit-driven notifications.

## Local verification

Disposable paired PostgreSQL databases with synthetic working records were used. The 0394 gate accepted the upgraded pair and the 0395 checks passed. The App Spec was checked with the packaged validator and doctl schema validation. No production configuration was changed.

- **Proof**. Verified old and newly completed notes, pending, partial and cancelled status, record switching, wrong owner, viewer and editor access, duplicate prevention, failed upload and retry, retrieval, removal, replacement and retained history. The real document service and database used a simulated remote storage provider.
- **Task picker**. Reproduced the 0394 close on an input cancel. Chromium at 1330 and 390 CSS pixels kept the populated draft, focus and queued files in both workspaces. Repeated cancellations sent zero writes. Adding a third file and submitting produced one create and three upload requests at the simulated HTTP boundary. Dialog dismissal was checked separately.
- **Customer Delivery**. Checked single and mixed selections, two invoices, two notes, duplicate and repeated lines, item identity, incompatible destinations, unit validation, ambiguous coverage, partial quantities and stale availability. The 80 + 50 + 30 PCS case showed 160, then 110 after removing the 50 PCS document. A separate 120 PCS confirmation used 70 and 50 at two positions. The verification PDF, stock and original balances agreed. Concurrent confirmations returned the same transfer. Injected failure rolled back. Checked approved ASN allocation, replacement and internal transfer paths separately.
- **Warehouse**. Checked both entry points, ordinary rejection, toggle and cancel, blank input, invalid dates, all seven nonempty field combinations, leading zeros, separate accounts, denied access, concurrent answers and retries. The requester and Warehouse details retained the green status and supplied fields. In the notification test four pending reviewer actions cleared after commit, one requester alert appeared and rollback and retry produced no alerts.

### Service timings and database work

Same local fixture, one warmup then four trials per path. Times are median milliseconds. SQL counts include writes. The posting benchmark rolled back after each run and excludes the outer commit, browser and network. The 0394 column measures the underlying service with the same input, including multi-source calls unavailable through the old picker.

| Path | SQL 0394 → 0395 | Elapsed ms 0394 → 0395 | Process CPU ms 0394 → 0395 |
| --- | --- | --- | --- |
| One invoice | 17 → 13 | 69.9 → 73.6 | 39.3 → 37.8 |
| Two invoices and one note | 26 → 17 | 155.2 → 111.5 | 97.6 → 69.6 |
| Eight invoices and four notes | 77 → 17 | 714.5 → 113.3 | 530.7 → 67.5 |
| Confirm twelve documents | 259 → 70 | 1542.6 → 500.9 | 1151.7 → 325.6 |
| Delivered note details | 38 → 40 | 300.4 → 204.6 | 141.6 → 132.8 |
| Pending note details | 30 → 31 | 253.7 → 226.5 | 130.2 → 163.1 |
| Warehouse rejection | 25 → 25 | 35.5 → 24.3 | 19.9 → 18.7 |
| Manual confirmation, new | 27 | 27.9 | 21.2 |

Whole-process peak memory was 345,884 and 351,172 KiB. Single-source elapsed time and pending detail CPU rose in this sample. The extra detail reads check local proof ownership and configuration. The largest savings came from batched reads and coverage writes. PostgreSQL plans were inspected for source retrieval and reconciliation. New indexes support proof history, file identity and uniqueness per request cycle. These small local measurements do not predict hosted latency.

### Live checks still required

No live DigitalOcean rollout, production database restore, Microsoft OneDrive tenant access or deployed notification transport was exercised. Browser checks used Chromium desktop and touch emulation with selected HTTP fixtures. Native picker dismissal by platform controls or mobile Back, installed PWA behavior, actual task file persistence through Microsoft storage and production-scale timings require a device and deployment check.
