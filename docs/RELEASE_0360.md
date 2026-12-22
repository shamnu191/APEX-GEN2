# APEX GEN2 0360 · Sales PO line details

This build continues the complete 0359 DigitalOcean release. The functional change is confined to Sierra Healthcare → Operations → Sales PO → Line Details, including the existing Full View entry point. The surrounding register, Sierra Life, access policy, ledgers, posting services, signed intercompany processing, migration histories and deployment policy are unchanged.

## Using the popup

- Open any authorized line. The two history cards have equal widths on desktop. Each scrolls independently under a pinned table heading. On narrow phones the cards stack. The PO, line number, product and facility remain above the scroll area. The footer stays accessible.
- A document link opens the existing exact record in a new browser tab. Returning to the original tab preserves the line, section state, scroll and draft. The existing discard check still applies when closing an edited line.
- The six quantities keep the live Sales PO calculation and item stock unit. Expand the five rows below them to see the existing fields. Pricing, line corrections, review, transfer, delivery, removal and DOE actions follow the original role and record rules.

## Source and access rules

The popup requests history on the existing authenticated line GET using `history=1`. The server resolves the authorized line first. The ordinary register, PO preview and non-history GET do not run the new document queries. The response uses no-store. Closing or switching cancels the previous load and the client checks the request and returned line identity before rendering.

Each invoice is authorized as a complete parent through the invoice register's visibility query. Only effective contributions with the selected permanent operations line ID are summed. The badge uses the invoice GR state. POD and Review do not count as GR Received. Workflows and the existing allocation and physical delivery resolver supply ASN identities. The selected line and authorized ASN set must agree before a link is displayed. Unverified text is never used to join a document.

The second card reads bookings by operations entry ID without an active schedule filter. It groups children by permanent booking header and uses the existing verified ASN and booking lifecycle status queries. It does not sum a booking again for each allocated batch or location. The failure count includes Rejected and Not Delivered. Cancelled remains separate. Missing module grants hide the corresponding records and counts. Parent Delivery Request access is checked in one additional query only when linked parents are present.

## Local verification

PostgreSQL 17 and Chromium were used with isolated test records. Browser checks used the rendered application pages, local assets and captured Flask responses. The application endpoints and database writes were checked separately.

- Two lines on one PO had the same item. The shared invoice contributed 120 to line 0030 and 37 to line 0040. A fully authorized user saw three invoices and seven history rows on 0030, with one GR received and two failed. One booking split over two 40-unit allocations showed 80 once. A second child of the same booking and multiple invoice contributions also grouped once.
- Tested GR, POD, no GR, Review, missing reference, leading zeros, multiple ASN links, an unrelated same-item ASN, disconnected allocations, corrected and cancelled invoice quantities, returned and failed bookings, a cancelled booking without an ASN and empty history.
- A restricted supervisor saw only the two complete authorized invoices. An out-of-scope line returned 404. A PO-only viewer saw no document rows or counts. Direct unauthorized document and edit attempts returned 403. Tested visible and hidden Delivery Request parents.
- Verified both entry points and all record URL types. The register made no popup history request. The initial opening made one. An intentionally delayed prior line did not replace the newly opened line. Document navigation retained unsaved remarks and the close action offered Stay and Discard Changes. A test remark was committed, reopened and restored with quantities and history unchanged.
- Compared the supplied reference with the 1536 × 1097 rendering. Also checked 1440 × 900, 1366 × 768, 1093 × 614 and 390 × 844, including a dark theme restricted view. Confirmed the two desktop columns, final history rows, sticky headings, quantity strip, expandable sections and footer. Example references, counts, prices and quantities in the design were never embedded in the application.
- The existing PostgreSQL indexes on invoice lines and operations bookings support both selected-line predicates. After permission setup, three invoices and seven bookings used five history statements. The same five statements returned 33 invoices and 37 bookings in the longer test. These counts exclude the existing line-detail queries. The larger test was rolled back.


## DigitalOcean and compatibility

Keep the existing Stage 2 configuration, repository, database attachments, stable secrets and runtime bindings. The maintained App Spec is `deploy/app.yaml`. The existing paired PRE_DEPLOY command and the read-only web startup remain unchanged. No new revision, App Spec upload, record reconstruction, backfill or manual pairing is required for an existing verified 0359 installation. The rollback target remains 0359 with the same database pair and keys.

The first disposable test pair was paired after the schema upgrades. The startup gate refused that setup. A second fresh pair was initialized with reciprocal identities before the reviewed upgrades. After the standard empty Factory transition, the paired PRE_DEPLOY and read-only checks passed without changes to any gate. Both independent histories reported ready with no pending migrations. The combined application returned HTTP 200 for /healthz and /readyz, with rollout 0360 on readiness. A 0359 late asset request returned a private, non-cacheable 307 to the current Healthcare asset version. Both scripts and the stylesheet returned HTTP 200 with immutable versioned caching.

The application source checks include the local and cloud migration manifests and the existing App Spec policy and schema. Verification was local on synthetic records. No live customer data, production traffic, App Platform rollout or production account was accessed. Actual appearance depends on available system fonts, zoom, permissions and record lengths.

