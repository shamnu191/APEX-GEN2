# APEX GEN2 0353 · ASN Booking Excel export

This release changes the Excel download under Sierra Healthcare → Operations → ASN Booking. It continues the complete 0352 DigitalOcean package. The upload template and import, booking and stock operations, historical records, permissions, Sierra Life, Page Info behavior and deployment architecture are unchanged. No database revision, data correction or cache refresh is required.

## What changed

In 0352, both sheets reported the quantity still allocated at warehouse positions under Booked Qty. The supplied workbook had 109 zero values among 359 summary lines, including 56 New, 21 Delivered and 6 Approved lines. In a local reproduction, a 1,000-unit booking appeared as zero before allocation and 600 after a partial allocation. A completed 400-unit booking also appeared as zero.

- Column K now uses the saved OperationsBooking.booked_qty for each permanent booking line ID. It reflects amendments. The summary shows the quantity once per line. In Batch Details, only the first row for that booking carries the quantity. Continuation cells are blank.
- Column L shows the active physical allocation. The summary totals the current positions per booking ID. Batch Details retains each batch and location. A booking with no active allocation still has one detail row and zero allocated.
- Column M uses the ASN screen's verified lifecycle state and outstanding physical requirement for the individual line. A partial allocation still shows Allocation Required while stock is needed. Issued quantities affect the outstanding requirement. They never reduce the recorded Booked Qty. The original Status field remains the stored header status. Column N is Delivery Date.
- The export uses one streaming SQL statement for both sheets. It keeps the existing authorized listing, exact PO and line filters, invoice reference aggregation and active-position rules. Issued quantities are grouped before joining. A status filter reuses the state already verified by the listing. No inventory or booking write occurs.

## Local verification

Tests used the Flask export endpoint with authenticated test identities, isolated paired PostgreSQL databases and synthetic records. The fixture transactions were rolled back. Each generated workbook was reopened with openpyxl. Checks compared the ordered BIGINT booking and position IDs with separate database queries, then matched the worksheet entries and totals.

| Case | Observed result |
| --- | --- |
| 1,000 booked before allocation | Both sheets totaled 1,000 booked and 0 allocated. |
| 1,000 booked across two locations | Summary showed 1,000 and 600. Details showed 1,000 and 400, then a blank and 200. Releasing the allocation restored 1,000 and 0. |
| Full and partial fulfillment | A fully allocated 1,000 showed 1,000 allocated. Two partially delivered lines retained 1,000 booked each with 200 and 900 still allocated. Their allocation statuses matched the screen. |
| Closed and consumed positions | Delivered, Cancelled, Rejected, Not Delivered, Returned and Review lines retained their saved quantities with 0 allocated in the fixtures. |
| Amended booking | Changing the test line from 111 to 137 produced 137 on both sheets. |
| Mixed export | 16 booking lines and 20 detail rows reconciled to 10,031 booked and 3,470 allocated in both sort orders. The last booking also passed with three positions. |
| Repeated identities | Two bookings sharing ASN, PO, PO line and item remained distinct by ID. A multi-PO ASN kept its three lines. |
| Streaming | 1,015 lines and 1,019 detail rows reconciled to 109,931 booked and 3,470 allocated. A 300-unit booking crossed the 1,000-row fetch boundary with 125, 100 and 75 allocated. Its booked quantity appeared once. |
| Filters and access | Exact 000123 versus 123 and 001 versus 1, ASN and proforma search, state filters and no matches passed. A restricted user received only the two permitted lines on a three-line ASN. A user without matching scope got headers only. A user without module access was denied. |
| Older header state | With and without a status filter, a stored Delivered header missing delivery evidence showed Closed under Allocation Status. An Approved header with verified completed delivery showed Delivered. |
| Workbook layout | Both quantity columns were numeric with thousands formatting. Checks passed for dates, leading zeros, formula-like references as text, widths, location wrapping, frozen headings and filters through N and R. |
| Database activity | Instrumented exports executed one streaming data statement per workbook, with separate access checks when needed. No write or per-row query was observed. |

The read-only pairing gate passed. Local /healthz and /readyz returned HTTP 200, with readiness reporting 0353. Requests for earlier Page Info asset revisions in each workspace redirected to the current immutable files and returned HTTP 200. Release packaging verifies the extracted archive, local and cloud migration sources, the independent Life history and the retained Stage 2 App Spec.

## Deployment and limits

Deploy the full tree through the existing Stage 2 GitHub process. Keep the existing App Spec, stable keys, database pair and PRE_DEPLOY configuration. Keep web migration disabled. A code rollback to 0352 uses the same databases and restores the earlier export behavior.

This release does not repair downloaded files. After readiness reports 0353, download a fresh export using the original filters. Compare a known unallocated, split and completed booking with their saved quantities and sum columns K and L on each sheet. Update any external column-based report that reads the fields following Booked Qty.

No production database, live DigitalOcean rollout, native Excel session, production load test or end-to-end booking amendment workflow was used. The original workbook cannot establish the missing saved quantities. No values were inferred from that file. The tests covered the exporter with controlled lifecycle records and did not replay operational stock movements.
