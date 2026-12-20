# APEX GEN2 0351 · Page Info

20 December 2026 · Sierra Healthcare and Sierra Life · Based on the complete 0350 DigitalOcean package

## Finding and correction

The 0350 button updated its arrow and expanded state, but the heading scanner skipped mixed headers. The unclassed ASN Booking title wrapper sat beside a toolbar. On the original rendered page the title stayed visible through both clicks. The same failure appeared on Delivery Schedule, Sales Orders, invoice screens and several master lists. On Life Finished Products and Dispatch Request the heading changed while its caption remained.

The register control now identifies the informational branches in the existing top rows. Navigation inserted inside a title stays usable. Page Info no longer marks the Request Report export or Auto Allocation creation link as informational text. A collapsed heading-only row occupies no space. Mixed rows keep the space needed for their controls. Mobile layouts restore the page description when expanded. Queue labels, selected-record headings, status, operational summaries, forms and workflow steps remain separate.

A fresh document starts collapsed. The live document keeps its state across layout scans, updates and tab suspension. Repeated initialization reuses the controller. The toggle runs a local layout pass without requesting a general filter refresh or saving preferences. Factory registers retain the existing Show Top Details control, with caption and title visibility coupled. The native production and quality controls preserve their summaries. The Production Studio screens that have no Page Info control retain their design.

The Life Delivery Schedule template referenced four missing CSS assets. That stopped its loader before the Page Info button could be used. The package supplies unchanged copies of the existing delivery schedule, comparison, preview and view styles under the expected Life paths. No operational handlers or permissions changed.

## Local verification

The test setup used two isolated PostgreSQL 17 databases, Flask-rendered pages and Chromium. It used synthetic administrators and normal users with view grants, a test identity context for Life, a test tab host, local asset serving and replay of rendered responses. Auxiliary account, notification and filter services were isolated from business data.

- 112 main cases passed. Each of 14 screens was checked with two accounts at desktop 1366 × 768 and mobile 390 × 844, with the tab strip shown and hidden at each size. Both light and dark themes were exercised at each size. The tests measured rendered title visibility, related descriptions and workspace captions, the indicator, aria-expanded, retained controls and form values over repeated cycles and layout events. No toggle request or preference write was observed.
- Healthcare cases covered ASN Booking, My Delivery Requests, Warehouse Delivery Requests, Delivery Request Approval, Delivery Schedule, Sales Orders, Transfer Out and Inventory. Life cases covered Review PO Request, Finished Products, Dispatch Request, Ready to Dispatch, Transfer Out and Inventory.
- Another 39 cases passed across 13 screens in three additional display configurations. Additional desktop checks included both Life Delivery Schedule accounts, Life Dispatched, material requirements, shortage captions, production planning, master registers, the legacy Production and Quarantine registers, Healthcare Delivery Request entry pages, invoices, delivery notes, GL, items, hospitals, tasks, notifications, reports, stock holding and receipts. The Life administrator fixture lacked Quarantine authorization. The authorized normal profile passed that register check. No permission override was added to the application.
- A separate Transfer Out interaction used the real register scripts with local page 2 and search results. Page Info stayed expanded across refreshed results. The unsaved search value, selected preview, URL and 79-pixel list scroll offset survived a toggle and a suspended tab round trip. Fresh entry collapsed the heading again. Re-executing the controller and replacing title wrappers repeatedly produced one working button on ASN Booking, Life Finished Products and Life Transfer Out.
- Node syntax checks passed for the modified controllers. The paired read-only startup check verified the cloud and Life migration histories. Both local probes returned HTTP 200, and readiness reported 0351. Prior 0350 Page Info asset paths redirected to the new workspace revisions with HTTP 307. The revised assets returned HTTP 200. The packaging workflow validates the extracted archive, both Healthcare migration profiles, the Life history and the Stage 2 App Spec schema.

## Rollout and limitations

Deploy the complete tree through the existing Stage 2 process. Preserve installed bindings, stable keys, PRE_DEPLOY and read-only web startup. No migration, history change, preference reset or data repair is needed. The build updates the asset revisions and recognizes the previous 0350 asset URLs in each workspace. Save any unsaved edits in old tabs before opening a fresh module to receive the new scripts. Roll back by redeploying 0350 against the same database pair.

No DigitalOcean deployment, live customer records, live federated sign-in, physical mobile device, full browser matrix, every locale or every permission and record variant was tested. After deployment verify rollout 0351, the two health probes, a mixed header, both Delivery Request registers and an authorized Factory register. Repeat the toggle with a selected record and an open filter. Check the title itself and confirm that navigation and operational actions stay available.

