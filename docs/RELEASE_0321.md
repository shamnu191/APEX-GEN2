# APEX GEN2 0321 — Inventory, schedules, Quarantine, dispatch and GL

**Release date:** 14 December 2026, Riyadh.  
**Source:** the complete `APEX_0320_Healthcare_Unified_Invoice_Entry_Complete.zip`, SHA-256 `3da31c2a2f1aefe72a375ed16baf564e63f9634bc7218dbc4532f9ce87a49edc`.

This is the complete application, with production frontend, backend, additive migrations, existing assets and DigitalOcean configuration. It continues the 0320 unified Healthcare invoice workflow. DOE on eligible cancelled Sales PO lines, the established operational remaining calculation, Auto Allocation, financial permissions, invoice/booking relationships and unrelated business workflows are retained.

## Architecture and permanent identities

One application and shared login continue to serve two independent authoritative PostgreSQL databases: Healthcare `defaultdb` through `DATABASE_URL`, and Sierra Life `apex_sierra_life` through `SIERRA_LIFE_DATABASE_URL`. SQLAlchemy sessions, transactions and Alembic histories remain separate. Signed outbox/inbox communication carries schedule, access, dispatch and receiving changes. No cross-database foreign keys or direct business-data writes were added.

New schedule mappings, completion-material records, exact dispatch picks, GL documents and GL/ASN relationships have permanent BIGINT identities and local foreign keys. Browser-facing IDs use strings where JavaScript number precision could be lost. Existing integration UUIDs, peer records, historical account IDs and business source identities are preserved. No new authoritative stock ledger, application service, database or runtime dependency is introduced.

## Life Inventory and human-readable creators

Ordinary eligible raw/local inventory receipts now use **Not applicable** for SFDA. Receipt creation, availability and display use the same eligibility decision; a badge change cannot release a genuine hold. New raw Direct Entry, Excel and normal purchasing receipts use the authoritative existing Inventory service, retain decimal/UOM precision and become usable after required physical placement. The removed Raw Lots/ordinary raw-inspection prerequisites remain removed. Finished-product Quarantine remains mandatory.

The new migration handles historical records conservatively. It requires exact raw-material classification, local receipt/position lineage and appropriate original audit evidence. A pending status without that evidence remains protected. Corrections create audit records and do not alter stock quantities, source links, receipt IDs or genuine regulatory decisions.

Creator display uses verified human-readable names, an existing local human label or a meaningful former-user snapshot. It never renames a technical login or merges identities. Missing historical mirror names are retrieved in one bounded signed batch, checked against existing shared-identity/birth mappings and reused locally. Name-only persistence runs after the request session has been released, avoiding a second simultaneous Life connection or a commit of unfinished business work. Snapshot updates compare their prior value so a concurrent verified name change is not overwritten.

Stock movement and Transfer Out exports resolve creator names by bounded report pages and reuse repeated actor identities; Ready-entry detail uses the same name service. Report generation does not perform a signed lookup for each exported line.

Both Inventory Summary views preserve item → consolidated batch/date → expanded location grouping. Expanded rows show the qualified Location label and applicable quantities. Warehouse and Stock Record remain retired technical column identities, so an older saved table layout cannot restore those visible columns. Healthcare retains its existing quantity columns; Life retains Qty only. Exact warehouse, location and receipt IDs still govern permissions, quantities and protected actions.

## Real approved schedule lines

Ordinary Life response remarks are optional for full, partial, higher-quantity and multiple-date replies. Separate audited rejection, cancellation and correction reasons remain required where applicable.

Approval creates actual individually addressable Healthcare Procurement PO lines and corresponding Life Sales PO/schedule lines under the original parent POs. For an approved 5,000-unit commitment split into 3,000/1,000/1,000, free line numbers use 00010/00020/00030. Occupied line numbers are preserved, and the next valid number is selected without changing issued references. Leading zeros are retained for display.

