# APEX GEN2 0399

## OneDrive attachments

A version tag can change when a file's metadata changes. A tag mismatch by itself does not identify a changed photograph. The earlier alert came from the removal path, before the contents had been read. The original production event and who initiated it can only be determined from that file's history.

After the paired databases are ready, each workspace checks pending removals and expired removal claims. This pass never asks OneDrive to delete a file. It checks the original owner, document type, drive, item, folder ancestry under the approved Apex workspace, exact stored name, byte count and original SHA-256. It reads the version again after hashing. For a match it reactivates the same attachment and saves the verified tag. If an earlier verified deletion completed, full absence checks must agree before the slot is released. Required replacements remain required. A missing item without matching deletion evidence stays reserved for review.

Open **Document Storage Settings → Recovery** in the relevant workspace to see the latest outcome per checked file and the ten most recent checks. On an individual record, **Refresh** rereads local attachment information. **Verify & Restore** runs a fresh read-only check for an administrator. **Retry removal** requires a separate, explicit confirmation and can remove the verified original from OneDrive. Use it only when deletion is intended. Do not overwrite or rename an uncertain file to try to clear its status. Check the original location and the reported reason first.

Workers take one expiring claim at a time. The file ledger and events record progress across restarts. Transient failures have bounded retries after 30 seconds, 2 minutes and 10 minutes. Once the queue is empty the worker exits. It does not scan healthy documents in a loop. File transfer and verification run outside database transactions. An explicit removal records verified intent before a conditional delete against the exact item and tag.

## Inventory screens

- Healthcare Damage and Samples keeps the previous list when opening Damage, Samples or New Record. Earlier records carry the list context back. The main footer has 14 px of space below the table. Back to Inventory remains separate.
- Stock Adjustment in both workspaces shows ten authorized requests per page with an exact count, numbered buttons and Previous and Next. Search or press Enter to apply a term. Changing status starts at page one. Opening a request preserves the list context. A page change updates the table and footer. Excel uses all authorized matches and all their lines. Bulk review has its own selection and live checks.

## DigitalOcean

Start from the existing app configuration with its two independently paired PostgreSQL databases. Keep the delivered App Spec, runtime secrets, signed intercompany transport, readiness checks and drain settings. Keep automatic migration confined to PRE_DEPLOY. No new environment variables or OneDrive grants are needed.

Healthcare stays at `20261231_0398_proofs`. Sierra Life advances from `life_0056_task_files` to `life_0057_invoice_files`. The additive table gives each invoice file link a permanent BIGINT identity and local BIGINT foreign keys. The previous Life handler tried to write an invoice column absent from the original Life file table. The new link preserves history without changing existing file rows or invoice statuses. No historical migration was edited.

Let the existing paired gate finish, confirm /readyz and /healthz and allow older workers to drain. Check each workspace's Recovery counts and open the affected record. Confirm the same attachment can be previewed and downloaded and that stock still matches. If access or content could not be verified, keep the original file for review.

## Verification on isolated PostgreSQL pairs

Tests used generated business records and a controlled OneDrive provider. No production data was accessed. A synthetic 6,190 KiB camera JPEG and a 1 PCS pending-clearance record reproduced the reported case. The original file link, position, pending quantity and audit history were retained. Checks covered the following cases.

