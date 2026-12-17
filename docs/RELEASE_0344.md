# APEX GEN2 0344 · 17 December 2026

Built from APEX_0343_DigitalOcean.zip. The two workspace databases, signing arrangements, top bar, manual tabs, inactive tab suspension, loading artwork, icons and five-minute intercompany recovery policy continue from 0343.

## Before upgrading

The [current automatic deployment instructions](../DIGITALOCEAN_DEPLOY.md) supersede the original rollout procedure. These historical notes describe the functionality and checks of 0344.

Review Healthcare access to **Inventory → Damage and Samples** and **Master Data → Celiac Hospital**. Assign View and Edit through existing user permissions. Before new Celiac intake, enter the approved hospitals and areas. No historical name was guessed or converted into a new hospital relationship. Users can continue processing older requests.

## Changes and checks

Local verification used isolated PostgreSQL pairs, synthetic records, authenticated Flask clients and Chromium against the running application. Quantities below describe those fixtures.

### 1. Leaving an edited page

The previous tracker could infer an empty dropdown or the opposite checkbox state when it missed initialization. On 0343, plain untouched navigation worked here. Replaying a change on the unchanged Newest selection or an unchecked box, changing sort, or delivering a late change after a save each reproduced a false dirty state. The exact event on the reported PC remains unknown.

Both workspaces compare editable form values, checked states and dynamic rows with initialized or successfully saved values. Editors can also register a draft model. Display preferences, filtering, selection and navigation have no effect on the business draft. Saving or cancelling one draft leaves other unsaved work protected.

Checked Sales Orders navigation, preferences and sorting, administrator and ordinary-user sessions, fresh and reused browser profiles, and Life navigation. Tested edits and reversions to quantities and rows, unchanged events, checkbox, radio and select controls, late blur, multiple forms, cancellation, failed and successful save signals and a programmatic draft. Some event sequences used controlled browser inputs on the running page. An unsaved reload produced one prompt. Switching loaded tabs with Alt + Q preserved the edit without prompting or fetching another screen. Individual save handlers in every unrelated module and the user's Windows configuration were outside this run.

### 2. Stock Adjustment

New requests in both workspaces require one nonblank Remarks entry. Details, admin review and audit retain the text. Existing requests with no remarks remain readable and approvable. Checked whitespace and validation errors, preservation of text, pending balances and approval. A two-position case stayed at 100 and 50 until approval and then read 95 and 45. Legacy approvals succeeded on both databases.

### 3. Damage and Samples

Healthcare has separate records, permissions and references for these decreases. Warehouse Damage Reports and Stock Adjustment keep their existing roles. Confirming damage posts immediately after review. The destruction serial is stored as text. Samples go only to the selected approver, identified by permanent user ID. The approver rule used here allows another active Healthcare editor for Damage and Samples, including a qualifying administrator, within the item's supplier scope. The requester cannot decide. Pending and rejected samples leave stock unchanged. Posting uses the existing inventory ledger and position locks.

- Missing serial was blocked. Serial 00057 retained both zeros in the detail, audit and movement reason. Reductions of 10 and 8 from two locations left 90 and 42. A separate repeated one-position confirmation produced one movement.
- Reviewed a FEFO sample split over two batches and three positions. Checked invalid quantities, expiry, held and blocked stock, insufficient quantity, view-only access, inactive, wrong and self approvers, rejection, changed balance and fresh review. The selected user's Action Required entry cleared on decision.
- Two simultaneous approvals followed by a retry produced three movements in total, one per position. A forced failure on the second movement rolled back the entire posting. Checked inventory, location and movement workbooks and the 3D location data and report, including balances of 76 and 42 in a later case. Browser entry covered sample submission, damage confirmation and adjustments. The notification checks used server counts and lists. Long-lived delivery across two browser sessions was not timed.

### 4–5. Celiac Hospital and Sales PO