The mapping records exact source line and schedule identities, approved quantities/dates, revision, prices and financial context. Pending or rejected proposals do not amend the authoritative PO. Exact matching automatic approval and manual acceptance use the same signed reconciliation. Duplicate or out-of-order messages do not create a second commitment. Known historical production and timing slots remain attached to their attributable schedule; ambiguous history is marked **Review Required** without guessing, deleting progress or creating replacement orders.

## Quarantine, material usage and warehouse dispatch

Quarantine is an independent submodule. Explicit View/Edit grants in the existing User Access screen control it, including for administrators. Production-line membership, a legacy factory profile or general administration does not confer release permission. View is read-only. Applicable customer/workspace scope remains enforced, and production operations keep their stricter assigned-line controls.

Production completion records actual material use and one or several output batches without requesting a finished-product warehouse. Output enters Quarantine. A release moves only the approved quantity into the existing Pending Allocation mechanism without a warehouse/rack popup. Warehouse staff subsequently choose actual eligible physical locations. Pending placement cannot be picked or represented as dispatchable stock, and partial/repeated releases preserve one canonical receipt history.

For actual use above the initial material allocation, the completion form requires exact additional eligible stock and a variance reason. The 30 KG → 34 KG case selects and issues the uncovered 4 KG through the existing inventory service. It preserves the entered UOM and normalized stock quantity, existing reservations and the approved BOM snapshot. A shortage or competing stock claim blocks the whole transaction. Lower actual use returns/releases the unused amount through the established ledger; partial completions retain cumulative consumption instead of charging the whole original booking again.

Ready to Dispatch uses eligible released and physically placed finished stock, whether or not there is a delivery request. It supports partial and multi-item exact batch/location selections with FEFO proposals and authorized manual choices. Opening finished stock without an order must be explicitly connected to an approved customer PO/schedule before dispatch. The stock and remaining commitment are revalidated under lock.

Dispatch Request remains a reminder and gains fulfillment only from the actual matching committed dispatch. The Dispatched register shows one outbound parent with its batch details and signed receiving progress. Life does not select a Healthcare destination warehouse. Healthcare selects its own actual warehouse during receipt; partial quantities and discrepancies remain open until the real receiving acknowledgement resolves them. Sending an outbound event alone never means Received.

## Healthcare Warehouse GL and optional ASN

The new module opens the **GL Created** register, using the existing compact list/preview layout, committed search, pagination, table customization and safe read cache. Create GL follows Select PO → Select lines/quantities → Select stock → Review. Its final primary action is **Completed**, which opens the compact ASN/Proforma/status/date popup.

| Completion choice | Saved result and business effect |
| --- | --- |
| Blank ASN, blank or supplied Proforma | Immutable saved GL and printable PDF. No booking, stock reservation, physical issue, invoice or PO remaining deduction. |
| ASN Number supplied | GL, canonical ASN relationship and exact batch allocations save atomically through the existing booking service. Proforma remains optional. |
| Add ASN to an existing unlinked GL | Rechecks the original PO lines and exact saved batch/date quantities. Same-batch relocation is allowed; shortages or ineligible quantities block the whole link and preserve the original letter. |
| Existing compatible ASN | Requires explicit review and canonical authorization; adds only eligible new commitments. Conflicting status/date/reference information is rejected. |

New ASN status may omit Delivery Date. Approved requires the existing valid strictly future date. A failed requested booking does not silently become GL-only. Safe retries reuse the original operation identity, including simultaneous submissions. Cancellation/reopening of a linked ASN changes its displayed actual status without rewriting the issued letter or automatically booking it again.

GL rights do not grant ASN creation, allocation or status-update rights. Stock eligibility and PO capacity are authoritative PostgreSQL decisions at commit time, including after a cached preview. An authorized GL void preserves its audit and does not silently cancel its linked ASN.

ASN Direct Entry and Excel use the existing optional canonical Proforma field. Workbooks without the new optional column remain accepted. Leading-zero text is retained, repeated rows for one ASN must agree, and blank/missing update cells do not erase an existing value. The invoice RGR/proforma workflow is unchanged.

