# APEX GEN2 0390 · Delivery Request loading

Base build — APEX_0389_DigitalOcean_CMDOR.zip

Only the Sierra Healthcare Warehouse → Delivery Requests and Operations → My Delivery Requests list reads change. The two screens still use the same routes, controls, stage definitions, card labels, permissions and on-demand previews.

## What caused the delay locally

The Delivery Request module files matched between 0388 and 0389. Both builds spent most of the first request in PostgreSQL. Each computed the current delivery state over the scoped history for the count and then computed it again for the page. Some detailed status filters repeated the checks inside each statement. A third lookup derived the visible cards' states. Repeated correlated booking and movement scans made the plans expensive enough to trigger substantial PostgreSQL just-in-time compilation (JIT). With concurrent requests those long reads occupied the available database connections.

The shared Page Info and section changes did not reproduce a new loading delay in isolation. Both older builds showed the same expensive database work. This identifies a local bottleneck common to both versions. There is no production trace establishing the cause or timing of a particular DigitalOcean incident.

## What changed

- Start from the original authorized query with its search, sales, attention and facility restrictions. Where stored status is sufficient, use it directly. Retain accepted and completed candidates that could still require fulfillment review in Pending Response.
- Resolve current-cycle header and legacy line bookings, fulfillment owners, issued quantities, confirmed transfers, replacements and returns in groups. Compare private delivery proposals and actuals by request and stock position. Reuse the existing status precedence, including partial, returned and review cases.
- Use one effective state per candidate for the stage, detailed filters, exact count, retained selection and page. Sort by creation time and permanent ID. Fall back to page one for out-of-range pages. Fetch display relationships only for the resulting slice and keep facilities, quantities, references and unread state batched.
- Use PostgreSQL SET LOCAL jit = off in these two list read transactions. A restricted test plan still spent 1,812 of 2,113 ms on JIT after the query rewrite alone. The setting expires with the transaction. Database defaults and pool settings stay intact. The plans supported reusing existing indexes.
- The shared pager, approvals, previews, reports, offer expiry, stock checks and writes keep their existing behavior. No new polling, transaction cache, browser scripts, timeout increase, schema change or backfill.

## Local measurements

Disposable PostgreSQL 17 with JIT available, two independent databases, an authenticated Flask test server and Chromium on the same host. The shared synthetic dataset had 3,200 requests, over 1,000 bookings, 1,280 Transfer Out lines and 160 returns. The comparisons used the same accounts and data, with an initialized application and a fresh browser context for each first opening. Times are observed samples in milliseconds. Host contention and browser warm-up varied. The figures are neither production timings nor a performance guarantee.

Server-Timing and X-APEX-Request-ID linked each browser navigation to apex_metrics. SQL statements and parameters are omitted. The list timing ends when the first visible card could receive a click, including the shell and loading animation. Preview timing starts on an intentional click and ends when the compact record appears. Repeat opens and reloads are separate navigations.

| Screen | Build | elapsed_ms | sql_ms | slowest_ms | checkout_ms | SQL count | Usable cards | Repeat | Reload | Preview |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Warehouse | 0388 | 20,195 | 19,940 | 10,310 | 2 | 30 | 22,370 | 19,365 | 34,439 | 1,057 |
| Warehouse | 0389 | 20,828 | 20,552 | 10,948 | 2 | 30 | 22,762 | 22,622 | 30,116 | 2,849 |
| Warehouse | 0390 | 215 | 91 | 64 | 4 | 23 | 1,844 | 951 | 964 | 458 |
| My Requests | 0388 | 40,440 | 40,180 | 25,123 | 7 | 29 | 42,846 | 25,110 | 31,286 | 1,039 |
| My Requests | 0389 | 28,323 | 28,191 | 17,257 | 1 | 29 | 29,676 | 18,121 | 35,333 | 805 |
| My Requests | 0390 | 213 | 104 | 85 | 9 | 22 | 1,910 | 929 | 784 | 3,554 |

The preview route was unchanged. The slower 0390 My Requests preview sample included 2,992 ms in Flask with 121 ms in SQL. Three subsequent direct preview GETs took 706–831 ms in Flask. Preview variance remains unverified on the deployed system. No preview is required to see the first cards.

Separate navigation probes measured 26 and 11 ms in 0389 and 26 and 5 ms in 0390 between request start and first byte beyond the measured Flask time, respectively. This residual includes local transport and server overhead. It cannot isolate an upstream proxy or worker queue. The first 0390 browser runs saw longest module tasks of 350 and 191 ms. The cards were usable 259 and 634 ms after first detection in the module. The loading overlay cleared normally. Probes of the public Page Info and module section hooks saw one call each per open. Each normal open made one list request, with no automatic detail, facet, export or stock fetch. The existing animation and Aurora record scripts remain unchanged.

## Query plans

Separate EXPLAIN (ANALYZE, BUFFERS) samples on the actual list statements. Execution includes JIT. Hits count shared-buffer accesses, including repeated accesses. These runs are independent of the browser table.

