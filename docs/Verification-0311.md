# APEX 0311 verification

13 December 2026. Verification used isolated PostgreSQL 16.2 databases, Python 3.12 and Chromium. No live ERP records, accounts or deployment were changed. Test programs, fixtures, logs and credentials are excluded from the ZIP.

## Functional checks

- Signed exact-match approval, reviewed lower/higher/split-date offers, rejection and zero cancellation passed. Original requests remain recorded. Concurrent confirmation accepted one request and rejected its stale competitor. Existing Sales PO records and schedule IDs were reused without duplicate commitments.
- Ten incoming orders created demand only. Explicit grouped procurement, partial quantities, shared stock, incoming supply, stale-preview rejection and simultaneous repeated submission passed. Existing placed requests remained intact when demand changed.
- Save & Activate BOM, authority denial, pinned approved versions and exact gram/kg and millilitre/litre conversion passed.
- FEFO/manual lot booking, competing bookings, cancellation, start, multiple/partial batch completion, actual consumption, material returns/waste and automatic quarantine passed. Manual partial Quality release and rejection were checked. The actual booking/start/two-batch completion popup flow passed without JavaScript errors or start/finish document reloads. Production staff cannot use Quality actions.
- Release notification and signed replay produced one effect. Partial delivery request, direct Life delivery without a request, quarantine/hold rejection, actual dispatch and one pending Healthcare receipt passed. Receipt of 10, then 8 good plus 2 damaged, created 18 good inventory and acknowledged 20 received; the discrepancy stayed open. Merely staging delivery created neither receipt nor received stock.
- Single-Life login, both authenticated workspace switches, immediate customer/line revocation, scoped Sales/production access and legacy Sales mutation guards passed.
- Both Home pages loaded once per navigation. Focus caused no navigation. Inline reset/Attention changes and saved layouts passed. The previously reported opening reload loop was not reproducible in clean 0310; duplicate script initialization and configuration-triggered reloads were corrected.
- Cancelled-line DOE posting, reversal, limits, denied permissions, active/removed-line rejection and staged import correction passed without reactivating operational balances.
- Real IndexedDB checks covered the 10 GB default, saved smaller limits, incremental changes/deletions, eviction and quota-error fallback. Actual PostgreSQL cache reads changed from 200 to 304 when unchanged; new amendment, delivery-request and destination records independently invalidated affected cached pages. Historical progress snapshots rendered without requiring new fields. Cached Life reads also returned 304 when unchanged; customer revocation returned a fresh restricted response. A forced cache SQL failure recovered to an authoritative online read, while an authorization failure stayed denied.

## Measured sample requests

These are small isolated fixtures, not a production capacity benchmark. SQL counts include existing authorization and audit work. Peak Python-process RSS ranged from about 264 to 380 MiB across the paired-app scenarios.

| Request | Wall time | CPU time | SQL queries |
|---|---:|---:|---:|
| Warm material shortage report | 118–141 ms | 75–100 ms | 19 |
| Warm procurement preview | 110 ms | 78 ms | 34, zero unnecessary updates |
| Production queue | 70 ms | 49 ms | 15 |
| Production detail | 91 ms | 74 ms | 21 |
| Material booking preview | 122 ms | 98 ms | 31 |
| Exact offer confirmation | 1,796 ms | 1,292 ms | 323 |
| Healthcare PO detail, cold | 1,494 ms | 1,185 ms | 112 |
| Same detail, unchanged cached window | 17 ms | 14 ms | 16 |
| Pending Healthcare receipt page | 148 ms | 131 ms | 22 |
| First partial Healthcare receipt | 3,140 ms | 2,751 ms | 246 |

The cached detail avoided a 286,307-byte response body while still checking authorization and revisions. Transactional writes retain substantial existing graph/audit overhead.

## Deployment and limits

- Fresh 0310-to-0311 migration passed for both databases. Prior migration files and manifest entries remain unchanged. Current heads: Healthcare `20261213_0311_workflow`; Life `life_0025_workflow`.
- Production/cloud strict pairing check and the configured Gunicorn process passed. HTTPS browser login and switching retained Secure session cookies. Health/readiness returned 200. Public internal-integration paths returned 404.
- Docker image building and an actual DigitalOcean deployment were not performed. External email delivery and production-scale load were not verified. No live rejected-event reconciliation was attempted.
- The browser may enforce less than 10 GB. Quota failure was tested with a bounded/simulated quota, not by filling 10 GB. The UI reports available quota and falls back to live reads.
- Changing a booked schedule requires cancelling unstarted bookings first. Unsafe changes to started or dispatched commitments remain blocked.

For setup, use [Factory operations](FactoryFlow.md) and [Operator steps](FactoryFlow-Operations.md).