### PDF

The A4 output follows the supplied `Guarantee_Letter_510(1).pdf`: existing Sierra/Alasgmary bilingual letterhead, muted green title/table, thin gold rules, actual issue date, approved recipient/wording and existing authorized company stamp. It is rendered from saved document snapshots, not a screenshot or sample-data background.

The printed columns are exactly **Item description | MFG date | EXP date | Batch no. | Qty | PO line | PO number**. Identical batch/date/item/PO-line quantities across selected locations consolidate; different lines/dates remain separate. Internal warehouse/location/receipt IDs are excluded from print. Reprints retain the original guarantee scope even after an ASN is linked. Multi-page rendering repeats table headers and keeps the final closing/signatory block together.

The existing approved NUPCO recipient context needs no new setting. Non-NUPCO letters require a reviewed recipient configuration keyed by exact Sales PO ID in optional `GUARANTEE_RECIPIENTS_JSON`; see the DigitalOcean guide. Missing approved recipient context is an actionable validation error, not permission to address the wrong customer.

## Cache and performance

All new eligible register/detail reads use the existing centralized cache engine and authorization scope. New local tables have transactional revision clocks and dependency relationships. Overlapping schedule, approval, request and receiving dependencies are combined so one new dependency cannot discard another. Mutable stock selections, review and final writes remain live and authoritative. Exact opening-stock connection and additional-consumption selection do not create offline write queues.

The GL and Dispatched modules are registered in the existing launcher, stable shortcuts, User Access, table metadata and cache. Default page size is 10; existing numeric page-size preferences and Enter behavior remain supported. The GL register was checked with a 200-row preference as well as the default page.

### Measured isolated results

Measurements below are from isolated PostgreSQL fixtures on the verification host. They describe the tested requests, including warm/cold context as stated, and are not a production capacity guarantee.

| Measurement | Before / cold | After / warm | Scope |
| --- | ---: | ---: | --- |
| Life Sales detail, 10 lines | 13 queries; 18.124 ms wall; 7.391 ms DB; 12.858 ms CPU | 9 queries; 11.044 ms wall; 4.099 ms DB; 8.258 ms CPU | Nine-run medians; original 0320 function and revised function on the same fixture. |
| Signed order projection, 60 lines | 18 queries; 30.354 ms wall; 12.212 ms DB | 15 queries; 26.886 ms wall; 8.033 ms DB | Nine-run medians; same quantities, dates, batches and progress. |
| Authenticated GL records, cache replay | 32 queries; 35.73 ms wall; 14.26 ms DB; 3,448 response bytes | 17 queries; 15.83 ms wall; 4.68 ms DB; zero response-body bytes | 2,010 saved GLs; warm HTTP 304 executes zero GL register queries. |

The schedule fixture contained 26 purchase orders, 276 Work lines, 82 approved schedules and 24 production orders. The exact signed replay used 4 queries and a 2.521 ms median. The added placed-stock projection increases temporary Python allocation slightly: the 60-line comparison measured 513.49 KiB before and 629.62 KiB after, while database and wall time decreased. Process peak RSS in that run was 375,676 KiB.

The bounded 10-row GL query, after request-grant context was warm, used 4 queries, 2.94 ms database time, 5.37 ms wall time and 2.92 ms CPU, with process peak RSS 285.20 MiB. This query-only measurement is separate from the authenticated cache requests above. A one-page PDF was 450,744 bytes and took 30.42 ms. Sixty deliberately long printable rows produced 21 pages, 1,118,029 bytes and 1,167.47 ms; process peak RSS reached 299.70 MiB. Large documents are not pre-generated on register opening.

### Actual factory commit comparison

