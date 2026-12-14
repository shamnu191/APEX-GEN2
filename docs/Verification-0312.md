# APEX GEN2 0312 verification

13 December 2026. The tests used isolated paired PostgreSQL 16.2 databases, Python 3.12, authenticated Chromium sessions and the application’s ordinary forms, signed messages and transaction endpoints. No live ERP connection or live data change was part of this work.

## Browser and order checks

- A 20-line Sales PO occupied one card. The first preview showed 10 lines. Entering 20 displayed the full order without changing the number of cards. A direct link to the last line opened page two at the default page size. Sorting, saved card fields, filter submission and selected-card paging passed.
- Another PO contained two approved products totaling 1,100 pieces. Its first line had 600 and 400 pieces on separate dates. Booking 25 left 575 on the first date and 975 on the line. The selected PO, expanded material details and unfinished search text survived local updates. No new document loaded during booking.
- A 105-piece offer against 100 went to Healthcare review. A separate signed 150-for-100 amendment preserved the original quantity and the existing line. Split approvals, rejection reasons, stale decisions, duplicate submissions and mixed progress were checked. Healthcare showed the original PO with customer-safe progress and requested history on expansion.
- Staff checks covered production, planning and shipping, a denied Quality action, customer restriction on a cached request, restoration of the customer grant and removal of the production line assignment. A revoked user could no longer start the work.
- Cross-page material selection and a partial request for 1.125 kg and 0.5 L produced one pending order with two lines. Replaying that review left one submission. The next review showed 87.875 kg and 3 L outstanding. Incoming quantities stayed separate from eligible physical stock.
- Authenticated browser checks included requests, Sales Orders, production booking, Production, Quality, Finished Inventory, delivery, shortage reports, lot and material details, product, raw material and production line setup, Healthcare review and Open Orders. English and Arabic layouts were checked on representative desktop and narrow screens.

## Stock through delivery

- Direct Entry converted 702.75 g to 0.70275 kg and 1,234.567 mL to 1.234567 L. Two sessions submitting the same 725.5 mg receipt created one 0.0007255 kg lot. Invalid unit, excess precision, invalid release, revoked rights and duplicate attempts were blocked. Ordinary finished-product entry retained its allocation route.
- A 10,250.75 g receipt under inspection left the shortage at 83.29750 kg. Release reduced the shortage to 73.04675 kg. Verified opening stock cleared the remainder without creating a procurement request. Inventory register, summary, movement, lot status and physical locations were cross-checked.
- Excel upload, preview and confirmation handled mixed products and fractional raw material rows. A repeated confirmation posted once. A native Life PO for 2.125 kg was received as 1.875 and 0.25 kg. The excess and replay attempts failed. Newly received supplier and Excel stock remained under inspection.
- Partial relocation, independent location balances, authorized correction and refusal to move booked stock passed. A read of the warehouse map returned fractional quantities and a move of 0.00125 kg updated both locations.
- FEFO booking for five units reserved 0.35 kg and 0.025 L without premature stock deduction. Manual booking used two released positions and excluded an uninspected lot. One of two competing production submissions succeeded. Replayed start and completion created no second movement. Consumption of 345 g plus 2.5 g returned and 2.5 g lost reconciled to the flour issued. The liquid balance reconciled at 24 mL used, 0.75 mL returned and 0.25 mL lost.
- Two output batches of 50 went into quarantine. An authorized decision released 12, rejected two and left 36 on hold from the first batch. Direct delivery and Healthcare Request Delivery were exercised separately. A 20-unit dispatch created no premature receipt. Two warehouse receipts recorded 18 good and two damaged in total, with the discrepancy open and 18 good units in stock. Retrying did not post again.

## Home network evidence

Both versions showed **one actual Home document per deliberate navigation** in the reproduced scenarios. The old handoff also fetched a fully rendered Home for readiness. Each widget completion moved the grid. Build 0312 uses a small authenticated readiness response and updates widget content in place.

