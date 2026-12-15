# APEX GEN2 0323 — Finished Products, Dispatch Request and Ready to Dispatch repair

## Baseline and scope

This complete application continues the delivered `APEX_0322_Quarantine_Dispatch_Password_Complete.zip`, SHA-256 `621d8949025b1399605c6ab5534257cdf07681a9ba706b2ead95e2b92dfb15d7`. Existing application files and applied migration contents are retained. Verification programs, temporary database clusters and test fixtures are outside the application package.

The release preserves one application and login, independent Healthcare `defaultdb` and Life `apex_sierra_life` PostgreSQL databases, separate sessions and transactions, separate migration histories, permanent BIGINT identities, signed intercompany events and the centralized business-data cache. There is no new database, runtime dependency or required service.

## Causes reproduced and corrections

### Completed stock hidden by later production setup changes

The baseline was exercised through the actual signed order, raw receipt, production booking, start, completion, Quarantine release and warehouse placement services. Normal completed and physically allocated stock did appear in the 0322 Warehouse query. The reproduced failure occurred when later product setup lost its production-line assignment: order recheck left the already-produced Work confirmed but recorded `Production Line Missing`, and Warehouse then hid both existing released batches.

Warehouse now distinguishes three future-production setup errors—missing production line, missing BOM configuration, and invalid/unapproved BOM—from defects that invalidate shipment. An existing completed batch must still pass the original item/PO identities, approved current order revision, canonical remaining quantity, Quality, regulatory control, physical location, hold, removal and date checks. An item identity conflict, stale unissued revision or genuinely ineligible stock remains blocked. The fix does not approve a new production run or alter the saved BOM.

The ordinary and prepared-stock source projection remains shared by Ready to Dispatch and Dispatch Request. It is also used by the Finished Products information view. Source queries are restricted to the selected order, request, source IDs or visible batch page before the physical stock projection is computed. The PO-line Item ID must agree with the Work Item ID, and the production Batch Item ID must agree with that same Work.

### Healthcare demand depended on already released stock

Healthcare's eligible factory **Request Delivery** action previously depended on released stock, preventing a valid request from being created when confirmed demand had no available finished goods. The request now uses the outstanding approved demand, with its exact original PO, line, item, actor, destination and quantity preserved. Its existence creates no second stock reservation.

The Life request list keeps an eligible request visible when available stock is zero. It displays requested, eligible available, dispatched and outstanding quantities and retains original Healthcare references. Available quantity uses the same physical stock and canonical order capacity as dispatch review. An actual dispatch fulfills request demand through the existing permanent fulfillment links; the same dispatched unit cannot be credited to another request.

The repaired inbound path retains a valid request whose requested date passed while its signed event was delayed. Exact request identity and verified mappings govern safe handling of an original request across later PO revisions. This does not permit arbitrary stale revisions or changed item identities. Ordinary Healthcare Sales/Celiac delivery requests retain their existing local workflows; this integration is the signed factory order Request Delivery workflow.

### Missing refresh dependencies

The affected views now include authoritative inventory receipts and locations, stock activities, removals, preparation and commitment records, order state, suppliers, source requests and signed receipt acknowledgements in their dependency clocks. A physical stock change can invalidate the view without a corresponding Batch or Work edit. The central cache and lightweight live revision use these dependencies. The display-cache schema advances to `0323.1` so previous screen contracts are refreshed on upgrade; authoritative business records remain in their owning databases. Cached display snapshots never authorize release, allocation, dispatch or receipt.

## Factory → Finished Products: information only

The actual Factory tracker, `/factory/flow/finished` within the Life workspace, has a dedicated read-only workspace. The distinct Master Data product/BOM editor keeps its existing functionality and permission checks.

The tracker includes:

- Production, Sales Order and Sales PO references; Item Name; Batch Number; manufacture and expiry dates.
- Produced, Quarantine, Released, Pending Allocation, Ready to Dispatch, Dispatched and Received quantities and Current Status.
- The completed-production → Quarantine → release → pending allocation → warehouse allocation → ready → dispatched → received lifecycle.
- Paged original order allocations and recent production, dispatch and signed receipt history.

Delivery, Dispatch, opening-stock, stock-correction and warehouse-allocation actions are removed from this information screen and its obsolete shared Finished templates. The broken Delivery shortcut is removed. Valid shared Warehouse services and protected backend routes remain available to the appropriate Warehouse modules. Finished Products does not reserve stock, post a movement or call intercompany synchronization merely by being viewed.

Pending Allocation and placed quantities come from the same original controlled receipt and its location balances, excluding the protected quarantine position. Ready quantity is bounded by physical eligible stock and canonical outstanding order capacity. Dispatched quantities come from active dispatches and exact load-pick allocation identities.

