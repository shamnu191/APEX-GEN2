# Healthcare invoices and CSV reports · 0327

## Results on isolated PostgreSQL 17

The invoice lines file completed in **2.107 seconds** at the median, down from 4.902. A client reading slowly held a connection for **2.285 seconds**, down from 9.103. First byte now takes longer because the server prepares the file, closes the read snapshot and rechecks access before releasing any bytes. The browser shows progress during preparation.

Each paired value shows 0326 → 0327. Times are in seconds unless marked otherwise. Three samples per build for ordinary downloads include the first application request and two repeats. With three samples, nearest-rank p95 is the maximum. The slow and restricted cases are single observations. These are local measurements, with no production proxy or wide-area network.

| Download | First byte median | Full median | Full p95 | MiB/s at median | Median SQL calls | Median SQL execution ms | Median checkout hold | Median pool wait ms |
|---|---|---|---|---|---|---|---|---|
| 72,003 active invoice lines | 0.016 → 2.088 | 4.902 → 2.107 | 5.495 → 2.432 | 2.61 → 6.07 | 27 → 20 | 83 → 18 | 4.898 → 2.082 | 0.030 → 0.043 |
| 1,802 invoices via legacy export.xlsx | 0.016 → 1.096 | 2.793 → 1.097 | 3.256 → 1.155 | 0.25 → 0.63 | 27 → 20 | 419 → 44 | 2.790 → 1.092 | 0.031 → 0.038 |
| Register filtered to one 36,000-line invoice | 0.022 → 0.580 | 0.607 → 0.581 | 0.643 → 0.953 | <0.01 → <0.01 | 18 → 22 | 40 → 57 | 0.604 → 0.574 | 0.035 → 0.045 |
| 500 Sales Order lines | 0.026 → 0.229 | 0.366 → 0.229 | 0.368 → 0.412 | 0.31 → 0.50 | 35 → 39 | 128 → 86 | 0.363 → 0.225 | 0.031 → 0.039 |
| Slow invoice lines client | 0.024 → 2.289 | 9.107 → 5.782 | — | 1.40 → 2.21 | 27 → 20 | 68 → 14 | 9.103 → 2.285 | 0.036 → 0.036 |
| Restricted sales user, 40 invoice lines | 0.020 → 0.090 | 0.061 → 0.090 | — | 0.09 → 0.06 | 20 → 24 | 10 → 17 | 0.058 → 0.081 | 0.032 → 0.031 |

The small restricted download and some tail latencies regressed. Access checks and staging have a fixed cost. The final Sales Order projection was measured in a separate three-request run on the same migrated fixture. No unexpected HTTP failures or retries occurred in the timed downloads. An intentionally denied user received 403 in both builds. Peak process RSS sampled every 10 ms in the invoice runs was 324.5 → 300.0 MiB. The final Sales Order process peaked at 294.1 MiB. RSS includes the loaded application. SQL execution time measures driver execute events and excludes subsequent cursor fetches. Checkout hold measures the sum of checkout intervals per request.

## Reproduction

Use two isolated copies of the same synthetic Healthcare database and independent Life databases. Apply each build's own migrations. Include 1,804 invoices and 72,043 invoice lines. Give one invoice 36,000 lines, 1,802 more invoices 20 lines each including two cancelled invoices, and one multi-PO invoice three lines. Include BIGINTs beyond JavaScript's exact integer range, a partial cancellation, financial snapshots, long multiline remarks, Arabic text, leading zeros and spreadsheet formula prefixes. Include 500 Sales Order lines across five orders. Assign one restricted salesperson 25 order lines, two complete active invoices and only part of another.

Use authenticated unbuffered WSGI GET requests, one per timed report. Request the full lines dataset at /invoices/export.csv, the full register at /invoices/export.xlsx, the filtered register at /invoices/export.csv and full split view at /operations/export.csv. The legacy XLSX link returns text/csv. Measure to first yielded block and through iteration and close. Hash the full response bytes and compare output across builds. Simulate the slow reader by waiting 8 ms per yielded block. The two implementations chunk differently. Browser checks separately exercised native Chromium downloads on active and cancelled invoices and both Sales Order layouts. Each UI download issues one report GET, plus a progress GET after 600 ms and roughly once a second while preparing. Cancellation sends one protected POST. Browser-side progress requests are excluded from direct WSGI measurements.

