# Inventory balance verification in 0327

## Data and authority

Each existing database has its own stock_position_balances, stock_projection_progress and stock_projection_repairs. The source key is inventory_receipt_locations.id, an exact BIGINT foreign key. Each projection row is for one physical position. Receipt and location keys lead to live item, lot, MFG, EXP, unit and ownership data. The original received quantity is still read once per receipt. Moving or placing stock cannot create another receipt.

The inventory balance and reservation services provide the shared query. They distinguish transfers and returns, internal moves, removals, raw consumption, physical stock, booking allocations, temporary responses, Healthcare direct allocation and manual holds. Available and remaining continue to have different meanings. The Life type adapter retains integral pieces and exact fractional measures. The separate Sales PO formula continues to subtract effective invoiced, active booked and active on hold from ordered quantity. It does not also subtract the physical reservation.

The verified projection is used by standard GET and HEAD location and receipt balance queries, including callers of those services in inventory, warehouse, transfers, requests and manufacturing. The projection does not replace the ledgers for owner exclusions, historical dates, order commitments, standalone sales calculations, QA, pending allocation, issue or damage classification, mutation validation, exports outside request context, or specialised raw-lot and dispatch eligibility. Those calculations remain live and reuse the shared physical balances where they already call the service. The original differences between Healthcare unallocated stock and Life QA, placement and release are retained. Approval alone never inserts stock.

## Initialization, updates and recovery

* The independent migrations add empty derived tables, statement triggers and a frozen, scoped SQL function in each workspace. No production transactions or inventory quantities are replayed. Existing source positions are discovered in primary-key order. A committed cursor lets initialization resume after interruption.
* Old and new affected position IDs are marked unverified in the source transaction in sorted order. A rollback restores the old visibility. Independent readers use one SQL snapshot for verified rows and scoped ledger reads for expired, missing or unverified positions. The fallback processes at most 1,024 position IDs per ledger call, even when IDs are sparse. A missing position balance is never treated as zero.
* A background verifier checks readiness and pool availability. One owner per database locks the cursor and skips locked rows. Each transaction handles up to 512 positions by default. Exact source rows and quantities must match the existing application ledger before promotion. Expiry follows the database clock for timed reservations and the existing business date for Healthcare stock. Expired Life stock remains subject to its existing operational filters.
* Every six hours verified rows become due for another check. Mismatches between the derived row and the matching ledgers are logged by position in stock_projection_repairs, then replaced in the same transaction. No source documents change. The verifier retries failed batches in later cycles. Review progress through stock_projection_progress and the count of null verified_at values. Exception logs omit SQL and parameters.
* Set APEX_STOCK_PROJECTION=0 and restart the web workers to use only the original application ledger while investigating an issue. The database still tracks changes. A future ledger rule change needs a corresponding migration to the scoped SQL and invalidation of affected derived rows before rollout.

## Reproducible PostgreSQL measurements

Isolated PostgreSQL 17.12, 48 MiB shared buffers. Both versions used the same source rows per workspace. The Healthcare database included direct allocations and warehouse holds. The Life database included raw, production and quarantine history. Each database received 12,000 additional positions with IDs above the JavaScript safe integer limit, 70 units per receipt, 6,000 confirmed issues and 2,000 partial returns. Every tenth position was fully issued. Expiry and release status varied. Healthcare had 12,020 positions and 12,012 receipts in the comparison. Life had 12,047 positions and 12,026 receipts.

Each cell below reports milliseconds for the first execution, warm median and warm p95 (nearest rank) in that order. One first execution and ten subsequent executions ran per query per version, using the application query builder and one SQL statement per sample. End-to-end timings include statement construction, checkout, database execution, fetching and connection return. The first execution is not a cold-host benchmark. Pool and SQL timing columns show only the warm median. SQL includes driver time and fetch. Plan columns come from one additional EXPLAIN (ANALYZE, BUFFERS) per query on the isolated databases. The measurements exclude HTTP, login, browser rendering, exports and network latency.