The initial mutation profiling identified receipt/balance projections being built repeatedly for notification recipients who had no access to the changed production lines. For five existing parent-scoped Factory action providers, the revised code first checks the same canonical parent/line scope for the exact changed PO IDs. An empty scope skips the expensive aggregate and resolves obsolete pending actions normally. Positive scope still runs the complete original provider logic. Results are private to one recipient and transaction context; no permissions or stock are shared between users.

Two disposable PostgreSQL database pairs were cloned from the same persisted running-order fixture. Separate subprocesses performed real completion, release and placement commits. Only the original 0320 versus revised notification `Context.query` method differed. The comparison confirmed identical stock/consumption/output, Quality state, FactoryFlow audit payloads and normalized ordinary/action notification recipients.

| Real committed operation | Before wall time | After wall time | Life SQL, before → after | Life DB time, before → after |
| --- | ---: | ---: | ---: | ---: |
| Production completion with actual additional material | 11.784 s | 7.245 s | 449 → 414 | 5.251 → 2.601 s |
| Quarantine release of 25 units | 11.153 s | 7.056 s | 420 → 385 | 5.933 → 2.493 s |
| Warehouse placement of those 25 units | 9.216 s | 5.476 s | 395 → 360 | 4.410 → 2.301 s |

The measured wall-time reduction was approximately 37–41%. Completion CPU fell from 6.745 to 4.765 seconds, release CPU from 6.365 to 4.693 seconds, and placement CPU from 5.007 to 3.285 seconds. Process peak RSS after those three operations was 360.469 MiB before and 350.504 MiB after. Healthcare signed-identity SQL counts remained 150, 138 and 114 respectively, using approximately 28–47 ms of database execution per operation. These full mutations still include recipient-dependent notification and signed-identity work and take several seconds in this fixture; this is a measured improvement, not a claim of instantaneous commits or production-scale capacity.

### Ready projection: remaining measured cost

The Ready stock projection did not become faster on the small comparison fixture. The exact 0320 projection took 19.473 and 17.247 ms on warm runs; the 0321 projection took 35.795 and 33.145 ms. Both used two SQL queries and returned the same 25 eligible units. The current projection enforces the required canonical physical-stock eligibility, holds and reservations. It was retained rather than weakening those checks.

Two additional isolated query-shape trials reused eligible membership or computed staged/free quantities once. Their warm medians were 34.653 and 31.798 ms versus 33.312 ms for the current shape in that run. Neither established a robust improvement: the latter reduced wall time by only 4.5% while database time increased slightly. These experimental query shapes are not in the application. The release therefore does not claim a Ready-query speedup or that every affected read became faster.

## Executed verification

Verification artifacts and synthetic business data stay outside the production package. Actual checks include:

