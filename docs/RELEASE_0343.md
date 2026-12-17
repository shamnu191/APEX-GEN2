# APEX GEN2 0343 · Pending Celiac Excel export

In Sierra Healthcare, open **Warehouse → Delivery Requests → Celiac → Pending**. Apply the filters and choose **Download Excel**. The single **Pending Celiac** worksheet includes all matching pages in queue order.

| Request Number | Area | Hospital | Requested Item | Requested Qty | Replacement Status | Proposed Item | Proposed Qty |
| --- | --- | --- | --- | ---: | --- | --- | ---: |
| DRQ1 | East | Clinic 1 | Mixed Loaf | 100 | Replacement Allowed | Rice Loaf | 60 |
| DRQ1 | East | Clinic 1 | Mixed Loaf | | Replacement Allowed | Oat Loaf | 25 |

This example totals **100 requested and 85 proposed**. Sum column E across the complete set of requested lines and column H for physical proposal quantities. Filtering down to a second replacement can hide the original quantity, which appears only on the first row for that request line. Units display through Excel number formats. The first request number for each request has a note with the recorded bread and meal counts.

## Matching and scope

The previous export grouped proposals across a request, losing the link between original lines and proposed items. This version keeps the line and item IDs, groups splits within each line, and attributes shared stock once to the recorded owner. Separate lines for the same item stay separate. Before PO selection, the saved calculation supplies the requested items. With no active proposal the last two cells stay blank.

The current preparation takes precedence even after all its allocations have been released. Otherwise the report uses eligible saved responses and the latest active suggested alternatives from the current cycle. A proposed quantity is a proposal and does not confirm a booking. The download uses the existing live Warehouse authorization and queue predicates. One report query reads the filtered data in batches. The export performs no business writes.

## Verification

Local checks used an authenticated Flask client, isolated PostgreSQL databases and synthetic records. The generated workbook was reopened and checked for numeric cells, unit formats, literal text, request notes, the eight headings and an A-to-H filter through the final row.

- Verified the example above, Original Only and Replacement Allowed, a request before PO selection, multiple lines, repeated items, responses entered out of line order, split batches and locations, and a shared group whose owner was the second requested line.
- Verified released allocations, an empty active preparation, withdrawal, expiry, a mismatched workflow cycle and a revised suggestion. Compared request, response and stock records before and after export.
- Matched all 16 pending requests over two pages in both queue directions. Checked text, reference and date filters, no matches, invalid download criteria, restricted scope and signed-out access. Moving a request out of Pending excluded it from the next download.

Excel supports 1,048,576 rows per sheet including the header. Oversized reports and quantities that Excel cannot represent accurately return a validation error. Checks used local test data. No live deployment or production data access was performed.

## Deployment

Based on APEX_0342_DigitalOcean.zip. The change is confined to the Healthcare report and release identification, documentation and packaging checks. Stage 2, both database histories, signed synchronization, permissions, workspace tabs and all browser assets are unchanged. A fully deployed 0342 installation requires no new schema, settings or keys. Follow the [deployment guide](../DIGITALOCEAN_DEPLOY.md).