Received quantities are attributed to the exact signed dispatch line, PO line and batch/date identity. An older receipt without a batch can be assigned automatically only when its actual load line has one batch. Ambiguous legacy receipt attribution is displayed for review instead of repeating a line receipt into every sibling batch. Damage remains part of the full received quantity and is also shown separately.

Search applies on Enter/Search, default pagination remains 10, detail allocation rows have independent server-side paging, and controls and records retain stable UI IDs. A Factory user with Finished View does not acquire Warehouse dispatch authority.

## Warehouse operations and tracking

Completed output follows the approved path:

**Production Completed → Quarantine → Release to Inventory → Pending Allocation → Warehouse Allocation → Ready to Dispatch → Dispatched → Received.**

No Factory Delivery action is required. Previously completed, released and allocated batches use their existing identities and positions immediately through the repaired queries.

Ready to Dispatch retains individual, multiple-item and partial selection, editable eligible batches, a compact confirmation and atomic live validation. Requests provide demand context rather than another reservation or duplicate Ready stock row. A request requiring identity review stays visible but cannot be used to authorize dispatch.

Confirmation posts the Life stock movement and canonical dispatch once, updates the originating order and request quantities, retains outstanding eligible stock, and queues the signed shipment for Healthcare Warehouse Receipt. The receiver chooses and records its own warehouse receipt. Life's **Dispatched → 🚚 Pending Arrival → Received at Healthcare** tracking then updates from the signed acknowledgement; no duplicate arrival confirmation in Life is needed.

## Existing request reconciliation

Additive indexed fields retain original source identity snapshots and bounded recovery state. The existing Healthcare and Life workers process the recovery queue in small batches. Migrations perform no network calls and create no inventory movements, reservations, requests or dispatches.

For an undelivered request paused by a specifically repaired validation failure, recovery releases the original signed outbox event for its normal idempotent retry. It does not invent another request identity or rewrite the signed envelope. Previously acknowledged requests use one persisted reconciliation event carrying the original authenticated envelope; Life verifies that evidence against its original inbox digest before enriching the same request record.

A separately signed authority attachment can prove the original requester against the original signed PO version and its exact receiver inbox digest when ownership changed after the request was created. It is bound to the unchanged request event ID and payload hash, source and destination, actor, PO line, item and original references. It does not relax general order-response permissions or attach to unrelated intercompany events. Original timestamp text is retained where present; historical date-time comparisons use the same instant across UTC and Riyadh offsets.

An old automatic eligibility rejection can reopen only when its original source remains valid and active, sufficient current approved demand remains after other requests, and the receiver's exact order/item mappings still agree. Explicit cancellations, separate business rejections, superseded demand, contradictory mappings or missing evidence remain protected for review. Successful reconciliation preserves historical quantities and identities and records its reason in the audit history.

When a valid request arrives after goods were already dispatched, bounded reconciliation can attribute existing, still-uncredited dispatch picks to that original request. It requires the exact Work/PO-line/item/batch relationships, a real active dispatch after the authenticated request creation time, and the original explicit request restriction where present. It writes only the permanent fulfillment attribution and audit, never another stock movement. A request created after the dispatch receives no historical credit. Parent locks precede request locks, and continuation excludes already credited or nonmatching sources.

## Migrations and deployment

| History | Previous head | New head |
| --- | --- | --- |
| Healthcare local | `20261214_0321_gl_asn` | `20261214_0323_dispatch` |
| Healthcare cloud | `20261214_0321_gl_asn` | `20261214_0323_dispatch` |
| Sierra Life | `life_0037_dispatch_confirmation` | `life_0038_dispatch_repair` |

Healthcare applies only its selected local or cloud history. Life retains its independent history. All previous migration bytes are unchanged. The new source identity fields use BIGINT; remote identifiers are immutable snapshots rather than cross-database foreign keys. Local outbox references use local foreign keys and uniqueness constraints. Recovery scans have partial indexes.

Use the existing updater or DigitalOcean PRE_DEPLOY command `python -m deploy.predeploy_gate --migrate`. Preserve runtime secrets, URLs, permanent database identities, reviewed peer pairing, uploads and existing grants. The supported predeploy migration was executed against a disposable copy of the paired 0322 databases, applying exactly one forward revision in each workspace and confirming both schema contracts and reciprocal pairing. Merely starting the web process is not a substitute for running the migration gate.

## Executed end-to-end verification

Verification used actual Flask routes and application services on isolated independent PostgreSQL databases with the signed in-process transport. It did not use SQLite or replace the stock service with a mock.

