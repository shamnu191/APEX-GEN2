# APEX GEN2 0357

This release continues APEX_0356_DigitalOcean.zip. It keeps the 0356 spacing, Remarks and closure history in ASN Booking. It requires no schema changes, data conversion, new service or writable web startup.

## Sierra Healthcare · Operations → ASN Booking

The preview and Full Details now use the same controls on every page of lines. The pencil beside ASN Qty edits the booking. The single button beside Allocated opens Allocate or Remove Allocation according to the outstanding reservation. The pencil in the active batch heading opens the existing editor. Update and discard still govern changes made in that editor.

Edit Booked Qty shows the live Sales PO remaining quantity, the current booking and the new booking on one row. The maximum includes the current line's eligible commitment once. The dialog explains the full amount that confirmation will release. A reason is required. Save or discard existing stock drafts before changing the quantity.

The prior shared editor required the revised booking to stay fully allocated. The ASN path now rechecks the locked booking, PO balance, active source identities, permissions, protected quantities and revision snapshot. It updates the commitment, releases outstanding holds across the line and records the quantity change and source breakdown in one transaction. Allocation history and posted issues remain on their original records. No inventory issue or new reservation is created by a quantity change. Use Allocate when ready. The direct PO Delivery Request editor retains its own position changes and approval rules.

After a successful edit, the open ASN refreshes its lines, totals and selected list card using the applied filters. The line table drops the old Action column and handles saved layouts, expanded batch details and subsequent lines. A previously loaded 0356 dialog with a batch adjustment can receive a request to reopen before confirming. This protects against silently discarding that adjustment.

## Both workspaces · Search and Tasks

- Enter in the active search field applies its current criteria. The mobile Search or Go action is supported. Arrow keys and Enter still select focused choices. Search actions inside transaction screens stay separate from the transaction's save action.
- Searches use the last submitted criteria for paging. Clearing a draft leaves the prior results in place until Enter. An explicit reset can restore the original list. A search inside a picker retrieves choices. Applying a selected choice to a register requires Enter in the register filters. For forms with a Linked choices hint, focus that hint and press Enter to update dependent options separately.
- The shared keyboard handler also covers controls inserted after loading. Individual screens handle their own result and selection state. Opening a record can still retrieve that record, current membership or live stock data required for the transaction.
- My Tasks, Assigned by Me and Team Tasks use a 360 px default panel with two-row cards. The top row shows the reference, assigning person and creation date. The second shows the subject and actual due date. The original requester is the fallback sender. Existing saved widths and optional card visibility preferences are respected. Full text is available on hover and keyboard focus. The card uses the current list payload. Directory searches are requested on Enter.

## Local verification

The following checks used isolated PostgreSQL 17 databases, synthetic test accounts, test records and Chromium. The browser tests with live data ran the application's Flask view handlers in authenticated test contexts. The test harness supplied the surrounding tab frame and isolated unrelated background services. SQL counts below are statements observed by the SQLAlchemy listener for the measured requests. Each row is an individual action.

### Booking and stock

The test PO line had 1,800 units of capacity. An approved ASN included 100 other lines with 300 units booked in total. The test line started with 1,056 booked, 600 and 456 reserved on separate batches and locations, zero issued, and 744 remaining on the PO. The dialog showed a maximum revised quantity of 1,800. The two full-allocation scenarios each started from the same booking and reservation state.

| Change | Released | Active after save | To allocate | PO remaining |
| --- | ---: | ---: | ---: | ---: |
| 1,056 to 1,000 | 1,056 | 0 | 1,000 | 800 |
| 1,056 to 1,100 | 1,056 | 0 | 1,100 | 700 |
| 1,000 to 999 with 301 held | 301 | 0 | 999 | 801 |
| 1,055 to 1,056 with 600 and 455 held | 1,055 | 0 | 1,056 | 744 |

