# APEX GEN2 0349 · Sierra Healthcare Transfer Out

20 December 2026

## What changed

The 0348 Aurora register forwarded a right-side View click to the original, hidden table button. The module bound its listeners to the buttons present on initial load. Replacing the table body during a results update left new rows without listeners. A retained preview could also hold a reference to a detached button.

In Healthcare → Warehouse → Transfer Out, the right-side button now carries the transfer's permanent ID and server-generated details URL. A single delegated handler checks its owning Transfer Out panel or preview footer on every click. Clicking an icon inside the button works too. The selected preview and its first View share one authorized request, including when the request is still running. The handoff belongs to that selection only. Closing and reopening the detail reads it again. Nothing is saved to browser storage.

The modal rejects mismatched IDs, cancels obsolete reads and ignores late results. It clears PDF and Return links during a new read, on close and on failure. Replacement previews and tab resumes need no recurring listener registration. No additional background polling or requests on loaded tab switches were introduced.

The existing server endpoints, permissions, SQLAlchemy models, returns, stock posting, audit history, both independent migration histories, signed exchange, Sierra Life and Stage 2 App Spec are unchanged. The application version and links to the updated scripts are versioned for this release.

## Local verification

- Reproduced the 0348 failure with the original JavaScript in Chromium. The initial selection plus View issued two detail requests. After Search the right-side View no longer opened.
- Used isolated PostgreSQL 17 data containing 24 confirmed transfers. The Healthcare Flask list and detail handlers rendered the fixtures for Chromium. The browser replayed those HTML and JSON responses with the actual application scripts. Browser tests included the rendered page layout and a focused run with repeated result replacements. Workspace hosting and unrelated services were simulated. This is separate from an authenticated production browser test.
- On 0349, twelve selections across the initial page, searches, filter clearing, empty results, pages 1–3 and repeated tab suspension and resumption each opened the matching reference with one details GET per selection including View. No network call was triggered by a loaded tab switch. The requested transfer ID 9007199254740993 retained its exact digits. Opening and closing preserved the URL and list scroll position.
- Confirmed nested icon clicks, rapid double clicks, a click before preview completion, a refresh of only the cards and reopening after closing an unfinished read. A delayed response for transfer 523 did not replace transfer 522. An incorrect response ID and simulated 403 and 404 responses showed no previous PDF or Return link.
- Real Flask route checks against PostgreSQL returned 401 for anonymous access, 403 without grants and 404 for a restricted row. An authorized view-only account received details without a return URL. An authorized administrator could open the return form.
- The isolated return service committed one unit against a four-unit test transfer. Repeating its request identity returned the same return record. The detail showed one returned and three still out. Replaying reads through the register and details left original quantities, transfer, return and audit counts unchanged. No customer stock or history was used.

## Local deployment rehearsal

- On a second isolated PostgreSQL 17 pair using the cloud history, the original 0348 startup gate, the 0349 PRE_DEPLOY command and the 0349 read-only web gate all verified both database contracts and reciprocal pairing. No migrations were pending. Healthcare remained on `20261219_0348_delivery` and Life on `life_0051_studio`.
- Local 0349 returned HTTP 200 on /healthz and /readyz. Readiness reported 0349 and expand-v1. Both changed scripts passed Node syntax checks. The unchanged Stage 2 policy passed local doctl 2.19.0 schema validation.
- The rehearsal used synthetic records and a pre-paired 0348 environment. An earlier scratch setup with an unpaired database failed the existing schema proof check. That proof includes the peer identity. A fresh installation or a change of database pairing is outside this update. Keep the working pair and stable keys. No gate was weakened and no migration history was stamped.

## Release procedure

Use the existing GitHub deployment process for a verified, paired 0348 Stage 2 installation. Retain the live service, capacity, branch, domain, encrypted environment bindings, stable secrets, database identities and pairing. No YAML re-upload or schema change is required. Only the PRE_DEPLOY job may use automatic migration. The existing web gate remains read-only. Wait for the candidate to pass readiness, go Active and drain older traffic. A failed gate must leave the previous release serving. For rollback, redeploy the approved 0348 application with the existing pair and keys intact.

## DigitalOcean verification pending

No production deployment or live customer session was available for testing this new release. After deployment, perform the following checks.

1. Verify HTTP 200 on /healthz and /readyz with X-APEX-Rollout 0349 and X-APEX-Schema-Protocol expand-v1 on readiness. Check both workspace sessions. Open a fresh Transfer Out page to load the updated assets.
2. Select a transfer and open View. Compare the displayed reference and the transfer ID in the details request. Search, apply and clear filters, change pages, switch between loaded APEX tabs, return and repeat. Confirm that selections, scroll positions and filters are preserved.
3. Check the Network panel for one details request for a selection and its first View. Double-click and rapidly select two different records under throttling. The latest selection must win. Loaded tab switching alone must issue no new requests.
4. Verify access restrictions, view-only behavior, return history and authorized return navigation. Use designated test stock for a return. Opening details alone must leave stock and history unchanged. Record the deployment ID and actual results separately.