| Case | Observed result |
| --- | --- |
| Existing 0322 production | Two actual produced, released and placed batches of 60 and 40 units recovered immediately after upgrade; original IDs and movement counts were unchanged. |
| New 0323 production | A new 100-unit batch followed real raw receipt, booking, start and completion. |
| Partial release/placement | Releasing 60 and placing 50 showed Quarantine 40, Pending Allocation 10 and Ready 50. Completing release/placement brought Ready to 100. |
| No-stock request | A 20-unit approved Healthcare request was accepted and synchronized to Life before stock existed. |
| Existing and new demand | The original 30-unit request and new 20-unit request were fulfilled exactly once. |
| Partial and multiple-item dispatch | Three confirmations dispatched 27, 8 and 165 units, totaling the 200 existing/new units. Partial balances stayed available. |
| Receipt attribution | Receiving the first selected batch did not credit its sibling on the same dispatch line. Partial and complete receipts retained exact batch links. |
| Final physical receipt | Healthcare received 200 units: 199 good and one damaged. Life Finished quantities were exactly 60, 40 and 100 received, with Ready and Pending Allocation zero. |
| Retry/idempotence | Real release/placement retries, confirmation replay, over-dispatch rejection, signed lost acknowledgements and transport retries produced no duplicate stock or dispatch. |
| Permissions | A Finished View-only user read the tracker, received 405 for POST to Finished, and 403 for Warehouse dispatch review/confirmation. Quarantine remained accessible through its own grant. |
| Eligibility protection | Actual QA hold, expired batches, item identity conflicts and unissued PO revisions blocked dispatch. |
| Cache dependencies | A disposable position-only ledger perturbation and restoration, with Batch/Work unchanged, changed the live revision and central cache response from unchanged to refreshed. This targeted clock test was separate from the canonical business workflow. |

Finished-page read checks found no change in stock, dispatch, outbox or inbox counts. Query counts were bounded: 26 statements for either a one-row or 100-row page in the two-existing-batch fixture, and 30 for one detail view. These figures establish bounded query behavior; they are not a production latency benchmark.

DOM checks used actual authenticated PostgreSQL-rendered HTML and the production FactoryFlow/Finished JavaScript, with GET transport stubbed. Search/Clear synchronization, detail/back navigation, four bounded GET requests and preservation of the outer screen shell passed with no POST requests or script errors. Native Chromium could not create its Unix socket in the execution environment, so native visual rendering and screenshots were not verified.

Separate real-worker recovery checks passed for the acknowledged historical request metadata, an actual 0322 automatic date rejection, unchanged original-event retry across a later signed PO revision/requester change, explicit source cancellation, an explicit custom rejection and replacement demand blocking automatic reopening. Repeated worker drains did not add events or stock movements after completion. A fresh normal request was also submitted and delivered through the final authority wrapper, and replay produced only the existing mirror. Unrelated signed PO packets had no request-authority attachment.

An independent authority review accepted the genuine proof and rejected 12 adverse variants covering signature and digest tampering, changed event/source/destination, forged original PO history, wrong actor/item/line/reference and missing original PO inbox evidence. These negative checks left committed record counts unchanged.

A late-arrival attribution check dispatched 50 actual units, credited 30 to the existing request, then credited exactly 10 to an earlier queued request when it arrived. A new request created after that dispatch stayed unfulfilled, with the remaining 10 historical units uncredited. Repeated worker drains added no duplicate fulfillment links or stock movements. A rollback-only missing-mirror check refused to create a replacement for an acknowledged request whose original destination identity was absent.

The final source-capacity check deliberately kept an older Healthcare progress snapshot at zero dispatched while its canonical signed dispatch records already contained 50. With five units of other pending demand, only 45 additional units were available: 46 was rejected with HTTP 409. A valid new one-unit request synchronized successfully and received no credit for a dispatch that predated its creation. Existing fulfillment and movement counts stayed unchanged.

## Preserved behavior and verification limits

Administrator Quarantine access, the Release to Inventory action, 0322 compact partial dispatch, password-reset corrections and the Healthcare GL Guarantee Letter layout remain included. The separate Master Data BOM workflow, production permissions, approved intercompany receipt flow and the two independent databases are preserved.

This package has not been deployed to the live ERP or connected to its production databases. Live data contents, DigitalOcean infrastructure, external WAN latency and real Microsoft OAuth credentials were not tested. The isolated production/request fixtures demonstrate the repaired paths; they do not assert that a particular live request has already been reconciled before deployment.

## Final package integrity

The final source review passed for **1,824 Python files**, the **one changed JavaScript file**, **eight changed templates** and **637 migration hashes**. All **3,246 files from the delivered 0322 application** are retained. Both local and cloud source-only deployment gates passed. Existing password-reset and GL implementation files remain byte-for-byte unchanged apart from shared release markers outside those implementations.

The complete ZIP is assembled from this verified source tree. Archive CRC, every archived member byte and required application/migration/assets are checked during packaging. Test scripts, disposable database data, credentials, caches and verification reports are excluded from the production archive.