| Chromium observation | 0311 | 0312 |
| --- | ---: | ---: |
| Healthcare readiness response, bytes | 453,320 | 230 |
| Life readiness response, bytes | 413,502 | 218 |
| Document navigations per Home visit | 1 | 1 |
| Distinct default widget GETs per workspace | 8 | 8 |
| Maximum requests per successful widget per visit | 1 | 1 |
| Grid reinsertions / removals on initial load | 72 / 80 | 0 / 0 |
| Internal Life order panels on Healthcare Home | 1 | 0 |

The after-run covered 13 visits including login, direct access, module return, saved and customized layouts, retired references and both switch directions. Healthcare rejected a retired factory widget request with HTTP 404. Single-workspace accounts entered their authorized Home directly and received HTTP 403 on the opposite widget endpoint. A malformed readiness response and mismatched account were rejected. A failed widget retried within a bound and recovered manually. Refreshing a single widget sent one preview fetch.

Opening a second tab and returning produced no extra Home documents or widgets. This headless browser kept the tab visible, so three additional focus and visibility event pairs were dispatched in each workspace. Those handlers produced zero extra Home documents or widget requests.

## Measurements

These are samples on a shared runner during isolated verification. SQL counts include the application session checks. Times are elapsed milliseconds and application-process CPU milliseconds. Process peak resident memory varied by run. The results are not production service targets.

| Operation | SQL statements | Elapsed ms | CPU ms |
| --- | ---: | ---: | ---: |
| Life selected Sales PO, 2 lines | 30 | 167 | 124 |
| Life selected Sales PO, 20 lines | 30 | 166 | 119 |
| Healthcare Open Orders preview, 3 items, warm | 17 | 27.2 | 21.8 |
| Material details, warm | 18 | 88 | 55 |
| Shortage report, warm | 19 | 89 | 57 |
| Production / Quality, warm | 23 / 18 | 87 / 73 | 57 / 52 |
| Finished inventory / shipping, warm | 18 / 16 | 93 / 81 | 75 / 58 |
| Direct Entry under inspection | 57 | 833 | 776 |
| Excel confirmation, 100 raw rows | 71 | 1,861 | 1,445 |
| FEFO booking / repeat | 145 / 17 | 1,160 / 30 | 771 / 23 |
| Dispatch including signed propagation | 299 Life + 54 Healthcare | 1,596 | 946 |
| Warehouse Receipt posting | 246 | 1,273 | 772 |

The 10-row and 100-row raw uploads each used 18 preview and 71 confirmation statements. Before filtering the false issue alerts, 100-row confirmation used 270. A genuine ordinary stock issue stayed visible. The customer preview performed zero Life queries. Full history remains more expensive to open. Production booking reached 3.39 seconds in a separate concurrent run. Peak process memory was approximately 268 MiB for the Excel test, 275 MiB for the customer preview and 361 MiB for signed logistics.

Across a direct Home visit through network idle, total statements changed from 224 to 186 for Healthcare and 283 to 276 for Life. Document load in the comparison run was slower, from 306 to 572 ms and from 241 to 341 ms respectively. Process CPU through idle was 1,378 and 1,029 ms in 0312. Peak memory was 284 and 355 MiB. The redraw fix demonstrated less repeated work. It did not establish a universal latency improvement.

An unchanged Healthcare order detail returned HTTP 304 with no response body in 18.2 ms after an initial HTTP 200 in 1,892 ms. Warehouse Receipts returned 304 in 22.2 ms after 171 ms. A Chromium storage harness verified the 10 GB setting with zero initial cached bytes, a saved 25 MB limit, opt-out, two tabs sharing 50 MB, low-quota eviction, and fallback on a simulated quota error. A physical disk-full condition was not reproduced.

## Deployment boundaries

The production-profile pairing check returned ready for both databases with no pending revisions on an up-to-date 0311 pair. A local HTTPS reverse proxy and Gunicorn with one worker and four threads passed login, Healthcare → Life → Healthcare switching, secure cookie paths, readiness checks and the protected integration boundary. No additional database, ledger or revision was introduced.

A live DigitalOcean deployment, Docker image build, external identity provider, external email delivery, full WebGL warehouse interaction and a production-scale load test were outside these checks. Signed application events and in-app notifications were exercised locally. No test harness, fixture data, private configuration or database dump is packaged.
