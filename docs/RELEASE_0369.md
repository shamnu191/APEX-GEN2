# APEX GEN2 0369 · Sierra Healthcare register filters

## Using the filters

Open Search & Filters. Sales PO and Invoicing have Facility Name and Area. My Delivery Requests, Delivery Request Approval and Warehouse Delivery Requests each have their own Facility Name filter.

Open a field for ten alphabetically sorted names. Use Load More for the next ten, or type part of a name and press Enter. Press Enter with an empty search to return to the first ten. Arrow keys move between options. Space or Enter toggles a checkbox and Escape closes the menu.

Checked names stay selected while searching. Clear selection affects the open field only. Apply Filters submits the draft once. The existing screen search also submits it. Clear Filters resets the screen. In Sales PO Full View, a filter for a hidden column is available beside the column controls.

## Correction and scope

In 0368 the Sales PO controls initially rendered only the default and selected options. Choices depended on the separate linked-filter action, and the request parser flattened repeated names. The invoice suggestions used only part of the register criteria and had no facility-to-area constraint. The three request queues had no facility criterion.

0369 uses the ASN menu styling and keyboard conventions. Each screen fetches a single field on demand. The server omits that field, retains the other filters and applies permission scope before distinct selection and pagination. The query reads at most eleven result names per page, using the extra name to decide whether to show Load More. Browser drafts remain local to their register. The existing Linked choices action still serves the other filters.

- Sales PO applies both dimensions to a single permitted line before parent selection, line counts, previews and exports. Multiple selected names within a field mean any of those exact names.
- Invoice choices use the current sublist and register criteria. Facility and area belong to the same source row. Saved facility data, legacy PO references and direct-customer names and cities follow the existing source rules. An invoice counts once and keeps its full financial values.
- Request lists use the actual requested line references for PO deliveries and the stored hospital for Celiac. A request without a recorded name remains available with the filter clear. The requester's line visibility and the whole-request checks for approval and Warehouse remain separate. A previously open preview must still belong to the filtered, authorized queue. Warehouse uses the same filter for its pending Celiac workbook.

## Local verification

Testing used a disposable PostgreSQL pair and Chromium with synthetic Healthcare records, an administrator, a restricted salesperson and an account without the request queue grants.

- Checked first and subsequent pages with more than 20 names, partial case-insensitive search, literal wildcard characters, blank search, checkbox selection across searches, field clearing, reopening, and applying to page one. Opening the list and typing in option search issued zero option requests. Tested an interrupted lookup with Retry, keyboard use, light and dark styling and tab suspension and resumption.
- Tested Sales PO and Full View, including the Multiple type, matching line details, a comma in a facility name, same-line matches, and different-line exclusions. Verified repeated names in paging, sorting, Full View links and CSV downloads.
- Tested active and cancelled invoice lists, a saved facility snapshot, a direct customer and city, a mixed invoice, and invoice date, status, payment and text criteria. The mixed invoice appeared once with its full value. Checked return from Full View and restoration across sublists. Both filtered CSV downloads returned only headers for an impossible cross-line pair.
- Tested each request queue independently, including a request with two matching lines, an unrequested line on the same order, a restricted mixed request, a Celiac hospital before and after PO selection, and a private request without a facility. All three choice endpoints denied an account without access. Filtered pending Celiac workbooks returned one or two requests according to the selected hospitals. Checked preserved selections, cleared previews and zero-result lists.
- Verified the paired PRE_DEPLOY and read-only startup checks. Both local health endpoints returned HTTP 200. No schema changes were needed.

## OneDrive connection and deployment corrections

This package also carries both 0368 deployment hotfixes: the Docker source-only
gate does not import credential-dependent ERP configuration, and the interactive
document settings page uses a same-origin Referrer-Policy while preserving CSRF
and account authorization. API and file responses remain no-referrer.

The parent OneDrive collection can be security-filtered instead of forbidden.
The connection test checks only item identities on the parent, follows all
validated pagination and rejects any visible item other than Apex, malformed
response, repeated page, or incomplete check. A direct 403 from the first
parent-list request also passes that part. Parent metadata availability alone
is not treated as permission to browse it. Both exact workspace folders and
their immediate access are still verified. The picker, mappings, uploads and
recovery retain workspace ancestry constraints. Explicit download/preview now
also checks the registered folder and file location before reading the content.
No additional Microsoft calls occur during ordinary module loading or record
attachment-list display.

**Testing:** With APEX_ONEDRIVE_ENABLED=false, reopen Document Storage Settings
and run Test Connection with production approval unchecked. Successful testing
does not authorize production transfers. A successful filtered parent listing
does not establish the absence of unrelated separate grants.

**Production approval:** An administrator independently verifies the selected
application's grants and identifies a known existing folder outside Apex in
the same drive, using their own authorized Microsoft administrative view. Enter
that folder's item ID in the settings page and attest certificate approval and
the test folder's location. The app performs a read-only ID-only probe; it
requires a direct 403. Any successful response, 404 or other inconclusive result
blocks approval. No outside folder can be selected in the picker, and the test
does not display outside names or contents. Do not grant APEX access to the test
folder, or change application permissions just to make the test pass. Repeat
the verification for both workspaces before enabling the existing switch.
The verification fingerprint includes the new boundary policy version, so
previous verification/approval must be repeated; existing destination mappings
and document records are not changed. No new environment keys are required.

The former 0368 instructions about denial of parent metadata and a single
content-only download request are superseded here. APEX's run-time selected
permission and Microsoft folder grants are unchanged. The isolated boundary
response tests included a security-filtered listing, empty listing, 403, visible
outside IDs on first/later pages, malformed pagination, network errors and
successful, denied and inconclusive direct probes. These are mocked Graph
responses, not a live Microsoft tenant integration test.

## Deployment

Use the existing Stage 2 App Spec and normal GitHub deployment with the existing PRE_DEPLOY job. There are no new environment keys, migrations or backfills. Administrators must retest OneDrive under the new boundary policy before enabling transfers. Keep both database bindings, workspace identities, signing keys, OneDrive settings and document registry unchanged. The 0368 application remains schema compatible for rollback. Existing loaded tabs can be refreshed after deployment to receive the new controls.

These checks used local data. Live DigitalOcean deployment, production data, production load, and external Microsoft tenant access were not tested.
