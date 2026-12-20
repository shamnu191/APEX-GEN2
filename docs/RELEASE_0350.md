# APEX GEN2 0350 · Sierra Healthcare

20 December 2026 · Complete DigitalOcean release based on 0349

## Celiac Hospital

The old assignment list used all Sales Areas for unrestricted users and any authorized active line for restricted users. The same query also controlled access to existing hospital records.

Add, Edit and the local area filter now use the delivery request selector's open Celiac Tender line rules. One correlated EXISTS query ties tender, active order, line eligibility and access to the same line and permanent area ID. Multiple qualifying lines produce a single choice. The application rechecks a new assignment at save. The existing register and historical search keep their previous access restrictions. A saved area that has stopped qualifying can be retained only on its own authorized record. The general Sales Area master is unchanged.

## Transfer Out

On a local 1366 × 768 run at 125% equivalent scaling, the 0349 internal location panel measured 680 CSS pixels in a 502-pixel content region. Its parent could clip the independently scrolling column. The customer allocation table required 1,040 pixels in a 962-pixel wrapper, with a 1,245-pixel unbounded table on the first page. Selecting a row rebuilt the table. The database responses included L5 and the last level. These measurements describe the local reproduction. The operator's live browser was not inspected.

Both pickers now use a bounded list with room below the final input and headings that stay visible. The customer picker keeps its existing pagination and updates ordinary selections in place. The internal picker retains the draft by batch and allocation ID, restores the list position after a batch change and ignores superseded reads. Larger batch selections use the existing lookup in groups of at most 20 batch IDs. This limit applies to the lookup request, never to the number of levels. No new polling or stock cache is involved.

## Local verification

- Used synthetic records in an isolated PostgreSQL 17 pair. The Healthcare administrator saw five distinct eligible choices. Two restricted profiles saw three and two respectively. A fourth account saw no choices and the empty message. The mixed area and repeated eligible lines appeared once each in alphabetical order. Access to an unrelated line and a different representative's Celiac line in the same area did not combine to grant access.
- Verified inactive orders, closed orders, inactive and cancelled lines, unrelated types, areas without POs, denied edits, invalid submissions, closed-area retention, historical register search and more than one hospital in one area. Verified case-insensitive substring filtering, clearing and no-match handling in Chromium.
- Both stock services returned 27 positions across three batches. B501 contained L1 through L21, B502 contained L1 through L5 and B491 had one position. Customer Delivery returned 15 and 12 rows on the two pages. Internal Transfer kept its existing sort order. The test checked both L21 and the final rendered row.
- Used Flask-rendered pages, captured responses from the real local services and headless Chromium. Exercised 1366 × 768 and 1440 × 900 at 100% and 125% equivalent scaling, light and dark themes, tabs shown and hidden. Each of 16 configurations reached Review in both pickers. Checked allocation IDs and quantities in the internal form and customer review data. Customer selections across two pages retained 5, 6, 4, 7 and 8 units for a total of 30. Checked keyboard focus, mouse wheel, touch selection, multiple batches and internal scroll restoration. Additional tests dragged the scrollbar and swiped on both panels at 1366 × 768 with 125% scaling.
- The 0349 View regression passed on initial load, searches, cleared filters, empty results, pages 1 through 3, simulated tab suspension and resumption, double clicks, slow responses and retries. Checked the viewed transfer identity including ID 9007199254740993. Local detail endpoints retained 401, 403 and restricted-record 404 responses. Verified view-only link restrictions and one committed synthetic partial return with a repeated request key. The return service committed the test return internally. Fresh reads confirmed one history entry, one unit returned and three still out. Subsequent detail and list reads left the stock, transfer, return and audit snapshots unchanged.
- JavaScript syntax checks passed. The cloud-profile read-only startup gate verified the independent migration histories and reciprocal pairing. The combined application returned HTTP 200 for both /healthz and /readyz with rollout 0350. The distribution workflow checks the extracted ZIP, local and cloud source integrity and the App Spec schema using doctl.

## Deployment and limits

Use the existing Stage 2 GitHub deployment process and installed App Spec. Keep the existing PRE_DEPLOY job, web startup checks, database attachments, signing keys and environment bindings. This build has no schema or data migration. Both migration histories, Sierra Life, the signed exchange, top bar, tabs and 0349 View handler remain unchanged.

After cutover verify /readyz and the 0350 rollout header. Save any drafts before opening fresh pages for the updated assets. Verify a known authorized Celiac hospital, a closed historical record, the final location on a real batch and the right-side View after searching and paging. To roll back, redeploy the complete 0349 application against the same paired databases. Keep existing migration history intact.

The display tests used CSS viewport and device scale emulation, the application tab strip with a test host, browser touch emulation and local response replay. Physical devices, native browser zoom controls, live accounts, custom table layouts and DigitalOcean cutover were not verified. New stock selections were tested through Review without posting a transfer. The local partial return used only the synthetic database.

