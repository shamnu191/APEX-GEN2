# APEX GEN2 0401

## Using stock across codes

Sierra Healthcare matches the complete Item Master name after trimming and collapsing whitespace and ignoring case. Digits, strength, punctuation and flavour text remain significant. Each source keeps its own item, receipt, flavour, warehouse, location and position identifiers. The PO keeps its original item, commercial codes, price and quantity history.

Search Inventory Summary by either code to see one balance for the compatible product. Open the detail to see the actual codes and receipts. Incompatible units stay separate. PO and inventory details flag other units. The same name alone never authorizes stock use. Inventory and posting checks still apply, including user scope, unit, shelf life, status, existing commitments and the exact selected position.

An original-product request can use stock from another compatible code with replacement disabled. A warehouse can split it between receipts. A product with a genuinely different name follows the existing replacement workflow. When an item is renamed, future choices follow the current name. Existing allocations and returns retain the recorded positions. If an administrator selects only part of a mixed allocation for inventory removal, revise that commitment first.

The matching key is computed from current master data in PostgreSQL. The minimum ID used to group quantities is temporary and carries no business ownership. Proposals do not reserve stock. Confirmation rechecks current availability against locked stock. The original ASN pallet rule still uses the requested line quantity and the commercial item's capacity.

## Deployment

This distribution continues APEX_0400_DigitalOcean_CMDOR.zip. Keep the existing App Spec, encrypted deployment settings, paired identities, session keys, readiness checks and signed intercompany transport. Healthcare continues on defaultdb through DATABASE_URL and Life on apex_sierra_life through SIERRA_LIFE_DATABASE_URL. No new database, backfill or Alembic revision is required.

Run the existing paired PRE_DEPLOY job before serving the build. Its reference index step creates the Healthcare name expression index concurrently and verifies the result. No Life index was added. The index is compatible with 0400. During rollout, let older requests finish and reopen stale selection screens if availability changed. Restarting the prior release leaves the additive index in place.

Fresh local PostgreSQL 17 installation and a separate upgrade from a 0400 dump passed the paired migration and check gates. The empty databases were provisioned with disposable pairing and cutover evidence after migration. An unpaired initial check correctly stopped before those prerequisites were present. The 240 Healthcare revisions and 57 Life revisions kept the same heads. Source verification covers local and cloud migration profiles. The included App Spec and bundled schema passed the repository's offline policy validation. The DigitalOcean CLI was unavailable. No managed deployment, rolling traffic handoff, live external account, certificate, OneDrive or mail delivery was exercised.

## Verification on isolated data

- A and B had different IDs, item codes and NUPCO references. B supplied 800 PCS with 150 booked and 100 held. A had 450 remaining and no receipt. Coverage was Full with 550 free. Four searches using either item code and two NUPCO identifiers each found one summary, with 800 physical, 150 booked, 100 held and 550 free. A reservation of 450 left 100 free without issuing stock. Release restored 550.
- A second 150 PCS receipt under A shared B's batch number. A 600-unit booking used 150 and 450. The standard ASN workbook parser, preview and posting service also confirmed that split with leading-zero identifiers. Both physical positions remained linked to one PO owner. Transfer Out deducted those positions and the supported return restored 150 and 550 free. Invoice and delivery note coverage went from 600 to zero on return. GL stock selection saw 700 once. Amendment and source evidence checks retained both codes.
- With replacement disabled, a 450-unit submission across two source IDs was accepted as an exact original. Changing the proposed date still required the requester. Coordinator validation rejected combined demand of 800 on a position with 550 free. A full request workbook with 203 data rows repeated the two-pallet total on the two receipt rows with quantities 150 and 450. The seven 800-PCS capacity boundary checks produced 1, 1, 1, 2, 2, 2 and 3.
- For 400 plus 400 demand, Auto Allocation calculated 400 and 300, saved, reopened and confirmed both lines. One shared pool showed 700 consumed and zero available. The Excel validation service rejected 800 requested against 700. Two competing PostgreSQL transactions each saw 700 and selected 400 from the same position through different item IDs. One succeeded. The other re-read 150 at the selected position and failed. Combined free stock was 300.
- Checks included case and whitespace, blanks, distinct strength, incompatible units, renamed products, an inactive item and flavour, expired stock, a restricted warehouse and mobile drill-down. The final fresh application run exercised 15 Healthcare inventory and Sales PO HTTP routes, plus repeat filtered and full CSV downloads. All returned HTTP 200. Both inventory workbooks were parsed. A CSV failure caused by reading detached user attributes was fixed by capturing permission predicates before streaming.
- The service tests use local transactions, including rollback after verification and cleanup of the competing bookings. No production records were read or modified. This is targeted regression coverage. It does not certify every Celiac, private sale, replacement, flavour, document or cross-workspace role combination. External notifications were disabled or unconfigured.

## Performance measurements

See [navigation and browser measurements](NAVIGATION_0401.md) for first and repeat label and usability timings, transferred bytes, long tasks and browser limitations. All 72 measured 0401 submodule transitions showed the correct destination with one document request. Already loaded tab returns made no network request.

The following table compares 0400 → 0401 using separate local PostgreSQL 17 pairs and fresh application processes. Start with 5,000 synthetic master records, add one unit-conflict control, and use 50 orders with 500 lines, 521 receipts, one booked position and one coordinator request. The HTTP timing runs used the unrestricted test administrator, independent of the hold and warehouse restrictions used in the transaction tests above. Some lists were sparse, especially invoices and warehouse requests.

