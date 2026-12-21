# APEX GEN2 0355 · Top bar, Tabs and Quick Jump

This complete Stage 2 release continues the 0354 DigitalOcean distribution. Changes apply to both workspaces. Local checks used isolated PostgreSQL 17.12 databases and Chromium. The running DigitalOcean application and its data were untouched.

## Using the controls

- The brand still opens Home. Tabs and the open count follow the brand. The breadcrumb shows the available module and submodule levels. Modules stays centered. At smaller widths the header compacts and the breadcrumb can move below the controls.
- The strip animates from its current height. Expansion takes 190 ms and collapse takes 150 ms. Reduced motion and initial restore are immediate. Alt + Q, saved visibility, the existing tab host and the Tasks inbox remain in use.
- Open the magnifier after Tasks. Enter or paste a reference, then press Enter or Search. Use the arrow keys to move through groups, Enter to open one and Escape to dismiss. A single destination opens automatically in the active APEX tab. The other tabs retain their contents.
- Exact matches precede linked records. Counts use permanent identities within each kind of record. One invoice can lead to the same ASN or transfer through multiple links. It counts once. Display text shared by unrelated documents does not establish a link.
- A unique direct record opens in detail. Grouped and linked matches have a removable Quick Jump filter. ASN Booking and Transfer Out use their regular lists. Other destinations use a compact, ten-row, server-paginated result view within the destination route. View opens the record. Where the native screen only provides an editor or a data endpoint, a read-only record summary offers access to the register. Clear the filter with × to use the ordinary list.

## Search and access

The client sends one same-origin, CSRF-protected search request on a nonblank submission. It ignores superseded responses and cancels pending work when the tab or workspace changes. There is no startup search, typeahead, polling, saved result set or database work for toggling Tabs. Following a result loads the destination through the usual application routes.

The server trims outer whitespace and compares the entire reference case-insensitively. Punctuation, leading zeros and line suffixes matter. The maximum input length is 120 printable characters. Each workspace has its own explicit reference catalog, including the visible business identifiers for tasks, masters, purchasing, receipts, inventory, orders, bookings, production and delivery as applicable. Generated Life production and work references use the corresponding indexed identity. The catalogs, directional links, scope rules and destination list are maintained under `apex_runtime/quick_jump/`. Internal audit payloads, personal names and free text are outside this search.

Each search probes exact keys, follows document and line relationships, then returns scoped groups and counts. The result filter is signed for the local user, workspace, destination and reference. The destination queries the current records and checks access again. Results may therefore change after a new posting or access change. A Healthcare supervisor's team IDs are shared only during the current Quick Jump request. No role or transaction information is retained in the browser by this feature.

## Deployment from 0354

1. Keep the existing Stage 2 App Spec, environment bindings, database identities and stable signing keys. Use the normal GitHub deployment with the complete application tree. The packaged spec is unchanged. Do not replace a live spec with a sample. Retain the existing backup and rollback window.
2. Use the paired PRE_DEPLOY job with migration enabled only there. It validates both targets and creates the reference and missing reverse-join indexes concurrently under the existing coordinator locks. There is no new Alembic head, data backfill or intercompany format change. Web startup remains read-only. Allow storage and I/O capacity for the first concurrent index build on each database.
3. The job limits lock waits to four seconds and each index statement to 150 seconds. If a build fails, leave the working service in place. Resolve the lock, capacity or schema issue and retry the same job. Valid completed indexes are reused. The job can rebuild an invalid index with its matching managed name, table and method. Do not stamp migration history or remove business records.
4. Use the existing liveness and readiness probes. Confirm the 0355 release is ready and the old workers have drained. Refresh an existing tab when ready to use the new controls. Check a scoped invoice, a PO with multiple ASNs and a Life line reference. Maintain normal session expiry and revocation.
5. To roll back this change, restore the complete 0354 application with its original configuration and retain the additive indexes. Open the regular register if a 0355 filter link is present in a restored tab. The prior code predates Quick Jump. Preserve both migration histories and the existing signed communication queues.

## Local checks

| Area | Observed result |
| --- | --- |
| Header and strip | Compared the supplied HTML with the real shell in Chromium. Checked light and dark styles and viewport widths from 360 to 1440 pixels. The strip measured 54 pixels on desktop. Rapid reversals used the requested durations and reduced motion was immediate. The saved state restored with zero startup strip animations. Toggling issued zero requests. |
| Input | Opening, typing, clearing, blank submission and clipboard paste produced zero search requests. Three immediate submits while the first was pending issued one request. Escape, outside click, arrow navigation, Tasks exclusion and the empty state passed. |
| Active tab | A single task opened in the current tab. With two tabs, Alt + Q discarded a pending result, the other tab retained its state, and the count and active identity were preserved on return. Cancelling the discard prompt blocked navigation from a dirty first frame. |
| Healthcare | One invoice yielded Invoices, ASN Booking, Delivery Schedule, Inventory, Sales PO and Transfer Out. Multiple paths counted one transfer and one ASN. The matched Transfer Out View opened. Replacing a filter in an already open ASN register showed exactly the five expected IDs. Another PO produced 14 ASNs over pages of 10 and 4. A linked list returned 26 distinct invoice IDs over pages of 10, 10 and 6. |
| Life | A suffixed PO line opened its expected Sales Orders record. A different zero-padded suffix did not match. A direct production reference opened its production detail. Shared batch cases used the separate production, QA and warehouse scopes. |
| Access | Administrator and restricted accounts were exercised in both workspaces. Restricted examples excluded a Healthcare invoice, a five-ASN group and a Life order. Altered, wrong-user and wrong-destination filters were refused. Valid CSRF and permission checks passed for both accounts in both workspaces. Missing CSRF was refused. |
| Query cost | The restricted invoice example went from 50 to 6 SQL statements for the search itself, with the same six destination groups. Repeated supervisor membership reads fell from 45 to 1. An unknown reference used one probe statement. These counts exclude login, page rendering and destination navigation. |
| PostgreSQL | Index eligibility checks with sequential scans discouraged found suitable paths for all 102 Healthcare and 61 Life catalog expressions. The optimizer can choose other plans on real data. Including reverse joins, the paired job manages 117 Healthcare and 67 Life indexes. |
| Rollout | The original 0354 paired contract check passed both before and after running the 0355 PRE_DEPLOY job on a fresh local 0354 pair. The first run created 117 and 67 indexes. A retry verified all of them and rebuilt zero. Local 0355 liveness and readiness returned HTTP 200. Previous-release asset URLs redirected to current, immutable assets. |

## Verification limits

The browser harness used local accounts and seeded records, simulated federation context and isolated unrelated background traffic. The draft test supplied a cancel response. Route permission and CSRF checks were also exercised separately. The test databases were local copies and fixtures. No live DigitalOcean cutover, production backup, production load benchmark, real identity-provider round trip or physical mobile device was tested. Other browser engines, every combination of grants and every historical relationship remain unverified. Concurrent index creation, search latency and disk usage depend on the deployed tables and workload. No test data, mock screens or test harness are included in the application.