Enter a hospital name, press Enter, choose the hospital and then choose its area-specific Sales PO. External and internal references identify separate groups of authorized lines. The server verifies the actor, hospital version, area, order and exact line membership. The submitted hospital and area are retained with the chosen order and its eligible lines. Warehouse opens the selected group directly. An invalidated choice requires correction. A legacy request without a PO keeps its selection path.

Tested two hospitals in one area and the same name in a second area, duplicate prevention, active status, search, reassignment and historical values. Tested 123 - 5555, 123 - 8888, 1234 - 007 and a PO without an internal reference. Checked lookup by either identifier, hospital changes, a delayed result, no matching PO, restricted line access, revocation, altered selections and closure before submission. A request for 100 and 10 survived approval and opened the correct two lines in Warehouse. Changing the PO was blocked. Closure after approval returned a correction response. The prior requester approval and all-unable rules remain in use. Every decline, reopening and replacement combination was not separately replayed.

### 6. Pending Celiac workbook

The existing eight-column worksheet uses verified PO membership across matching authorized pages. New selections use the saved line group. Older selected orders use the known order, area and applicable lines. No stock availability test removes a valid requested item. The queue labels missing selections “Awaiting PO selection”. These requests contribute no speculative rows. An empty eligible result explains why the download cannot be generated.

A 16-request pending queue included one awaiting a PO. The workbook contained 17 rows for the other 15 requests. Verified the headers, numeric cells, filters, ordering, a reference search and the empty result. A and B belonged to the selected group. Other groups and areas were excluded. A's 100 appeared once, a split of 35 and 25 combined to 60, and a second proposal retained 25. B's requested 10 remained with blank proposal fields for an outside replacement. The existing shared proposal ownership rule was retained and was not independently stress-tested in this run.

### 7. Available Qty on both holding forms

Available Qty appears beside Qty to Hold with its unit. Existing warehouse, reservation and draft calculations supply the values. In Chromium and response checks, 300 unexpired units with 60 reserved showed 240 PCS in total, with 140 and 100 by warehouse. Expired stock did not contribute. Preparing 15, adding 5 and removing 5 produced 125, 120 and 125. The Operations draft moved from 140 to 120 and back. Excess quantities were blocked. Reusing the Warehouse preview avoided a duplicate opening read. The underlying hold confirmation and locking paths were retained. No new end-to-end holding confirmation was posted for this round.

### 8. ASN Booking

The two optional exact text filters use the same authorized order line. The register, counts, status choices, pages and Excel sheets share that selection. Checked 18 bookings. PO 123 excluded 1234 and 0123. Line 1 excluded 10, 11 and 01. A booking containing 123 line 2 and 456 line 1 did not match 123 line 1. Verified trimming, preserved 01, independent and combined searches, date and status filters, deduplication, page two, Enter, Clear and the filtered workbook. The combined example showed 12 New and one Approved with 13 matching exported lines. Add ASN and Delivery Schedule retain their previous behavior.

## Deployment verification and limits

Healthcare advances from 20261217_0337_adjust to 20261217_0344_inventory in both migration profiles. Life independently advances from life_0049_adjust to life_0050_remarks. New nullable fields preserve old records. New tables start empty. The DDL lock timeout is four seconds. The service policy remains the approved Stage 2 configuration. Use the spec merger with the private live export.

The local cloud-profile rehearsal used the actual paired pre-deploy job. A deliberate Life lock blocked the second upgrade after Healthcare succeeded. Release readiness refused the mixed pair. Authenticated bridge requests still served both workspaces. Retry applied only the missing Life revision. An old rollout acknowledgement was refused. The merger and doctl schema check used a representative configuration. The package gate checks both migration source histories, required files and the deployment policy. The local-profile history was checked at source level.

Under concurrent local test load a login and a database readiness check timed out. The isolated reruns passed. This run provides no production latency or availability estimate. No customer databases, private App Spec, live DigitalOcean cutover, production notification stream or real stock were used. Verify the actual managed database pair, credentials, branch, capacity, login continuity, live delivery and drain behavior using the deployment guide before production cutover.