- After readiness the automatic worker restored the original file and version. Preview and download returned the original bytes. An immediate second pass produced no new event or file read. Recovery sent zero DELETE requests. A subsequent confirmed removal used the new verified version exactly once.
- Equal-size changed bytes, ID substitution, a renamed or moved file, the wrong workspace root, a missing digest, missing data without verified intent, a concurrent version change, a 412 response, permission loss and timeouts retained the link. A simulated lost response after deletion was reconciled after checking absence. Two workers on one expired claim verified a single copy. An active lease and an in-progress upload were skipped.
- Two damage proofs and an independent destruction form were checked. Removing one proof left the others in place and the mandatory slot required replacement. A fresh file satisfied it. The task tests checked both workspaces, task association, recovery and single confirmed removal. The Healthcare POD and GR round trips retained their invoice statuses.
- Chromium at desktop width and with iPhone 13 and Pixel 7 profiles returned from Damage, Samples, New Record and earlier records. Search, second-page navigation, the draft warning and the 14 px footer gap passed. Camera input used a test JPEG. Selecting, previewing, canceling delete, refreshing, closing and returning to the list generated zero removal requests.
- Both registers were checked with 0, 1, 10, 11 and 47 requests. A stale last page clamped to the last valid page. Viewer scope, revoked supplier access, Action Required, status, search, numeric page links, Back to List, selection across pages and Select All were checked. Two lines per request produced 94 rows for the full export, 22 rows for 11 matches and 2 for a single export. One live bulk approval per workspace posted exactly two ledger movements. Duplicate and stale submissions were rejected with HTTP 409.
- The 0398 and fresh 0399 database pairs passed the paired migration and read-only checks, reciprocal access checks, Factory transition checks and the document registry check. The first cold readiness probe during concurrent local builds timed out and returned 503. The retry passed and the complete attachment suite finished. The production readiness limits were preserved.
- All 14 Healthcare and 5 Life groups passed registry, ownership link, view/edit policy and unavailable-record checks. The provider received no request for an unavailable owner. File operations covered item photos, labels and SFDA, Sales PO, purchase orders, delivery requests, transfer verification, shipment and receipt evidence, damage evidence, GL, ASN, shelf proofs, invoices and tasks. Tests also covered Life orders, requirements, dispatches, tasks and GR. An existing delivery note proof was restored and removed with its history retained. New upload on that undelivered note stayed disabled. Individual customer-defined types and all possible grant combinations were outside the test sample.
- Drag-and-drop, camera and file selection were exercised on the same damage form. The browser recorded no removal request. The Action Required return link retained its pending scope. Rapid page clicks in both workspaces kept the newest results. A rejection reduced eleven pending matches to ten and the previous second page correctly returned the first page. Item, batch and location pickers opened.

## Local measurements

The page-turn comparison used the 0398 register function and original template and the 0399 partial response in the same local application harness. The synthetic data set had 47 requests and two positions per request. Results are medians of 21 alternating warm requests after four warm-up rounds. Response bytes are before compression. SQL counts include request authorization in the target workspace.

| Page turn | Response time | Request thread CPU | SQL calls | Response bytes |
|---|---:|---:|---:|---:|
| Healthcare 0398 | 94.30 ms | 82.31 ms | 14 | 176,067 |
| Healthcare 0399 | 65.90 ms | 53.96 ms | 14 | 6,044 |
| Life 0398 | 146.18 ms | 123.13 ms | 15 | 152,544 |
| Life 0399 | 127.69 ms | 105.77 ms | 15 | 6,154 |

The in-range register itself used one SQL statement. Counting and creating the numbered links added some processing. Over 31 warm calls the register helper increased from 3.34 to 3.78 ms in Healthcare and 8.05 to 8.77 ms in Life. The smaller response reduced the overall page-turn time in both workspaces. PostgreSQL EXPLAIN ANALYZE showed 13 shared buffer hits in Healthcare and 16 in Life in both versions. Healthcare sort memory fell from 37 to 30 KiB. This sample did not justify another register index. A page beyond the last result may use one additional query to clamp it.

A damage attachment change takes the single-proof metadata route. With one attached proof, reading the whole record took 45.56 ms, 16 SQL calls and 1,833 bytes. Rereading just that proof took 38.71 ms, 11 SQL calls and 877 bytes over 11 warm comparisons. Both read paths avoided OneDrive. In the isolated attachment listing comparison, 13 calls used 54 queries in each version, with median times of 21.67 ms in 0398 and 24.61 ms in 0399. The original 0398 metadata-only failure read zero file bytes. Verification deliberately streams the full original once and rechecks the version before any deletion. Local timings do not estimate Microsoft network latency or production throughput.

## Limits

The bundled App Spec schema, package policy and both migration profiles were checked locally. The separate doctl schema-only command could not run because the executable was unavailable. The delivered deployment checks remain intact. There was no DigitalOcean deployment, live Microsoft Graph call, production proof recovery or physical phone test. Excel exports were read back programmatically.
