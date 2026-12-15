# APEX GEN2 0330 • Aurora Home, Analytics, intercompany synchronization and GL Created

15 December 2026 · Complete application based on 0329

## Upgrade

Back up the two databases together and follow [DigitalOcean deployment](../DIGITALOCEAN_DEPLOY.md). Run the existing migration gate before serving 0330. Preserve the Healthcare history already selected at the site. Both Healthcare histories advance to `20261215_0330_sync`. Sierra Life advances separately to `life_0047_sync`. The migrations install local PostgreSQL triggers, a partial outbox index and a nullable JSONB pin list on the existing BIGINT preference owner. They leave layout, order, stock and audit history in place. Index creation and trigger installation need database locks. If the migration cannot obtain its locks, drain activity and rerun the gate. Keep the original identity and signing settings.

The signed exchange uses **one additional dedicated PostgreSQL connection per workspace per web process**. Include these sessions in capacity planning. Use direct connections or a session-preserving pool for LISTEN. An idle listener holds no transaction or web pool slot. An unavailable listener can increase delivery latency until recovery. The web service and databases require no new external queue.

## Home and Analytics

Home renders the supplied Aurora launcher at `/home/` and `/life/home/`. The account control links to profile, shortcut settings and logout. The access pills and module counts reflect the logged-in user and authorized destinations. The initial group order follows the reference registry, with explicit administrator ordering taking precedence. Pinning promotes a module in its group. Pins use the workspace's own preference row and leave shortcut order, position and version counters intact. The existing Quick Modules dock remains accessible.

Select **Analytics** to open the previous dashboard directly. The old Procurement Analytics navigation key still resolves saved shortcuts. Existing bookmarks for editing and resetting the dashboard lead to Analytics. Existing widget rows, chart settings and filters remain in their original database. The catalog and layout load only on explicit Analytics entry. Visible widgets load separately, at most two at a time, with a reduced budget while notification work is active. A failed card has its own retry. Expensive charts, details and exports retain their explicit actions. Normal transaction confirmations and visibility checks remain server-authoritative.

### Local verification

* Compared Chromium renders with the supplied HTML at 1440, 1000, 390 and 320 pixels in both workspaces, collapsed and expanded. The grid had three, two, one and one columns respectively, with no document-level horizontal overflow. Actual account names, different page counts, pinned groups and the added Analytics entry change wrapping and grid heights.
* Tested fresh sign-in, both switch directions, incorrect entry identity rejection, search, the slash shortcut, category filtering, expand/collapse, pin persistence across reload, the Quick Modules panel, navigation into Tasks, Analytics and logout. Unchanged shortcut versions did not trigger another state fetch on reload.
* Network and SQL traces across the administrator and restricted user journeys found zero dashboard data requests or widget calculations before opening Analytics. Ordinary pages can read shared display preferences from the existing user layout owner. The projected settings exclude the private widget order. Home skips the delivery alert display settings and has no dashboard scripts.
* Compared 0329 and 0330 on the same four account and workspace combinations. All 25 saved widgets retained their identities, order, parameters and displayed test values. Administrator catalogs retained 163 Healthcare and 158 Life entries. Each restricted account retained all 11 entries and gained the two authorized navigation choices for Analytics. Restricted users without Procurement access opened their personal dashboard. Protected Procurement chart, detail and Excel requests returned 403. Four account or workspace mismatches returned 409.
* Verified chart preview, detail, spreadsheet downloads and dashboard exports. An injected 500 recovered through the chart's Retry control. The earlier run recorded eight 503 responses on optional widget loads. In the 0330 run, all 48 authorized widget reads succeeded. These are observations from a small, variable-load fixture.

## Committed changes and recovery

The earlier Life delivery loop entered schedule serialization every five seconds before determining whether any schedule needed work. Both delivery loops now wait on local PostgreSQL notifications. Commit releases a signal with no business data. Durable queue rows and signed outbox/inbox records determine what can run. A rollback discards the signal with the change. A signal alone cannot create an order or authorize delivery.

A worker checks indexed queue heads after subscribing, reconnecting, receiving a signal, reaching a retry deadline or reaching the 90-second missed-signal recovery interval. It prepares only queues with pending work. Short claims, revision checks and receiver-side deduplication protect replay. A sender commits its claim before transport. Review records and their dependent revisions stay paused pending resolution. Existing recovery tools, independent transaction scopes, notification and operational deadline jobs remain in place.

| Local measurement | 0329 | 0330 |
| --- | --- | --- |
| Two warm Healthcare idle passes | 4 SQL statements each, 35–37 ms | No idle SQL in the 16-second observation |
| Two warm Life idle passes | 8 statements and one schedule lock each, 63–78 ms | No SQL or schedule locks in the same interval |
| Idle recovery | Fixed five-second delivery loop | Indexed queue check at startup and on missed-signal recovery |