| Workspace | Query | Build | First / median / p95 | Pool | SQL + fetch | Plan execution | Buffer hits |
|---|---|---|---:|---:|---:|---:|---:|
| Healthcare | 10 specified positions | 0326 | 54.27 / 37.78 / 44.41 | 0.36 | 26.21 | 16.263 | 402 |
| Healthcare | 10 specified positions | 0327 | 19.44 / 9.37 / 11.03 | 0.4 | 5.95 | 2.602 | 254 |
| Healthcare | All positions | 0326 | 275.57 / 102.63 / 586.04 | 0.3 | 93.37 | 58.379 | 597 |
| Healthcare | All positions | 0327 | 82.43 / 90.04 / 773.74 | 0.45 | 85.9 | 17.255 | 1179 |
| Healthcare | All receipt balances | 0326 | 121.34 / 129.04 / 654.98 | 0.34 | 118.54 | 125.967 | 795 |
| Healthcare | All receipt balances | 0327 | 156.38 / 115.96 / 710.66 | 0.49 | 107.2 | 75.564 | 1377 |
| Healthcare | 10 inventory entry IDs | 0326 | 106.08 / 75.61 / 93.26 | 0.36 | 65.24 | 67.58 | 32402 |
| Healthcare | 10 inventory entry IDs | 0327 | 89.01 / 63.53 / 103.11 | 0.49 | 55.42 | 129.204 | 32998 |
| Healthcare | Inventory summary, up to 10 items | 0326 | 108.61 / 94.18 / 107.21 | 0.39 | 75.05 | 84.242 | 799 |
| Healthcare | Inventory summary, up to 10 items | 0327 | 130.72 / 76.52 / 103.78 | 0.44 | 60.71 | 83.006 | 66271 |
| Healthcare | Pending allocation, up to 10 lines | 0326 | 74.52 / 65.99 / 828.92 | 0.49 | 48.92 | 40.702 | 453 |
| Healthcare | Pending allocation, up to 10 lines | 0327 | 79.51 / 54.78 / 63.92 | 1.26 | 37.96 | 36.868 | 1995 |
| Life | 10 specified positions | 0326 | 38.99 / 31.29 / 520.38 | 0.35 | 22.56 | 24.128 | 384 |
| Life | 10 specified positions | 0327 | 18.49 / 4.84 / 586.41 | 0.32 | 2.62 | 0.114 | 56 |
| Life | All positions | 0326 | 222.95 / 136.94 / 192.94 | 0.42 | 128.92 | 50.068 | 578 |
| Life | All positions | 0327 | 144.39 / 115.66 / 183.81 | 0.57 | 111.0 | 10.509 | 951 |
| Life | All receipt balances | 0326 | 206.61 / 166.13 / 212.62 | 0.47 | 159.06 | 113.588 | 800 |
| Life | All receipt balances | 0327 | 118.37 / 118.92 / 242.84 | 0.38 | 114.58 | 44.502 | 1139 |
| Life | 10 inventory entry IDs | 0326 | 199.6 / 88.04 / 116.33 | 0.41 | 78.6 | 70.361 | 56895 |
| Life | 10 inventory entry IDs | 0327 | 70.26 / 64.66 / 73.74 | 0.44 | 58.67 | 52.932 | 57269 |
| Life | Inventory summary, up to 10 items | 0326 | 314.25 / 302.39 / 447.35 | 0.31 | 289.45 | 266.471 | 979 |
| Life | Inventory summary, up to 10 items | 0327 | 81.59 / 70.39 / 93.33 | 0.4 | 64.27 | 92.152 | 34893 |
| Life | Pending allocation, up to 10 lines | 0326 | 650.99 / 88.76 / 210.93 | 0.37 | 79.86 | 112.187 | 841 |
| Life | Pending allocation, up to 10 lines | 0327 | 47.72 / 43.56 / 140.44 | 0.54 | 36.52 | 33.988 | 2774 |

The scoped 0326 plans repeatedly joined movement and reservation histories. For verified positions 0327 reads the derived quantities and checks for missing or invalid rows. No ledger function calls are needed on a completely verified scope. Full scans, receipt-level grouping and authoritative status joins still have a cost. Some samples can regress under concurrent load. These microbenchmarks do not establish deployment latency or every module's performance.

### Verification results

All 12 result sets matched the 0326 row digests, including the full position and receipt sets. Each digest sorted all result rows and normalized exact numeric values. SHA-256 covered every returned field. The summary sample used include_booked=False. The register and pending allocation samples selected identifiers only. There were no failed queries or retries in these timed runs. Peak Python process RSS in KiB was 337,904 then 343,432 for Healthcare and 331,888 then 333,392 for Life. The updated processes also ran reconciliation tests and initialized derived balances.

The scoped ten-position plans changed from 402 to 254 shared-buffer hits in Healthcare and 384 to 56 in Life. The Healthcare summary still performs repeated receipt lookups. Its measured buffer hits increased from 799 to 66,271 even though its application median decreased. Life's scoped p95 includes a slow outlier. These results do not support an across-the-board p95 improvement.

Both databases passed direct tests of receipt, item, empty and BIGINT scopes, physical-only reads, missing rows, elapsed verification deadlines, dirty transfers, return quantities, receipt expiry edits, rollback, visibility across independent sessions, committed changes and re-verification. Comparing every dirty position against a separate full ORM calculation took 747 ms on Healthcare and 1,123 ms on Life, including both query paths and client-side sorting and equality checks. Injecting a wrong derived quantity in each clone resulted in one logged repair per database. POST statement construction used the original live ledger. The Healthcare clone additionally exercised direct allocations and manual holding parent changes.

These scoped tests did not contain active Healthcare ASN bookings or temporary offer headers. They checked an elapsed derived deadline independently. The signed intercompany lifecycle, actual timed offer transitions and role permissions need separate application-level coverage. No production database or cloud performance tests were involved in these measurements.
