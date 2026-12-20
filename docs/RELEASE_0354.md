# APEX GEN2 0354 · Deployment and verification

**20 December 2026 · DigitalOcean Stage 2 · Built from the complete 0353 release**

This package adds Tasks and the inbox in both workspaces, corrects report downloads, and extends Healthcare booking operations and Life production. Validation used isolated PostgreSQL 17.12 databases, seeded business records, local Flask accounts and Chromium. This is a source release. No live system was deployed or modified.

## Rollout and rollback

1. Keep the existing Stage 2 GitHub deployment and installed full App Spec, including the production repository, capacity, encrypted values, port, database bindings, app keys and session configuration. Retain managed backups for both databases. No new secrets or recurring YAML upload are required. The included deploy/app.yaml and its validation tooling are unchanged.
2. Deploy the whole tree. The existing PRE_DEPLOY job owns migration. Only that job runs with automatic migration enabled. It verifies both target identities and applies Healthcare 20261220_0354_qty after 20261219_0348_delivery and Life life_0052_direct after life_0051_studio. The former stores booking reviews. The latter adds direct production, material and batch associations. The Healthcare local and cloud revision files match. All earlier migration hashes are preserved.
3. Keep web startup read-only. Require the paired database check, /healthz and /readyz to succeed. Verify the 0354 rollout header and let old instances drain. If preparation fails, keep the last healthy release serving, investigate the reported target, correct the problem and rerun the job. Never stamp, drop or rewrite history. An already upgraded target can be rechecked.
4. **Wait for 0353 web and background workers to finish draining before entering the first direct run or requesting a booking correction.** Old code cannot account for new direct reservations or act on pending quantity reviews. This is an operational precaution. The database compatibility check verifies schema coexistence and does not block an early click. Refresh old module tabs to use new controls. Verify an existing authenticated session, the correct user in each workspace, one scoped report, a new task and a normal production queue before opening new work.
5. Before new workflows are used, a code rollback to 0353 can retain the additive tables. After direct runs, output or reviews exist, use a compatible application revision that understands those records. Prefer a forward correction. Do not revert to unaware writers, reverse the migrations, recreate bookings or repeat issues. Check outstanding reservations, reviews, output and intercompany work before resuming writes.

## Changes and operating details

### Both workspaces

- Tasks uses the supplied side-card layout inside the existing shell. The split pane, compact settings, configurable metadata, full view, conversation, activity, filters, priority and due dates are scoped to the task desk. The typeface is packaged locally. Task data is read from the workspace database. Reply drafts use session storage scoped by user, workspace and task. There is no sample data store or new upload feature.
- A single conversation follows the permanent task ID. Current assignment rows determine membership. The original requester retains authority to resolve and reopen independently of replies, including from Closed or Cancelled. A handoff leaves the former assignee a read-only Resolved — Reassigned history entry. Re-adding a person reuses the unique assignment relationship and preserves cycles in the audit history. An assignee can hand off their own work without editing a colleague's assignment or gaining team supervision.
- The inbox follows the Tabs control. Its badge counts current Open and In Progress assignments independently of bell acknowledgement. The count travels with the existing count request. Subject pages use cursor pagination and load only when opened. Committed changes use the workspace notification channel for affected users. Reconnecting obtains current counts. Opening a task selects its permanent ID. If the active frame signals unsaved work, the destination uses another workspace tab.
- Filtered reports use the last rendered query per frame. Report links refresh with the list, preserve repeated parameters, active scope and leading zeroes, and omit pagination. An unavailable report requires another successful search. Explicit Full retains the endpoint's authorized full scope. Invoice and order CSV downloads retain the existing job and native download mechanisms. Inventory exports also correct warehouse code lookup, movement deep links and SFDA status filtering.

### Healthcare