The observation started after processing the backlog. A committed catalog change was visible in about 253 ms. One interrupted listener recovered in about 1.68 seconds. These are individual local results. Tests included no-op saves, outer and savepoint rollbacks, competing workers, startup backlog, connection interruption, lost acknowledgements, replay, access, catalog and shipment events. A 5,000-unit approved order retained the exact 3,000 / 1,000 / 1,000 split, schedule IDs, original order line IDs, permanent mapping IDs and linked Life sales lines after a stale queue entry was recovered and the original event replayed. Two deliberately unmatched manufacturing streams on a separate fixture reached review with their successors blocked.

## Healthcare Warehouse → GL → GL Created

The old preview required Print access. A user with view-only rights could open the same authorized document directly but received a 403 on preview. The browser also replaced unrelated failures with the same scope message. The register, detail and preview now apply the same complete-document view checks. A document with any line outside the user's Sales scope stays protected. Permission to view a letter does not grant PDF or mutation access.

The left pane renders current-page summaries. Selection clears the previous actions and highlights the new card immediately. Only the selected preview fragment is requested. The client checks its identity, workspace and content type and discards stale responses. Large letters show 40 rows per range from the single response. The full detail and PDF retain all rows.

### Preview measurements

The comparison used 5,000 letters in isolated PostgreSQL. Times below are median milliseconds across seven Flask requests per case, including test authentication. The last column measures a separate Chromium run from selection through two animation frames after the preview was mounted.

| Letter | 0329 server | 0330 server | SQL count before → after | 0330 browser median |
| --- | ---: | ---: | ---: | ---: |
| Without ASN | 100.42 | 34.18 | 17 → 9 | 367 |
| Linked New ASN | 177.81 | 63.90 | 19 → 11 | 568 |
| 400 batch rows across 100 lines | 95.54 | 56.84 | 17 → 9 | 594 |

The paired large-letter browser test measured 1,855–1,872 ms before and 353–571 ms after, measured from click completion to visible content over two samples each. In the separate 18-selection run, 17 were under one second and one took 1,002 ms. The cold register request took 1,934 ms. Opening the register and selecting an existing card are distinct operations.

Verified selection A → B → C with stale successes and failures, an interrupted fetch, timeout, 500, incorrect response headers, incorrect content type, expired login, revoked access, 403, 404, Retry, retained scrolling, table customization and range controls. Tested IDs beyond JavaScript's exact integer range. A restricted viewer received a 200 preview and 403 PDF response. An administrator received a 200 PDF. Opening Add ASN without confirming and selecting letters left the fixture at 5,000 letters and one booking. Selection creates no stock or booking transaction.

## Additional verification and limits

* A signed raw-material request for 100 units completed through Healthcare dispatches of 60 and 40, two Life receipts and acknowledgements returning cumulative quantities of 60 and 100. Duplicate submissions were idempotent and an excess submission was rejected. The separate shipment test covered signed verification and acknowledgement retry.
* Tested a new Life production batch of 100 units. QA approved 60, released 40 and Warehouse allocated 10. Ready to Dispatch exposed the eligible 10. Dispatching 4 twice with the same request key produced one dispatch, left 6 ready and showed the original dispatch reference under Finished Products. Tested Administrator Quarantine access, production line restrictions, inactive warehouse rejection and location ownership. This fixture stopped at Life dispatch. The signed receipt round trip above used the raw-material flow. Large transaction requests were slower than the launcher. In this sample the Ready register took 2.54–3.95 seconds and the first posting took 4.29 seconds.
* Rehearsed a 0329 upgrade with the Healthcare cloud history and paired Life database in isolated PostgreSQL 17. Both schema checks, the paired identity check and the existing Life cutover gate passed. A separate clean local migration reached both expected heads and retained the expected pairing and Factory cutover restrictions until a fresh site is commissioned. Both migration manifests cover 668 entries combined, with earlier hashes unchanged.
* Ran HTTPS on loopback with a temporary test certificate, Gunicorn, one worker, four threads, pool size two and one overflow per database. Two account types completed repeated switches in both directions with distinct secure cookie paths. Forgot Password, Back to Login and forced password change passed. The last four switches per destination had medians of 701 ms to Healthcare and 1,432 ms to Life. The slowest first Life handoff was 3,058 ms. These include browser and handoff work on a shared test host.
* Six Healthcare Invoice Excel Upload GETs returned 200. The first form appeared in 1,078 ms. Five subsequent form displays had a median of 924 ms, ranging from 490 to 1,544 ms. Server processing took 55–150 ms, SQL 10–34 ms and pool acquisition 1–4 ms. The under-one-second target was met on the median warm sample. It was not met consistently. No Analytics action ran in this navigation test.
* These checks used isolated fixtures. No customer databases were upgraded. Live DigitalOcean ingress, network latency, production concurrency, managed database resources, Docker runtime, OAuth and real email delivery were outside the test environment. A production HTTP 522 was neither reproduced nor established as resolved. For another incident, correlate the exact UTC time, URL and edge request ID with origin connection logs, container events and worker capacity. Compare request acceptance with the existing server, SQL and pool timings. An edge failure can precede Flask entirely. The idle schedule lock and the incorrect GL permission check are independently verified defects.
