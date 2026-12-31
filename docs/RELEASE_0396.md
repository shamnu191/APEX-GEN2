# APEX GEN2 0396

This release continues APEX_0395_DigitalOcean_CMDOR. It keeps the DigitalOcean service and PRE_DEPLOY job configuration.

## Using this release

- On wide screens drag the divider between the list and details. Focus the grip and use the left and right arrows for 15 px steps. Double-click to restore that layout's default. Widths are stored per user, workspace and screen in this browser. Tasks continues to use its existing settings. On a phone, open the record and use Back to List.
- Use Search or Enter to apply the text in a search field. In a lookup this invokes the lookup only. A grouped filter has a single Search command. Clear is separate.
- Open Healthcare → Operations → ASN Booking Request. All includes both sources and every answered cycle in scope. A reopened request can have separate Pending and Completed cards. Completed means the coordinator submitted a response. Review each line for the outcome, reason and permitted ASN link. Physical delivery is a separate step.
- In a pending request use Allocate Batch and save a full split for one or more New ASN lines. Download Excel is available before entering ASN numbers. Fields D, E, G and M are empty for manual input. The time is 10 AM. Each row covers one receipt on one request line, combining locations only within that identity. If stock changed, reopen the affected line and review its selection.
- Save Batch & Download GL creates an auditable provisional letter with the next GL serial. Identical retries reuse its number. The PDF response carries the reference and a signed receipt. Only a verified, unchanged selection in that draft can fill column L. A failed first download leaves the selection saved without a verified letter. Browser delivery means the file response was received. APEX cannot observe whether the user keeps the file on the device.
- Keep the draft open until Submit Response. Neither download books, moves or reserves stock. The final reviewed submission checks live permissions and balances, posts the response and notifies the requester through the existing workflow.

## Deployment and rollback

Use the current App Spec and normal paired migration job. The single additive Healthcare revision 20261231_0396_asn_letters follows 20261230_0395_delivery in both migration profiles. It registers provisional GL numbers and exact proposal evidence. No new Life schema, data rewrite, permission key or environment variable is needed. Keep the original ASN workbook in the application tree. Packaging checks its byte digest. Web startup remains read-only. For a code rollback deploy the preceding compatible image with existing keys and both databases intact. Keep the additive table and serial history. Never stamp revisions or reset the GL counter.

## Three permanent rules

1. One application and login use independent Healthcare and Life PostgreSQL databases, sessions, grants and migration histories. Existing signed intercompany delivery remains in place.
2. The new register has a permanent BIGINT identity, foreign keys to task, request line, PO line and actor, and unique serial and selection constraints. Identifiers cross the browser boundary as strings.
3. The application scopes and counts the queue before paging in tens. History, batches and downloads load on demand. Live validation and existing event notifications remain authoritative. Resizing uses browser storage and makes no request.

## Release checks

The 0395 application and this build ran against the same paired disposable PostgreSQL 17 databases with synthetic data. The normal pre-deploy gate migrated Healthcare and verified both targets. The previous release also passed its paired read-only gate after migration. The migration did not rewrite existing tasks. The supplied DigitalOcean App Spec is unchanged.

The full register returned 533 distinct cycles across all pages, including 214 pending and 319 completed, ordered by queue time and permanent ID. Checks included both sources, an old response with a reopened request, delivered history, mixed line outcomes, no response on a cancellation, searches by PO, requester and request, empty pages, mismatched identities, stale submissions and denied access. During an in-flight GL download two concurrent final responses for one request produced one 100-unit booking. Counts became 213 pending and 320 completed. All remained at 533. Further attempts to submit, print a proposal or download its draft workbook returned a conflict.

Two simultaneous first downloads of the same proposal returned one serial, also present in both PDFs. A forced rendering failure rolled back the letter. Downloading left stock, reservations, responses, bookings and in-app notification counts unchanged. The workbook included separate 60 and 40 unit rows for one line, a pair of different POs sharing 00010 and distinct receipt identities with the same batch label. A changed split or an unrelated line could not reuse the letter. Workbook checks covered 25, 26, 200 and 227 rows, the original template digest, preserved XML parts, numeric time, real dates, literal identifiers, blank manual fields, filters, styles and validations.

Local browser checks used Chromium with rendered application pages, controlled responses and intercepted form submissions. Eleven desktop splits including both Tasks views responded to the keyboard. Pointer, keyboard, reset, viewport and storage checks covered two users and both workspaces. Resize produced zero network requests. Search and Enter were exercised on twelve desktop forms, mobile filters, dynamically inserted lookups and the isolated mobile inventory view. The mobile inventory search ran once per tap or Enter and did not fetch while editing. The ASN views were exercised at desktop and touch phone sizes, including a failed download and recovery. All 636 application HTML templates compiled.

### Local performance sample

Warm handler medians include authentication reads, with seven runs per operation and four for PDF. SQL counts include access checks. Timings in milliseconds are specific to this fixture. Pending page sizes were 15 in 0395 and 10 in 0396.

| Operation | 0395 SQL / elapsed / CPU | 0396 SQL / elapsed / CPU |
| --- | --- | --- |
| Pending | 9 / 11.14 / 7.31 | 8 / 9.01 / 6.15 |
| Pending search | 9 / 11.41 / 7.47 | 8 / 9.67 / 5.75 |
| Pending detail | 8 / 11.14 / 8.98 | 8 / 9.45 / 6.54 |
| Repeat GL | 19 / 98.86 / 65.44 | 23 / 104.68 / 71.58 |
| All | — | 8 / 9.35 / 5.96 |
| Completed | — | 8 / 8.56 / 5.67 |
| Historical detail | — | 9 / 9.69 / 6.21 |
| Excel, one / two PO lines | — | 16 / 73.08 / 46.30 and 16 / 73.33 / 46.24 |

The GL path now verifies and records its serial and selection under scoped locks. This added four statements and about 6 ms to a repeat download here. Shared locks cover only the chosen PO and its line before the request lock. Final response posting retains its own full commitment checks. The pending response payload changed from 2,217 to 1,948 bytes. Process peak RSS through the PDF check was 318,536 KiB before and 319,368 KiB after, reaching 326,280 KiB after Excel. PostgreSQL EXPLAIN ANALYZE showed 0.712 ms for Pending, 1.132 ms for All and 0.532 ms for Completed. Sorts used at most 26 KiB. These measurements did not justify a new queue index.

### Verification limits

The database checks used synthetic accounts and local request contexts. Outbound email was unconfigured. No production traffic, email delivery, live DigitalOcean cutover or external integration test was undertaken. Workbook verification used openpyxl and package XML inspection. Desktop Microsoft Excel was unavailable. Standalone mode and touch were emulated. Physical devices, installed PWA operation and every individual screen and grant combination remain unverified.

