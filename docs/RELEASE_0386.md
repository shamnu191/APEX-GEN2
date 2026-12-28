# APEX GEN2 0386 · ASN Excel and workflow updates

## Re-uploading an ASN workbook

An exact repeat of a saved booking shows **Unchanged**. APEX matches the authorized ASN number in column D and checks any supplied PO, line, total and batch split. It retains the booking ID and existing reservations. The preview counts each ASN once, even with several batches.

Check the before and after columns when using an older workbook. Its populated fields can request a date, status, proforma or allocation change. A conflicting PO, line, booked quantity or replacement split causes an error. To check an existing booking without proposing any edits, keep the headings and fill in D alone. If a confirmation times out, check the preview again before retrying.

| Purpose | Columns to fill for an existing ASN |
| --- | --- |
| Change the date only | D and F |
| Approve New | D, F with a future Saudi date and G with Approved, even if a date was already saved |
| Cancel, reject or mark Not Delivered | D and G. K is optional and accepts up to 2,000 characters. Review the release and confirm it. |
| Keep other saved details | Leave the other fields blank. A status or date change needs just one row for a split booking. |

Download the supplied 11-column, 5,000-row workbook from Healthcare ASN Booking. The 6-, 7- and 10-column layouts remain supported. Use one PO line per ASN and one row per batch with its own quantity. A confirmed upload with a batch can reserve stock while the ASN is New. An unsplit New booking without a batch can stay unallocated. Approval is still required before dispatch. Reservation reduces availability and leaves on-hand stock intact.

The preview makes no business changes. Confirmation rechecks permissions, saved links, stock and booking state under lock. If the reviewed state has changed, preview again. An invalid group rolls back the import. An Excel closure without a reason retains the actor, time and transition and displays a dash. Manual closure rules are unchanged.

## Other changes

- Stock Adjustment has one Back to List control on desktop and mobile in both workspaces. It restores the tab's list filters, page and scroll where available.
- Healthcare invoices show NUPCO Trade Code next to the item details, preserving zeros and keeping the shared NUPCO Code separate.
- Request for Delivery searches on Enter or Search. It finds accessible matching POs before calculating balances, includes their eligible lines and shares work between counting and paging. Selecting a PO retrieves its lines once.
- A concurrent test found that locking the user row during notification reconciliation could block a recipient link while the ASN import held a lock needed by reconciliation. The checkpoint now uses PostgreSQL FOR NO KEY UPDATE with SKIP LOCKED. This permits recipient references while excluding a second checkpoint writer. Notification recipients and action rules are unchanged.

## Local verification

Disposable PostgreSQL 16.2 databases, generated records and test accounts were used. The test pair was initialized before pairing. The gate correctly rejected the earlier unpaired evidence. After verifying the identities, schemas and original evidence, the test setup recorded evidence bound to the pair. Both subsequent paired PRE_DEPLOY checks passed with no pending migrations and readiness returned HTTP 200. No customer database, production account or live deployment was used.

| Check | Observed result |
| --- | --- |
| Upload, update and retry | The browser downloaded the exact supplied workbook. A New booking reserved 60 and 40 across two batches. D and F rescheduled it. D, F and G approved it. The same booking and both allocations remained, with 100 reserved and zero issued. A repeat showed Unchanged. |
| Closure | All six combinations of New or Approved with Cancelled, Rejected or Not Delivered accepted D and G alone and released eligible stock once. A supplied reason was trimmed and recorded. Matching repeats passed and conflicting reasons failed. |
| Eligibility and rollback | Checked legacy layouts and deferred instructions, proforma, mixed uploads, extra allocation on approval, unknown ASN, line conflicts, missing approval date, ambiguous lots, dates, expiry, shortages, access changes and stock changes. An invalid closure confirmation rolled back an earlier creation in the same import. |
| Concurrency | Two attempts to create the same booking resulted in one creation. An overlapping notification checkpoint and import completed together after the lock correction. A retry retained the booking ID. |
| Navigation and invoices | Chromium desktop and phone-sized WebKit with touch and standalone iPhone presentation restored Stock Adjustment page 2, the pending filter, search and scroll in both workspaces. Checked the bulk review return control. Checked Healthcare invoice preview, full details and mobile item display with Item Code 00031, Trade Code 000987 and shared code 008888. |
| Search scope | For PO 00090059, both builds returned six lines across two hospitals with 3,600 ordered and 3,450 remaining. A restricted user saw three lines. Eight scoped responses matched across versions, including partial search, facility, area, pagination and empty results. No request occurred while typing. One search and one line lookup ran. |

### PO Delivery timing

The same local data and permissions were used for both builds. The fixture included 2,400 six-line POs, an additional 15-line control PO, 2,400 invoices, 4,800 invoice lines, 4,800 bookings and 1,200 DOE records. The old plan repeated aggregate work over 14,415 lines and recalculated balances for the count. The new search limits aggregation to candidate line identities.

| Measurement for 00090059 | 0385 | 0386 |
| --- | --- | --- |
| Chromium Enter to rendered result | 35,751.5 ms | 1,032.1 ms |
| Continue to rendered PO lines | 1,502 ms | 318 ms |
| Separate PostgreSQL EXPLAIN ANALYZE runs | 27,103 ms page and 18,842 ms count | 55.49 ms with count |

Browser timings are individual observations at 1366 × 768. Query plans were collected separately. Actual results will vary with data, load and network latency. The mobile check used emulation. Physical iPhone Home Screen use and live DigitalOcean cutover remain unverified.

## Deployment

Continue the existing paired 0385 DigitalOcean deployment with the same App Spec, environment bindings, sessions, keys and PRE_DEPLOY job. Include the Excel asset tracked under the Healthcare ASN Booking module. No new schema revision, additional service or stock backfill is needed. Existing 0385 batch instructions remain distinct from reservations. Deployment alone never reserves stock. Follow the existing readiness, drain and rollback procedure in DIGITALOCEAN_DEPLOY.md. Keep committed bookings and allocations intact on code rollback.
