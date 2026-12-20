# APEX GEN2 0352 · Page Info and module actions

20 December 2026 · Based on the complete 0351 DigitalOcean release

## What changed

On a fresh register, Page Info collapses the entire module heading and its action group. Expanding it shows the same authorized buttons, in their original order. The top bar, workspace tabs, parent navigation, invoice categories, summaries, filters and customization controls remain accessible. On native Life registers the existing Show Top Details button controls the group.

0351 protected any branch containing interactive controls. That left seven Sales Orders actions and five Invoicing actions visible for the Healthcare administrator in local reproduction. The replacement identifies the actual register heading and any separate module action slots after Aurora builds the screen. Hidden groups have no layout box or keyboard targets. A Back link embedded in a title moves into the persistent controls. Shared rows retain navigation, selection and transaction controls. Record details and dialogs retain their own actions.

Visibility belongs to the loaded document. A local layout pass handles the change. Page Info makes no request and writes no preference. Switching loaded tabs, replacing results or returning from invoice detail keeps the current state. Opening a fresh register starts collapsed. Existing controls stay mounted with their event handlers.

Two presentation issues found while exercising restored actions also reproduced on 0351. The Life invoice header now initializes its existing Columns and Excel Upload controls once in split view even without a full table. The Healthcare Full View action now hides the split pane at narrow widths where a flex rule overrode its hidden attribute. No upload processing, permissions or transaction logic changed.

## Local verification

Testing used paired isolated PostgreSQL 17 databases, Flask-rendered pages and Chromium. Synthetic accounts represented administrator and restricted access. Tests used a local Life identity context, a test tab host, local delivery of rendered responses and application assets, and isolated ancillary services. No live tenant data was used.

- All 80 primary cases passed across Healthcare Sales Orders and Invoicing, Life Sales Orders and Invoices, and Life's alternate Sales Orders register. Both profiles ran at 1366 × 768 and 390 × 844 with both themes and the tab strip both shown and hidden. Fresh entry, repeated expansion, refresh events and collapse passed. No header action appeared during sampled initial frames. Hidden actions could not receive focus. The restored buttons matched the 0351 labels, IDs, link destinations and order for each account. No network request occurred on toggle.
- For the Healthcare administrator, collapsing the row moved the controls up 105 px on Sales Orders and the categories up 70 px on Invoicing at desktop width. The narrow layout reclaimed 239 px and 170 px respectively. The restricted profile retained only its original four Sales Orders and two Invoicing actions when expanded.
- The broader browser pass completed 290 checks across 145 rendered page and account combinations, including repeat coverage of primary screens. These covered navigation and heading visibility, unchanged control values, repeat toggles and result refreshes. Examples included Delivery Request entry and review, Transfer Out, ASN Booking, Inventory, master lists, Request Report, Life Finished Products, Dispatch Request, Ready to Dispatch and the authorized legacy production and quality views.
- All 20 targeted action scenarios passed. These exercised Columns, CSV selection, switching Full View and Split View, Life More actions, an unsaved Life dialog and the Life Excel Upload dialog where authorized. Healthcare CSV opened once per click and entering Full View triggered one list request. Ten separate navigation clicks each generated one GET to the expected route. The target pages returned 200 when invoked separately in authorized Flask contexts. No import, invoice creation, stock or financial posting was performed.
- Detached and reattached toolbars, keyboard activation, draft filters, invoice category changes, duplicate Back fragments and repeated controller initialization passed. Transfer Out kept the expanded state across search and pagination. A retained tab round trip preserved its selected preview, draft filter, URL and 79 px list offset without a request.
- JavaScript syntax and the paired read-only readiness gate passed. Both local probes returned HTTP 200. Readiness identified build 0352. The previous 0351 asset paths returned HTTP 307 to the new workspace revisions, which returned HTTP 200 with immutable caching. Packaging checks the extracted ZIP, both Healthcare migration profiles, the separate Life history and the retained Stage 2 App Spec with doctl schema validation.

## Rollout

Deploy the complete source through the existing Stage 2 GitHub process. Retain the installed App Spec, bindings, database pair, stable keys, PRE_DEPLOY job and read-only web startup. There is no new schema revision, data repair or preference reset. Save drafts in older tabs before reopening a module to load 0352. Rollback uses the complete 0351 release with the same schemas.

No live DigitalOcean deployment, real federated sign-in, physical-device test or exhaustive browser, language and permission matrix was performed. After deployment check readiness for 0352, then open Sales Orders and Invoicing afresh in each workspace. Verify the controls move up, one click restores the permitted actions and a second removes the entire row. Repeat after a filter change and a loaded tab switch.
