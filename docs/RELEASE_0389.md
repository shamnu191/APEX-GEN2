# APEX GEN2 0389 · Sierra Healthcare

Based on APEX_0388_DigitalOcean_CMDOR.zip. This release changes Expired Stock, Add to Expired and ASN Booking. The existing DigitalOcean App Spec, deployment commands, database contracts, signed intercompany processing and Sierra Life files are unchanged.

## Using the updated screens

- Open Page Info to see the authorized header actions. Expired Stock groups Add to Expired, Upload Excel and Export Excel beside the heading. The lot count stays with the results. ASN Booking keeps Excel actions and the entry and allocation buttons inside the same header. Each button retains its existing permission.
- Back, summary, search and customization controls remain available where applicable. Page Info appears last. The controls stay visible on phones. A new document starts collapsed unless an explicit saved Page Info preference applies. A loaded tab keeps its current state. Toggling makes no preference write.
- In Add to Expired, the Back to Expired Stock action appears with the title. Back to Inventory remains in the control strip. Search & Filters opens independently. During review, return to edit before changing the filters.
- Enter an optional upper limit in Remaining Shelf Life (%). Enter 30 for 30% or less remaining. Press Enter or Search. Zero includes eligible stock expiring today. Clear removes all criteria. Results show remaining shelf life beside EXP, rounded for display to at most two decimal places.
- The server uses the Saudi business date and compares exact day counts against the decimal limit before counting and paging. It bounds the percentage to 0–100 and excludes missing or nonpositive date ranges when the limit is present. It uses the Inventory calculation for displayed percentages. This display value is separate from the signed review data. Search does not post stock.

## Rollout

Deploy the complete release using the current GitHub and DigitalOcean workflow. Keep the existing secrets, database pair, health checks, capacity and PRE_DEPLOY job. Verify the paired gate, readiness and normal drain. No new migration, backfill, data correction, scheduled job or App Spec change is required. Save work in an older tab before reopening the screen to load the new controls. A code rollback to 0388 uses the same databases.

## Verification

Local checks used disposable PostgreSQL data, the application routes and Chromium. No production records were used.

- At 1440 × 900 the action buttons aligned with the heading. Desktop and phone checks covered light and dark themes, visible and collapsed headers, control order, one instance of each permitted action, repeated toggles, reload, live tab switching and active filters. Switching back to the loaded picker retained 12.5. The toggles and return to the loaded tab made zero network requests in the observed checks. A scrolled results view retained its 73-pixel offset and the edited quantity.
- Verified Inventory and Expired Stock permissions and separate ASN creation, allocation, upload and view grants. Tested the entry, upload and return links. Opened and closed Clear Allocation. Downloaded and read the filtered Expired Stock and ASN spreadsheets. Clearing the Expired Stock filters removed the count, and one item search showed one active filter.
- The 30% search included 29% and 30% and excluded 31%. Checked 0, 12.5, 100, blank, malformed, out-of-range and combined item, batch, MFG and EXP filters. One third was excluded by 33.33 and included by 33.34. A 21.5% search returned 22 distinct positions across three pages. The date display guard handled missing and invalid ranges.
- Typing alone sent no position requests. Enter and Search worked. Selected quantities persisted across pages, Page Info toggles and review. Unconfirmed searches left receipt, location, classification and stock activity counts unchanged. A stale review was rejected after availability fell from 100 to 99. A repeat confirmation returned the original result. A separate browser confirmation classified 3 of 100 units and verified 97 available, 3 pending clearance and 100 physically present.
- The paired pre-deployment check verified the workspace identities and both migration histories. Phone testing included 390 × 840 touch and a 375 × 812 iPhone user agent with standalone display signals in Chromium. A physical iPhone running the installed WebKit app and a live DigitalOcean cutover were not available for verification.