- Full Healthcare cloud and Sierra Life migration chains through the new heads, plus an actual 0320-to-0321 upgrade with historical receipt evidence. The upgrade corrected exactly the two supported fixture cases and preserved genuine hold, genuinely cleared hold, ambiguous hold, quantities and identity fields.
- Eight raw-inventory regression groups using actual PostgreSQL services: Direct Entry, workbook preview/confirmation, exact supplier-PO remaining, physical placement, fractional relocation, real restrictions/provenance, trace reconciliation and concurrent duplicate receipt protection.
- Sixteen signed access/display/cache/report groups: ordinary and administrator Quarantine View/Edit, no profile/line prerequisite, forged unrelated administrator change rejection, original-operation retry, pending and acknowledged revocation, verified historical names, complete source clocks and cumulative invalidation dependencies. Name persistence also passed with Life pool size 1 and maximum overflow 0; repeated report creators reused the same lookup, and actual authorized movement/Transfer Out workbooks rendered successfully.
- Twenty-one schedule checks cover actual database line identities, 3,000/1,000/1,000 splits, occupied numbering, lower/higher offers, pending/rejected proposals, signed duplicate/out-of-order recovery, exact historical attribution, financial totals and ambiguous-history preservation. Newly split lines were exercised through partial FEFO/manual material booking, stock exhaustion and actual production into Quarantine. Mixed opening/production commitments, schedule revision fences, immutable mapping rejection and real detail rendering were also checked.
- Twenty-eight actual factory PostgreSQL acceptance scenarios cover 30 KG booked → 34 KG used with one additional 4 KG issue, multiple quarantined batches, shortage/reason rollback, cumulative partial consumption and unused returns. Release and physical placement reuse the same canonical pending receipt. Exact multi-item dispatch of 20 + 10 units created signed Healthcare inbound data without premature Healthcare stock; partial 12/30 and final 30/30 receipts, actual damage and later Received status synchronized to Life while preserving the earlier Discrepancy history.
- A placed opening balance of 6 units was visible without a delivery request and required an explicit authorized approved schedule connection. Stale retry could not create a second allocation. A concurrent real booking of 9 KG against the same 10 KG source left only 1 KG available; a completion requesting the additional 10 KG failed with a 9 KG shortfall and created no extra issue, finished batch or completion record.
- Fifteen core GL/ASN PostgreSQL groups and seven additional concurrency/HTTP/performance groups. These cover stock neutrality for GL-only, optional metadata, canonical multi-line New/Approved ASN, immutable reprint, failed atomic save, relocation, exact shortage, existing-ASN review, simultaneous retry, competing stock reservation, cancel/reopen behavior, permission revocation, BIGINT JSON and workbook compatibility.
- Seven actual-template GL DOM groups and three root UI groups for popup/draft behavior, retired location columns, decimal quantities, BIGINT identity retention, cache authorization purge and the administrator Quarantine matrix exception.
- Seventeen additional actual-template factory DOM cases passed. They cover exact additional-material picks, 34 → 28 KG recalculation with a 2 KG return, grams conversion, partial/manual returns, retained rejected submissions, pagination-safe validation of all source picks, stale success/failure suppression, two-location dispatch, BIGINT string IDs and final confirmation FormData. The checks exposed and verified fixes for off-page excessive selections in both selectors, an older failed shipping lookup replacing a newer success, and completion errors being written into a hidden panel.
- Live metadata compilation for GL/Dispatched/Ready tables, launcher and shortcut discovery, endpoint ownership and separate edit policies. Actual single/multi-page PDFs were rendered and visually compared with the supplied reference.
- Read-only DigitalOcean source and strict reciprocal-pairing checks passed against the isolated migrated databases. Historical migration hashes remain intact. Full parsing passed for 1,813 Python files, 555 Jinja templates and all 12 changed or added JavaScript files. Final archive integrity and packaged asset checks verify the exact production file set and every archived file against its source. Both workspaces identify this package as `X-APEX-Release: 0321`; static URLs continue to use their content-derived asset revisions.

## Deployment and limits

From fully migrated 0320, Healthcare applies `20261214_0321_schedule_lines` then `20261214_0321_gl_asn`; Life applies `life_0034_inventory_labels`, `life_0035_schedule_lines` and `life_0036_factory_controls`. Retain the existing PRE_DEPLOY `python -m deploy.predeploy_gate --migrate` process and run `python -m deploy.predeploy_gate --check --require-pairing` after deployment. Keep all existing environment secrets, signing keys, uploads and reviewed peer identities.

This work did not deploy to DigitalOcean or modify live databases. Live SSO, the real production data distribution, network latency and browser storage quotas remain environment-dependent. Native Chromium was unavailable because the verification environment contained its wrapper without the browser executable. Interface checks therefore used actual authenticated rendered templates and jsdom interaction; they do not establish native-browser rendering, responsive layout or live production-browser acceptance. The new GL module has no equivalent 0320 endpoint for a like-for-like baseline. Its cold/warm measurements are separate from the directly comparable projections and the isolated before/after notification optimization used by real factory commits.

Existing ambiguous regulatory holds or schedule/production attribution are intentionally left protected for authorized review. Neither an upgrade nor a retry may invent stock, move old identity mappings, delete audit history or fabricate a receipt to force completion.