- Item Booked/Hold expands to Facility Name, Booked Qty and Batch Details. One booking line can show multiple position rows. The line shows its saved commitment. The physical item counter still counts active stock reservations. A line without sources is shown on an already visible item outside a warehouse-specific filter. Location, batch and warehouse data load together.
- ASN Booking adds searchable Facility Name and Item Name. Options come from authorized booking lines and constrain each other. Item IDs disambiguate names. A single line must satisfy the combined PO, line, facility, item and delivery window. The register, counters and both worksheet queries share the criteria. Opening a record retains its authorized detail.
- Edit Booked Qty is available on eligible normal ASN and accepted PO request lines. The dialog shows the live limits, current sources and proposed position changes. Fully covered lines must stay covered. Partly allocated and unallocated bookings keep their applicable rules. Cancelled, completed and protected lines cannot be edited. Shared replacements, mixed physical coverage and other lines requiring a collective revision stay in their existing request workflow. A non-exact request correction requiring approval keeps the original quantities until the original requester approves. Rejection leaves them unchanged. The saved booking, position changes, checks and audit use one transaction. A stale review must be reopened.
- ASN previews, expanded sources, schedule panels and quantity/allocation controls use the active theme.

### Life

- Select Direct Production beside Add to Production. Choose an authorized line, eligible finished product and quantity. Review the approved BOM, conversion and live lots. Confirm FEFO or select manual quantities. Book Raw Materials reserves the full requirement and queues one PRD-D run. Start remains explicit. Both administration and line operation require the relevant production grant and active line membership.
- Direct orders, completions, consumption and output have separate BIGINT keys and links to the existing production line, lots, item, BOM and batches. No fictitious customer, work, schedule or order is used. Queue, studio, material movements, reports, inspection, release and pending allocation resolve the source. Direct production by itself creates no Healthcare order, delivery request or shipment.

## Local verification record

### Upgrade and runtime

- Compared the 0353 source tree against the supplied archive before changes. Ran the paired PRE_DEPLOY migration on populated 0353 schemas. Exactly one revision ran per database. Row counts and ordered row digests matched for seeded tasks and assignments in each workspace, 16 Healthcare bookings, 13 allocation groups, 17 allocation lines, 14 ASN headers, 31 Healthcare stock positions, two Life positions, their receipts, the Life BOM and its entry and two raw lots. Both 0353 and 0354 passed the read-only paired gates against the upgraded schemas.
- In a separate populated Life upgrade, queued sales job 544 retained its work ID, 20 planned units and 40 reserved material units. The two initial stock positions remained 100 each and the BOM coefficient remained 2.
- The combined application returned HTTP 200 on both probes and rollout 0354 on readiness. Requests to the 0353 versioned URLs for shell scripts, Page Info and selected Life assets redirected to the current immutable content. All 36 added or changed CSS and JavaScript files were retrieved through the versioned static routes and matched their source bytes. The changed Python and JavaScript files passed compilation or syntax checks.

### Tasks and tabs

- Exercised the supplied HTML and the integrated desk in Chromium at 1366×768, 1440×900 and 390×844. Checked the split layout, selected card, full view and return, filters, creation and reassignment controls, activity, draft retention, Ctrl+Enter and dark rendering. The actual shell keeps the workspace's own tabs and available height.
- Used distinct authenticated test accounts in each workspace. A assigned to B and C. Opening and replying preserved both counts. B replaced themselves with D, leaving C active and A's task unresolved. B retained history with no reply right. D resolved, A reopened and resolved without a reply. Only C and D regained the active assignment. Added, removed and re-added users, checked the final-assignee guard, creator override of Closed and Cancelled, Team access and blocked unrelated links.
- Three concurrent Chromium contexts per workspace confirmed live creation, handoff, resolution, reopening, exact selection between identical subjects, dropdown exclusion, Escape focus and the empty state. Bell Clear All returned 200 and left the Tasks count unchanged. A flushed, rolled-back resolution left the badge intact. Leaving the page during a resolution and returning showed the current zero count. Parallel duplicate creates returned one task ID. Concurrent conflicting transitions produced one success and one 409.
- With the real tab host and an injected dirty flag, choosing an inbox item opened the requested ID in a second live frame. Ten Alt+Q switches per workspace changed the active tab IDs and produced zero further requests to the instrumented module and notification routes.

### Booking and stock