- On-hand stock stayed at 1,800 and other bookings on the ASN stayed at 300 during the controlled quantity tests. A second incremental allocation was consolidated in the existing allocation group. The release audit identified both batches, both location IDs and their separate amounts.
- Replaying a successful request preserved the result and audit count. Two competing edits of the same snapshot produced one success and one HTTP 409. Invalid, stale, zero, unchanged, excessive and missing-reason submissions preserved reservations. A restricted account received HTTP 403.
- Chromium checked cancellation, opening saved batches, discard, manual partial allocation, fresh FEFO allocation across two locations, a later release, and a read-only account. The edit on line 101 retained the vertical position. Filtered list totals and full header totals were checked separately. Legacy layouts with the Action column, a hidden column, reordering and compact widths were exercised in both views. Both color themes were checked.

### Search requests and SQL

| Control | Draft requests / SQL | Enter requests / SQL |
| --- | ---: | ---: |
| Healthcare Quick Jump | 0 / 0 | 1 / 8 |
| Healthcare ASN register with status | 0 / 0 | 1 / 21 |
| Healthcare Facility picker | 0 / 0 | 1 / 14 |
| Healthcare Item picker with Facility selected | 0 / 0 | 1 / 14 |
| Life Production Lines | 0 / 0 | 1 / 17 |
| Life line staff search | 0 / 0 | 1 / 4 |
| Life Production | 0 / 0 | 1 / 15 |
| Life Quarantine | 0 / 0 | 1 / 10 |
| Life Add to Production picker | 0 / 0 | 1 / 10 |

Typing, pauses, text replacement, changes to dropdowns, focus changes and key repeat were exercised across these flows. Selecting a focused ASN result did not run another search. A repeated keydown produced no duplicate submission. The ASN pager used the applied query, kept the draft visible and excluded it from the Excel link. Simulated tab suspension and return kept the draft with zero measured search requests. A simulated mobile input action sent one request. Life list sorting and paging used the applied query. Life QA access returned HTTP 403 before the test grant and succeeded with access.

### Tasks and additional browser coverage

- PostgreSQL checks in each workspace used a task with different requester and assigning user IDs. All three list queries returned the assigning user and original author separately. Scoped member lookup returned the expected sender. Test inserts were rolled back.
- Browser fixtures covered 28 layouts across both workspaces. All three views passed at 360 and 326 px in light and dark modes. Mobile widths of 320 and 390 px were checked. Cards measured 58 px with two rows. Dates remained aligned. Long text, missing and overdue dates, sender fallback, saved widths, selection, keyboard text, draft filters, paging and the reassignment dialog were exercised.
- Additional Chromium checks with fixture responses covered invoice views and lookups, allocation and exclusions, Transfer Out and replacements, Delivery Note editor and reconciliation, Holdings and direct allocations, receipt item and location search, relocation and 3D search handlers. Direct Receipt paging preserved a submitted query after editing the input. A Life location ID above the JavaScript safe integer limit survived selection unchanged. The 3D checks isolated the handlers from WebGL rendering.

## Deployment and limits of verification

The paired read-only gate verified Healthcare cloud revision 20261220_0354_qty and Life revision life_0052_direct, database identities, pairing and migration integrity. Local /healthz and /readyz both returned HTTP 200. Readiness reported release 0357. Previous 0356 asset URLs returned HTTP 307 to the new version for the tested Quick Jump, Tasks and ASN files. Both new search assets returned HTTP 200 in each workspace.

Use the existing Stage 2 GitHub deployment with the same App Spec, service settings, separate database URLs, signing material and PRE_DEPLOY job. Keep automatic migration limited to PRE_DEPLOY. The included deploy/app.yaml and deployment checks remain in force. Verify readiness and the rollout header before smoke testing both workspaces. Save pending work and reopen older tabs to pick up the new controls. A code rollback uses the previous complete build on the same schema. It does not reverse a committed booking change or restore released reservations.

This is local verification. No production database, DigitalOcean deployment, live cutover, federated login round trip or physical mobile keyboard was used. The test suite sampled modules and did not exercise every authorization combination, locale, saved layout or legacy picker. Full production tab restoration, previously issued or invoiced ASN amendments, and a separate non-ASN request through all approval and rejection steps were not replayed end to end. Test data, scripts, logs and credentials are excluded from the package.

