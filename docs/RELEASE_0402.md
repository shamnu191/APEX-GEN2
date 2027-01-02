# APEX GEN2 0402

This release continues from the complete 0401 DigitalOcean CMDOR package. It changes Sierra Healthcare Inventory Summary and the loading display in both workspaces.

## Using Inventory Summary

Select a product in Stock by Item, then open Stock details. Each batch row covers the eligible positions for one 0401 product group, flavour, stock unit, exact batch text, manufacturing date and expiry date. Different commercial codes can contribute to the same batch. Leading zeros are significant. An absent flavour belongs only to the unassigned group. The existing approved stock unit aliases and label corrections apply.

Expand Locations reads the entire authorized group, combining positions by their permanent physical location within the warehouse. Booked is visible with Operations access. Available and Held Stock come from the existing balance calculation. Sales PO On Hold remains a distinct commitment. Avoid subtracting commitments again from Available.

The Batch cell shows only the batch number. Inventory Summary omits receipt references and technical record numbers in the desktop, mobile and workbook displays. The Flavour Stock worksheet retains commercial codes in their own columns and reports the grouped batch quantities. Ordinary Inventory and Item Analysis retain their own traceability views.

A merged row has no writable stock identity. When an action needs a specific receipt, choose a source by its item code, received time and quantity. Review its details before proceeding. A restricted source cannot be selected through another receipt's group. No historical positions, bookings, allocations or audit links are merged.

## Verification on PostgreSQL 17

- The supplied COMIDA example produced one row for 20250293, manufactured 07-07-2025 and expiring 07-07-2027. On Hand and Available were 72 PCS, Booked and Held Stock were zero. Batch 20250180 contributed the other 414 PCS. The item and Excel totals were 486 PCS.
- The 42 and 30 PCS sources returned 72 in one shared location and returned 42 and 30 separately across two warehouses. Restricting access to the first warehouse returned 42 and denied the second anchor. A mismatched product, batch filter or flavour also failed validation.
- Checked alternate item codes, leading zeros, separate MFG and EXP dates, incompatible units, active and inactive flavours, stock exclusions, quantity thresholds and a viewer without Operations data. The combined commitment example returned 950 on hand, 150 booked, 100 held and 700 available. A stale flavour review failed. A valid assignment affected only the chosen source in a rolled-back test transaction.
- A 201-receipt product produced 16 batches across two pages. A 101-receipt batch with 250 units reconciled across 22 locations on three pages. Source selection spanned 11 pages of ten or fewer. Row totals and counts use the full authorized set before paging.
- Chromium checked the desktop preview and location expansion, print media, and the full table renderer through its existing expand event. The mobile checks used iPhone 13 and iPad Mini emulation. The workbook was reopened and inspected with openpyxl. Fifteen Inventory, Item Analysis and Sales PO endpoint smoke checks returned HTTP 200. No production data was used.

## Local performance

The table compares 0401 → 0402 medians for the 201-receipt product with a scoped warehouse and Operations access. The mobile register had 518 visible products. Desktop measurements used seven warm calls per build in separate Flask workers. Mobile measurements used five alternating warm calls per build. Each series excluded its first call. Times cover the authenticated view function and response construction on the test machine. They exclude Internet transit and login. CPU is application process time. Sizes are uncompressed response bytes. SQL counts include statements issued inside each measured view.

| Workflow | Elapsed ms | SQL statements | CPU ms | Bytes |
|---|---:|---:|---:|---:|
| Desktop batches | 142.08 → 102.58 | 7 → 6 | 85.62 → 60.87 | 5,023 → 3,920 |
| Desktop locations | 95.07 → 56.17 | 6 → 3 | 61.99 → 29.28 | 948 → 3,345 |
| Filtered workbook | 276.94 → 201.53 | 2 → 2 | 128.10 → 100.29 | 19,184 → 9,174 |
| Mobile item list | 202.07 → 128.52 | 2 → 1 | 50.99 → 38.76 | 2,660 → 2,660 |
| Mobile batches | 608.34 → 156.51 | 8 → 5 | 125.86 → 81.74 | 5,485 → 2,533 |
| Mobile locations | 532.58 → 116.93 | 7 → 2 | 98.46 → 56.58 | 1,041 → 2,207 |

The location response grew because the first page now contains ten eligible locations across the full batch. The previous response covered a single receipt. The workbook comparison uses a product code search. Stock screens remain live under the existing selective cache policy.

PostgreSQL EXPLAIN ANALYZE with buffers showed repeated balance and metadata joins for filtered product reads. Computing scoped balances and commitments once removed a 40,401-loop lookup. The parent export plan dropped from 166,852 to 5,217 shared buffer hits. The grouped secondary sheet went from 1,379 to 4,811 hits and now includes physical booked and held totals. The main batch page plan used 5,229 → 4,670 buffer hits and 15.35 → 18.25 ms in one execution. The location page used 2,323 → 4,475 hits and 18.48 → 13.31 ms. The full views issued fewer queries. No new index was warranted by these tests.

## Navigation and deployment

See the [navigation traces and timing results](NAVIGATION_0402.md). The authorized Sales Order entry is labelled Sales PO in the tested launcher. A late invoice register update no longer displaces the destination's title.

Use the existing deploy/app.yaml and paired PRE_DEPLOY job. Keep DATABASE_URL pointing to defaultdb and SIERRA_LIFE_DATABASE_URL pointing to apex_sierra_life. The two histories retain 240 Healthcare and 57 Life revisions. The signing, pairing, session, worker and readiness settings remain in place. No new schema migration or backfill is required for 0401.

The paired migration and verification gates passed on the isolated 0401 upgrade and on a fresh local database pair. The initial unpaired bootstrap stopped at capability verification. The clean test used disposable peer identities and test cutover evidence before rerunning the gates. Existing installations retain their own evidence. Both /healthz and /readyz returned HTTP 200. Requests for the previous release's versioned host scripts redirected to the current assets in both workspaces.

Local measurements are indicative. Physical hardware, native Safari, installed-app cache rollover, every permission combination and deployment to DigitalOcean were outside this test. The bundled App Spec schema and policy checks were used. The provider CLI was unavailable.
