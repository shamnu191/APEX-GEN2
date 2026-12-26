# APEX GEN2 0377 · Module launcher and Expired Stock

## Release and deployment

Built from the complete APEX_0376_DigitalOcean.zip. Keep the deployed Stage 2 App Spec, service and job settings, secrets, session keys, pairing and both database URLs. Use the usual repository deployment. The existing PRE_DEPLOY job and readiness gates stay in place. No new migration, manual data step, permission change or YAML upload is needed. The prior 0376 image can serve or roll back on these same schemas. Existing tabs can keep their loaded version until a normal page load.

The Healthcare migration head remains `20261226_0376_asn`. Life remains on `life_0053_documents`. Local PRE_DEPLOY on an already paired, disposable PostgreSQL 16.2 pair reported both contracts verified and no schema change. The local app answered /healthz and /readyz with HTTP 200. No production database or live DigitalOcean deployment was used.

## What changed

- In each workspace the logo opens Home. Modules sits between the brand and Tabs. The top bar keeps the real Tasks, Quick Jump, switcher, bell and profile controls. The previous launcher placement settings remain saved. They do not move the new button. The top bar no longer draws breadcrumbs.
- The two-pane launcher uses the supplied paper fold, Inter subsets and local outline glyphs. See LAUNCHER_LICENSES.txt. The list starts at the current module or the first permitted module. A left choice changes the right pane. The right heading opens the overview or the existing single destination. Select a page to use the current APEX tab. M toggles the launcher. Ctrl or Cmd plus K, slash or typing in the open menu provide search. Escape dismisses it.
- The existing authorized navigation and Quick Modules metadata supply the menu. The server adds a flag for configured link order. Menu data in memory is shared within one tab host. A session cache stores a layout of indexes, checked against the signed-in workspace, user, scope, catalog revision, current main list and destinations. The page marker stays local to its tab. Missing or corrupt cache data falls back to the authorized page data. Destination permissions remain enforced by the server. There is no module lookup request, timer or preload. Permission changes use existing app refresh and revocation signals.
- Healthcare Inventory → Expired Stock now keeps Upload Excel immediately before Export Excel. The template remains inside Upload Excel. The existing Page Info setting controls the header. The list, export filters, import routes and stock handling are unchanged.

## Local verification

Tests used disposable records and authenticated sessions, including different login and Life user IDs. The development harness and fixtures are excluded from this release.

- Compared both workspaces with the supplied HTML in Chromium. The centered panel measured 650 × 658 at 1440 × 900 with 27 px corners and a 290.2 px left pane. At 1366 × 720, 390 × 844, 360 × 760 and 844 × 390 the panels matched the reference at 650 × 608, 374 × 672, 344 × 672 and 650 × 370 respectively. Verified the open keyframes and 245 ms reverse, reduced motion, touch emulation and repeated interruptions. The desktop header retains the existing app frame inset. Narrow screens keep the real actions available. Below 360 px the right controls wrap below the brand, Modules and Tabs.
- Matched all 66 Healthcare and 51 Life destinations in the two administrator fixtures with each authorized catalog. Restricted fixtures exposed six destinations each. Counts are specific to the test grants. Opened Healthcare ASN Booking and Life Production once each, returned to their selected markers, followed Inventory headings in both workspaces and checked direct navigation to Tasks.
- Checked M, local search, arrow navigation, Home and End, Tab containment, Escape, outside dismissal and focus return. In dark mode at 844 × 390 the two lists scrolled independently while the underlying page stayed at its original scroll position. A dirty editor retained its draft on Stay. Discard Changes opened the selected page once.
- Switched between two loaded tabs with Alt + Q without requests. Restoring the session preserved the two tabs and active Inventory view. Checked cold and warm cache, malformed JSON, invalid indexes, the Healthcare → Life → Healthcare switch, logout, another login, and removing and restoring the restricted ASN Booking grant with a suspended tab. Inventory remained available. A workspace revocation closed the menu and cleared its links. A changed catalog signal also retired open links.
- Blocking both browser storage APIs still allowed repeated menu use and navigation from the authorized page. The forced exceptions also surfaced in existing storage consumers on both versions. No changes were made to the application-wide storage system.
- Checked Expired Stock at widths 1440, 460, 390, 360 and 320 px. The actions shared a row with an 8 px gap. The export-only account saw only Export Excel and the upload route denied access. The original Inventory_Upload_Template.xlsx remained downloadable inside Upload Excel. A filtered export returned one matching batch out of two for each account.

## Page loading and navigation

The comparison used six paired cold and warm Home loads per version and workspace, alternating which release ran first. Both local servers used the same database pair. A cold load used a fresh browser context, followed by a warm load. Values are medians. Load time is the browser load event end. The transfer count includes responses with bytes on the wire. SQL counts use the workspace SQLAlchemy engines during requests. Notification traffic was excluded.

| Workspace | Cache | Build | Load ms | Transfer bytes | Transfers | SQL |
|---|---|---|---:|---:|---:|---:|
| Healthcare | Cold | 0376 | 478 | 2,366,227 | 115 | 21 |
| Healthcare | Cold | 0377 | 475 | 2,413,684 | 105 | 21 |
| Healthcare | Warm | 0376 | 231.5 | 216,480 | 1 | 11 |
| Healthcare | Warm | 0377 | 243 | 208,182 | 1 | 11 |
| Life | Cold | 0376 | 521.5 | 2,266,404 | 109 | 22 |
| Life | Cold | 0377 | 542.5 | 2,311,316 | 98 | 22 |
| Life | Warm | 0376 | 245 | 192,925 | 1 | 13 |
| Life | Warm | 0377 | 234.5 | 184,512 | 1 | 13 |

The largest median increase was 21 ms on Life cold load. The timing ranges overlapped in every pair. The cold payload grew about 2% with the embedded type and artwork. Warm responses shrank by about 8 KB. The local figures do not establish a production latency guarantee.

Opening, hovering, searching, changing groups, scrolling and closing generated no additional requests or SQL. A separate 2.1 second idle sample also had no requests. The motion runs recorded zero layout shift and no growth in event listeners across six consecutive open and close cycles in each workspace.

## Motion and limits of verification

The reference uses 480 ms to open and 245 ms to close. The launcher uses those timings and measures the hinge before moving. Changes between modules use a separate 170 ms list transition. Navigation starts immediately on selection. Reduced motion skips the fold.

The local browser used software rendering with GPU acceleration disabled. Across six cycles at 1440 × 900, animation frame callbacks averaged 14.5 per second in Healthcare and 11.3 in Life. The standalone reference recorded 16.9. The previous static launcher recorded 34.3 and 32.1 over the same observation windows without a paper animation. These are callback rates across the test windows, not hardware display rates. Software rendering showed dropped frames. Extra compositor hints did not improve both workspaces, so the reference motion was retained. The existing reduced motion preference offers immediate transitions on slower clients.

A live App Platform cutover, production traffic and network latency, hardware-accelerated smoothness, physical touchscreen and trackpad behavior, macOS Command keys, and non-Chromium engines remain unverified. Responsive sizes and touch input were emulated. No real customer accounts were used.