| Build and query | Plan ms | Execute ms | JIT ms | Shared hits | Largest loop count |
|---|---:|---:|---:|---:|---:|
| 0389 Warehouse count | 25.8 | 9,135.7 | 7,237.6 | 97,796 | 453,344 |
| 0389 Warehouse page | 27.5 | 15,803.0 | 13,395.1 | 97,799 | 453,344 |
| 0390 Warehouse combined | 20.8 | 36.7 | 0 | 11,470 | 2,560 |
| 0389 My Requests count | 67.4 | 11,438.6 | 9,919.5 | 97,770 | 453,344 |
| 0389 My Requests page | 17.8 | 10,914.6 | 9,198.2 | 97,773 | 453,344 |
| 0390 My Requests combined | 7.8 | 29.4 | 0 | 11,418 | 2,880 |
| 0389 Warehouse Delivered filter, count alone | 34.5 | 15,518.3 | 13,072.2 | 185,907 | 453,344 |
| 0390 Warehouse Delivered filter, combined | 12.7 | 28.5 | 0 | 10,639 | 1,920 |
| 0390 restricted My Requests combined | 14.2 | 38.1 | 0 | 25,591 | 1,623 |

The earlier plan executed a booking aggregate 1,646 times and repeatedly scanned 1,280 movement lines. With JIT disabled diagnostically the 0389 Warehouse count and page still took 1,509 and 1,702 ms, respectively. The corresponding My Requests statements took 1,668 and 3,023 ms. The older separate visible-card lifecycle reads took 4.7 and 2.3 ms in the default plans. The new cards reuse the page state. The remaining batched card summary took 0.4 ms on each screen.

## Correctness and load checks

Compared the authorized 0389 lifecycle query and rendered 0390 results, including every ID, ordering, status code, displayed label and total. Disabled JIT for some slow baseline equivalence checks only.

| Screen and account | Pending Response | Pending Delivery | Delivered | Cancelled | Total |
|---|---:|---:|---:|---:|---:|
| Warehouse administrator | 800 | 528 | 1,095 | 457 | 2,880 |
| Warehouse operator | 800 | 528 | 1,095 | 457 | 2,880 |
| My Requests administrator | 1,120 | 528 | 1,095 | 457 | 3,200 |
| My Requests restricted requester | 736 | 258 | 538 | 210 | 1,742 |
| My Requests supervisor | 1,103 | 385 | 810 | 315 | 2,613 |

- All five comparisons matched. Covered PO, Celiac, private, earlier workflow cycles, reopened requests, partial deliveries, returns and 160 fulfillment-review exceptions on each administrator list. A restricted requester received 403 for Warehouse and 404 for an out-of-scope detail.
- Matched 26 paired filtered GETs including legacy statuses, dates, facility, salesperson, supervisor, attention and text searches. Checked no results, retained selection, 10, 17 and 200 rows per page, very large page numbers and page-one fallback. A saved size of 17 persisted after a fresh login. Query counts stayed constant as page size increased for the same default stage and account.
- In Chromium a stage change fetched one list. Filtering, paging and a deep-link preview left unread status intact. Deliberate selection opened one compact preview and recorded one user-specific read. Explicit APEX refresh fetched one list and preserved the read. Another warehouse user retained an independent unread flag. Six switches between loaded tabs retained the selection and filter and sent zero network requests, hence zero database calls from tab switching.
- A Warehouse operator's server time went from 19,815 to 127 ms (30 to 23 SQL statements). A restricted requester's went from 35,966 to 229 ms (31 to 25 statements).
- Eight authenticated users opened a mix of the two lists concurrently on one local threaded server with two pooled connections, one overflow connection and a five-second checkout limit. On 0389 five requests timed out acquiring a connection and three succeeded in 25.6–34.5 seconds. Using the same pool, 0390 completed all 24 requests over three bursts of eight. Median client times were 726, 569 and 662 ms. Maxima were 1,112, 1,019 and 1,036 ms. These are HTTP times excluding browser rendering.

## Deployment and verification boundary

The existing PRE_DEPLOY migration command passed on the disposable pair. It verified both workspace identities, signed pairing and separate schema contracts, reported no schema changes and completed notification reconciliation for both workspaces. The fresh test pair initially needed its empty Factory history verified and its document registry initialized. The normal transition tool and PRE_DEPLOY job handled those test prerequisites. No production records or deployment settings were accessed.

Deploy via the existing GitHub and DigitalOcean App Platform configuration. Keep the paired PRE_DEPLOY job, read-only web startup, readiness and liveness probes, signing keys and drain settings. No new environment setting, App Spec upload, manual migration or data rebuild is required for an already configured 0389 deployment. The schema remains compatible with rollback to 0389.

After cutover, compare the two authenticated list responses in the browser Network panel with the matching request IDs in existing sampled apex_metrics. Compare the same scope, stage and page size. Measure the selected preview separately. If the browser wait exceeds the app time, compare connection checkout, proxy and worker queue times and the browser performance trace. Keep customer fields and query parameters out of timing records.

Live DigitalOcean cutover, actual customer data distribution, production query plans, network latency and production concurrency were unavailable for verification.