Times are milliseconds. First is the first call for each path in a shared worker. Warm and database columns show median / nearest-rank p95. SQL counts and response sizes are medians. Each path had one first call and ten repeats. The last four rows used four rounds of eight concurrent authenticated test clients with the same administrator permissions, 32 responses per row. Mixed rounds used search, filter, detail, summary, My Requests, Warehouse Requests, Invoicing and ASN requests. All timed requests returned 200.

| Action | First | Warm or concurrent | SQL count | SQL time | Body bytes |
|---|---:|---:|---:|---:|---:|
| Sales PO | 804 → 543 | 112.4/128.9 → 89.1/97.7 | 25 → 24 | 30.5/40.7 → 31.3/37.8 | 225413 → 182627 |
| PO number search | 192 → 116 | 112.5/230.4 → 98.8/120.8 | 25 → 24 | 40.4/110.8 → 38.0/46.1 | 217085 → 174299 |
| Full coverage | 712 → 830 | 106.1/121.6 → 238.5/367.1 | 22 → 24 | 45.2/57.0 → 141.5/154.3 | 216296 → 175284 |
| Sales PO page 2 | 112 → 113 | 104.1/111.6 → 96.3/121.3 | 25 → 24 | 30.9/35.7 → 31.4/40.6 | 225600 → 182814 |
| PO line detail | 200 → 192 | 126.7/133.5 → 134.6/144.0 | 31 → 31 | 52.4/56.6 → 63.3/71.2 | 2435 → 2419 |
| Inventory Summary | 159 → 969 | 96.0/130.9 → 101.1/106.8 | 21 → 20 | 44.1/53.3 → 56.9/65.8 | 194285 → 152017 |
| Inventory | 279 → 189 | 130.0/803.5 → 133.1/247.7 | 23 → 23 | 65.5/83.0 → 70.4/89.6 | 220388 → 177610 |
| Invoicing | 54 → 47 | 31.0/34.8 → 32.6/38.2 | 13 → 13 | 3.4/3.8 → 3.6/3.9 | 233539 → 190761 |
| My Delivery Requests | 108 → 136 | 56.0/62.1 → 71.8/161.3 | 23 → 23 | 13.7/16.7 → 17.0/26.3 | 184288 → 141510 |
| Warehouse Delivery Requests | 98 → 104 | 74.5/95.3 → 57.9/70.3 | 21 → 21 | 19.2/28.2 → 15.2/21.3 | 185627 → 142849 |
| ASN Booking Request | 37 → 29 | 30.6/39.2 → 26.1/34.8 | 19 → 19 | 6.0/8.8 → 5.3/6.2 | 174411 → 131633 |
| Sales PO × 8 | — | 505.5/1445.4 → 560.0/1446.5 | 25 → 24 | 120.5/866.6 → 118.9/931.3 | 225413 → 182627 |
| Summary × 8 | — | 327.0/1223.6 → 360.4/628.9 | 21 → 20 | 93.3/195.4 → 122.1/167.7 | 194285 → 152017 |
| ASN request × 8 | — | 121.9/230.7 → 129.7/286.8 | 19 → 19 | 39.4/63.2 → 34.2/58.9 | 174411 → 131633 |
| Mixed × 8 | — | 308.8/477.2 → 474.6/1410.7 | 21.5 → 22 | 79.1/206.9 → 96.4/1084.7 | 189956 → 147433 |

Requests used the paired WSGI application with the Werkzeug client. The PO search used 000799, the coverage parameter was cf_stock_availability_qty=FULL, and the detail was line 799. Timings include application processing, connection checkout and SQL. Database times measure cursor execution and can include scheduling delays. Body sizes are uncompressed. Internet latency and physical rendering are outside this test. The first observation per path is a single measurement. The browser report gives first-visit percentiles across fresh contexts.

Peak process RSS during the HTTP series was 498,400 → 643,020 KiB. The larger peak and the mixed workload tail warrant monitoring. The coverage filter went from zero matches to two POs and now hydrates those cards. Large stock filters, analytical views, simultaneous checkouts and cold page compilation remain expensive. These are local results with varying host load. They do not establish a production speedup.

| Isolated operation | First ms | Warm p50/p95 ms | SQL count | SQL p50/p95 ms |
|---|---:|---:|---:|---:|
| Plan 100 open lines | 48.8 → 51.5 | 35.4/59.4 → 44.7/50.7 | 1 → 1 | 22.1/36.1 → 27.1/33.8 |
| Approved ASN import save through fresh header read | 312.0 → 260.1 | 304.3/456.9 → 225.8/291.5 | 80 → 82 | 160.1/265.1 → 105.6/129.1 |

These service timings use one first call and ten repeats. Planning used 100 distinct lines with 100 units each. Save used a validated single 75-unit row, flushed, expired the ORM state, read the updated header, then rolled back. It excludes preview, commit durability, transport and browser redraw. Confirmation shares the server's locked inventory snapshot across imported ASN groups and revalidates each selected position. The 100-line planner builds one grouped source query.

In a separate ten-repeat query comparison the default Inventory Summary went from two statements to one, with median 79.2 → 72.8 ms. Item analysis went from three to two statements but median time rose from 61.8 to 118.6 ms. The narrow summary went from 33.9 to 79.7 ms while finding a previously missed product. A two-ID lookup measured 24.8 → 39.2 ms. Exact counts and coverage include all eligible lines before pagination.

PostgreSQL EXPLAIN ANALYZE on a single-item membership lookup changed from a sequential scan at 7.490 ms to the expression index at 0.068 ms. A broad lookup stayed scan-based at 23.205 → 23.853 ms. Global grouping uses a partitioned minimum to avoid multiplying stock across aliases. Separate buffer-enabled plans measured 46.533 ms for the broad summary, 30.652 ms for a narrow summary, 9.773 ms for a two-item stock lookup and 43.310 ms for global lookup. These plan samples measure individual SQL executions.