- A 1,000-unit booking displayed its recorded quantity once per line and two position rows of 400 and 200. A separate source-free row showed Not Allocated. Checked light and dark at 1366 and 390 pixels. The compact detail was constrained to the available panel width.
- For both an ASN and a PO Delivery Request, an order of 200 with 100 booked at L1/L5 in a 60/40 split became 120 booked, 80 remaining and 60/60 reserved. Releasing 30 at L1 left 90 booked, 110 remaining and 30/60 reserved. On-hand stayed unchanged. Tested an additional location, partial coverage, an unallocated line, previously issued quantity, insufficient stock, excess reservation, required coverage, zero, fractions, closed and delivered states, unauthorized edits, stale saves and a forced rollback after flush.
- Two simultaneous corrections yielded one 200 and one 409. Requester rejection preserved stock. Approval posted the reviewed change. An ASN-only non-admin editor passed source-specific GET and POST checks and could not decide a requester review. Checked preview, full detail and schedule routes plus live light/dark/light switching in Chromium at 1366×768.

### Report comparisons

The comparisons below used generated files and scoped database results. Individual fixtures differ between suites.

| Report and format | Confirmed observations |
| --- | --- |
| ASN Summary and Batch Details XLSX | 14 ASNs across two pages, 10,031 booked and 3,470 allocated on both sheets. A cross-line facility/item combination matched zero. Same-name items with distinct codes, exact PO 000123 and line 001, dates, status, a restricted account and multiple PO lines were checked. The restricted account saw 460 booked versus 720 for the complete example. |
| Browser Excel chooser | Two tabs with different searches downloaded independently. A filtered result contained 350 booked. The second retained its Approved filter. An unmatched query gave zero rows. Clear and explicit Full each restored 16 summary lines and 20 detail rows. Draft text did not change the applied URL. |
| Sales Orders CSV | Active lines matched the two-page ID sets of 15 for the administrator and 11 for the restricted account. Checked full view, line destination, no results, explicit full and background job completion. |
| Invoice CSV | Search, dates and area produced the same IDs as three pages of results, 23 administrator and 22 restricted. Included empty results, action scopes, explicit full and job completion. |
| Delivery Requests XLSX | Pending Celiac matched quantities and IDs across three pages, 26 and 25 respectively. The warehouse action matched 26. An empty delivery action returned the endpoint's no-results response. Request Report yielded 1, 26 and 0 data rows. |
| Delivery Schedule XLSX | On a multi-line ASN, totals were 720 for all lines, 610 on the selected PO and 350 with an exact line. The restricted account had 460, 350 and 350. Parent and detail totals agreed. |
| Inventory XLSX | Healthcare Summary and by Location matched 17 selected batches, one, zero, 16 warehouse/cleared and 23 full. Checked SFDA, issue scope, record link, grouped summary, expiry window, Item Analysis and movements. Life checked a 17-position fixture, 14 warehouse/cleared, empty, SFDA states and action scope. |
| Life reports XLSX | Matched 19 production batches and 19 events against the paginated results, then 10 each with a narrower grant. Tested search, status, sort, empty reports, 10/1/0 finished products, five raw materials, draft and approved BOM children and two usage lines for one direct reference. |

### Direct production

- A sales job stayed running while a direct order queued on the same line. Both completed, with separate batch outputs. The sales job retained 20 ordered, 20 confirmed and 20 produced. The independent direct run completed 50.
- Checked a line operator and an assigned administrator, an unauthorized line, stale BOM, shortage, FEFO and manual selection. Simultaneous identical submissions produced one run and one reservation. Two separate 60-unit requests against 80 available produced one success and one shortage. Cancellation before start released the reservation.
- Verified Start, Pause, return to queue, resume, two partial completions, waste, an extra two grams issued and two returned, inspection, Quarantine, release, placement and reference searches. Chromium used the booking controls at 1366×768 and 390×844 and confirmed queued references. Start, pause and resume advanced revisions 2, 3 and 4.

## Limits of verification

The local test harness supplied authenticated Flask-Login contexts with separate records and simulated the shared identity lookup for Life. It isolated unrelated services including outbound email, selected cache and shortcut requests and download completion signalling. Test records and scripts are excluded. The local pair was populated for these tests. It was not a restored production backup. No live DigitalOcean cutover, production SSO, external email delivery, real proxy reconnection, physical phone, network failure during a stock transaction or long-duration concurrency soak was performed.

The shared download paths and module-specific handlers were reviewed. The comparisons above are the file-level test coverage. Other combinations of optional report fields, historical datasets, user-defined layouts, selected categories and every standalone export were not individually exercised. The explicit full Healthcare Item Analysis workbook took about 31 seconds in one local run. Production timings remain unverified. Check large exports, real role mappings, live event delivery and both workspaces' sessions during deployment acceptance.