Representative EXPLAIN ANALYZE with BUFFERS and JIT disabled showed the old invoice detail plan loading joined objects with an estimated row width of 8,546 bytes in one parent window. The new ordered scalar plan estimated 263 bytes and sorted 72,003 rows in 788 ms, spilling 15,648 KiB to PostgreSQL temporary storage. The old register ran a large projection for every 200 IDs. One 200-row window took 46 ms. The replacement full-register plan took 834 ms for all 1,802 parents. The end-to-end measurements above include every batch, authorization and serialization. No new invoice ledger index was required.

## Safety and remaining limits

- An anonymous temporary file holds one complete CSV. Allow local temporary disk space for simultaneous files. Two PostgreSQL transaction advisory lock slots cap active preparation across all workers. A slow download retains a file descriptor and a serving thread. Its database connection is already released.
- The progress table stores owner, job reference, state, row count and time only. A subsequent managed download removes entries older than two hours. Reports are never retrievable by job reference. Access, session version and Sales scope are checked again before handoff.
- Cancellation is cooperative. A running database statement can finish before the next check. The final handoff checks cancellation even when the pool lacks spare capacity for intermediate progress. Once ready, use the browser download manager. Closing a raw connection before the first byte alone may leave preparation running until handoff. A client that closed after two blocks took 0.099 → 2.202 seconds including preparation. All observed connections returned to the pool. Tests also exercised cancellation before start and during preparation, occupied slots, access revocation, a forced staging error and file cleanup.
- Universal invoice upload resolves repeated PO and line identities once per validation. The numeric Excel cell flags remain part of the identity and locked confirmation resolves sources again. In three warm runs on 36,000 rows repeating 500 distinct keys, median resolution took 0.328 → 0.110 seconds. This measures identity resolution alone. An independent 980-line upload across five invoices passed preview, locked validation, rollback, commit and repeat preview with zero new lines. An invalid additional row blocked confirmation.
- Direct Customer invoices without a PO now keep item IDs through preview, save and locked validation. A persisted test line retained both PO columns as null. Direct with PO, standard PO and exact booking selections also saved. Bad identifiers, invalid price, VAT or quantity, malformed booking selections, stale review, duplicate invoice numbers and missing permission were rejected. The invalid submissions left invoice, line, history and booking allocation counts unchanged.

## Partial searches and page ordering

A second paired run used isolated copies of the same fixture, on the same machine at the same time. The administrator ran each register service twice with default page size 10, compact invoice cards and the invoice route's transaction-local JIT setting disabled. Times cover service work including authorized ID counts and page rows. They exclude HTTP, page layout and browser work. Each service sample used a new request context. These two observations per case are diagnostic, with concurrent machine load and no reliable tail estimate.

| Substring and register | Matches / returned | 0326 first / repeat ms | 0327 first / repeat ms | SQL calls 0326 → 0327 | Representative plan ms 0326 → 0327 |
|---|---|---|---|---|---|
| Invoice number, SV-180 | 3 / 3 | 896 / 451 | 916 / 484 | 5 → 5 | 395.0 → 456.1 |
| Invoice item code, SVITE | 1802 / 10 | 535 / 1339 | 1112 / 718 | 5 → 5 | 621.0 → 587.7 |
| Same search, second page | 1802 / 10 | 573 / 568 | 680 / 623 | 5 → 5 | 849.8 → 733.5 |
| Invoice Arabic item name, جدي | 1802 / 10 | 795 / 660 | 578 / 582 | 5 → 5 | 758.3 → 765.0 |
| Invoice PO, 56789012341 | 1 / 1 | 226 / 307 | 209 / 202 | 6 → 6 | 82.2 → 84.2 |
| Sales Orders item code, SVITE | 500 / 10 | 31 / 13 | 27 / 10 | 4 → 4 | 1.1 → 0.9 |
| Sales Orders PO, 56789012341 | 100 / 10 | 10 / 11 | 13 / 9 | 4 → 4 | 0.1 → 0.1 |

The plan column uses the slowest captured statement from the first service call, including the page-card projection for the invoice-number case. EXPLAIN ANALYZE with buffers on the broad invoice item search still showed repeated per-invoice text aggregation and scans of the line ledger. The existing search must test item aliases, multi-line PO and facility text, historical references and whole-invoice access. The matched IDs are materialized once for count and page selection. No search index or search semantics were changed here. These measurements cannot establish a consistent sub-second response under load.

The broad search returned the same first-page and second-page boundaries in both builds. Newest and oldest invoice order terminate in the BIGINT invoice ID after date and creation time. Oldest pending uses pending time then ID. Sales Order defaults terminate in the parent or line ID, and numeric PO line sorting preserves leading-zero labels and ends in line ID. The invoice API accepts up to 500 per page. Sales pages use the saved list preference within the configured ceiling. UI lists still use OFFSET for numbered pages. CSV export does not depend on the current page.
