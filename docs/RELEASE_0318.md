# APEX GEN2 0318 — Factory access, dispatch and inventory correction

Release date: 13 December 2026 (Asia/Riyadh).

## Scope and provenance

This complete release continues `APEX_0317_Sierra_Life_Single_Quantity_Inventory(1).zip`. The source package SHA-256 is `f0f4fa684f973f2ebc524a0735bbbd08f61b32ca38103f28e7f466e7070dd79b`. It implements the supplied Factory Line Access, Warehouse Dispatch Requests and Inventory Simplification brief. Existing unrelated business functionality is retained.

One application and shared login continue to use Healthcare `defaultdb` through `DATABASE_URL` and Life `apex_sierra_life` through `SIERRA_LIFE_DATABASE_URL`. SQLAlchemy sessions, transactions and migration histories remain independent. Cross-workspace business changes use the existing authenticated, signed outbox/inbox mechanism. Permanent BIGINT record identities and integration UUIDs are preserved; browser-facing stock and selection IDs are exact strings.

## Changes and operating behavior

### Factory access and navigation

Active production-line staff assignments restrict operational factory data for every user, including Administrators. Independent module View/Edit rights still apply. Lists, grouped parent totals, details, reports, direct actions, notifications and Home metrics use the same scoped Work/PO relationships. Legacy whole-parent views remain unavailable when a hidden sibling would expose another team's data.

The Healthcare customer exception requires an actual verified intercompany source mapping and reviewed peer identity. Display names cannot establish ownership. Assigned existing orders remain visible when material coverage is zero or configuration needs correction; the order is not resent, copied or deleted. An unassigned order remains stored with only the authorized setup information exposed. Existing external-customer restrictions remain enforced.

Move **Factory Teams** to **Master Data**. Retain its technical permission and shortcut identity. Authorized master/access administrators can configure lines and staff before being assigned themselves. Staff membership does not grant Quality, procurement, dispatch or unrelated access.

Use the existing Sales PO **Add to Production** action to create Pending Production. A separate Planning visit is no longer required. Historical planning and slots remain attached to existing work; Production retains a secondary Schedule History page. The standalone Planning launcher entry is removed and obsolete navigation redirects to an authorized existing page.

### Ready to Dispatch and Dispatch Request

**Warehouse → Ready to Dispatch** shows eligible, released stock even when there is no delivery request. The PO/card preview retains exact PO, Work, schedule, batch, MFG/EXP and source-position relationships. The bounded request selector offers 100 results and retains an explicitly selected request; the separate request queue provides complete paginated access with committed search.

**Warehouse → Dispatch Request** contains actual canonical requests. A request is a reminder and does not itself reserve or deduct stock. Preparing a load does not mark a request fulfilled. A matching committed dispatch does so through permanent `flow_delivery_fulfillment` links to the exact request, Work, pick and batch. Matching observes verified destination/origin and batch restrictions. Overlapping eligible requests are filled by request creation time and permanent request ID, then pick ID. Database guards and transactional validation cap both request and pick totals; reversals retain their audit associations.

The same dispatch service serves both views, so the request queue cannot create a second dispatch/stock system. Live validation checks authorization, released quantity, exact source stock, reservations, holds, expiry and eligible warehouse/location state before committing. Existing signed progress snapshots update the Healthcare Open Order. Old request progress is reconciled through bounded, durable signed processing rather than cross-database writes.

### Healthcare receiving

A direct Life-to-Healthcare dispatch does not ask Life staff for a Healthcare receiving warehouse or rack. The Life source warehouse/stock allocation remains mandatory and validated. The signed dispatch creates or updates the authorized incoming delivery and its **Pending Receipt** capacity. The actual warehouse receipt and Healthcare stock are recorded only when Healthcare receives goods.

The Healthcare receiving user selects an active Healthcare warehouse and eligible location, records actual good/damaged quantities, and uses the existing receiving process. Partial receipts leave the unreceived balance open. Signed delivery replay and receipt retries reuse the original identities. Other external shipment routing remains unchanged.

### Production completion and Quality release

Finish Production records actual output batches, quantities, MFG/EXP and material consumption without a destination-location input. Output enters controlled Quarantine; it does not become dispatchable stock. Pending, Running and Completed behavior and the approved interactive design remain intact.

Manual authorized Quality release selects an active Life warehouse and an eligible location by their permanent IDs. The release moves only the approved portion on the original finished-product receipt. A later partial release can use another valid position; the remaining quarantine amount and every physical position reconcile to the original output. Invalid, inactive and cross-warehouse destinations are rejected before movement. Previously released stock still awaiting Pending Allocation retains its original placement lineage and remains placeable without creating another receipt or consuming raw materials again.

### Inventory display and cache lifecycle

Both Inventory Summary implementations, including the actual Aurora right-side preview, use **Item → Batch totals → Expand Locations**. Batch identity includes the actual item, batch, manufacturing date and expiry. The batch query groups every filtered position before paging. A partial location page never determines the total. Exact server-selected receipt anchors identify location retrieval; client display names cannot select stock.

Location details load only when expanded. Each batch/location view defaults to 10 rows with a bottom-right numeric page-size control applied by Enter. Existing table technical keys and applicable customized columns remain available. Healthcare keeps its authorized On Hand, Booked, Held and Available definitions; unassigned item-level commitments stay at item level and are not added repeatedly to every batch.

Life's normal stock view keeps Qty only. Fractional raw quantities, UOM, quality status and pending raw-production assignment behavior are preserved. Approved storage aisle stock now participates in displayed Qty. The display does not authorize stock use; backend booking, reservation, quality and dispatch rules are unchanged by this presentation correction.

The new views use the existing centralized business-data cache and reviewed dataset field policies. Query windows remain bounded and scoped. Permission/workspace changes clear the active protected display; request generations and abort signals reject stale results. Refreshing a parent batch list destroys obsolete child location watchers, so hidden previews do not accumulate background synchronization reads. The approved cache capacity configuration is preserved.

## Actual functional verification

Verification used isolated PostgreSQL 16.2 databases named `defaultdb` and `apex_sierra_life`, actual application metadata, constraints, foreign keys and application services. No production connection, account, order or stock record was accessed or modified.

- **Factory authorization:** 15 PostgreSQL scenarios covered Administrator line A/B assignment, zero-material coverage, missing-line setup fallback, mixed-parent isolation, exact reports/card totals, notification scope, the previously empty verified Healthcare order scenario, external-customer denial, multiple staff, revoked grants and deactivated lines. Existing records became visible through proper scope; they were not recreated. Central shared-session projection was a controlled fixture; local grants and data authorization were real database reads.
- **Production and Quality:** 10 PostgreSQL scenarios covered slot-free Add to Production, retry reuse, location-free two-batch completion, material consumption once, invalid release destinations, partial release, later release to another position, historical Pending Allocation, exact BIGINT lookup IDs, navigation and equivalent aggregate totals. Actual Quality JavaScript passed 9 DOM scenarios covering stale/aborted lookup responses, exact IDs above 2^53, duplicate save protection, required Quality gates and retained drafts on failure.
- **Home:** all 13 actual Factory metric SQL queries excluded unassigned data, retained mixed-load isolation, exposed newly assigned records and returned zero after complete revocation or deactivation.
- **Dispatch and receiving:** 15 actual PostgreSQL dispatch service scenarios and 8 signed transport/Healthcare receipt scenarios verified no request fulfillment on staging, exact/FIFO/batch-restricted fulfillment, no double deduction, eligibility failures, retries and reversals. Actual combined-application signed outbox/inbox HTTP transport acknowledged dispatch and progress. Bounded durable recovery delivered an older fully dispatched request outside the recent-history window; a lost acknowledgement retried the same event without duplication. Duplicate delivery created no duplicate projection, and tampered data was rejected. A 90-unit dispatch created no Healthcare inventory before receipt. Receiving 45 good and 5 damaged units left 40 outstanding; repeating that receipt added no stock; a mismatched warehouse/location was rejected.
- **Inventory:** 36,002 physical positions per workspace and 12,001 batch identities verified the 1,500 total from 500/600/400 locations, separate items and different dates, filtered 1,100 quantity, full totals across one-row location pages, out-of-range paging, exact IDs above 2^53 and actual route JSON. Life retained a 23.123456789 raw Qty on Hold without releasing it; approved storage aisle stock appeared correctly in both batch and location totals. Actual shipped inventory and Aurora JavaScript passed 11 DOM scenarios per workspace, including lazy loading, page-size Enter, remote updates, detached-watcher cleanup and revoked-access clearing.
- **Workspace switching/cache:** both actual switch preparation functions passed 12 cases each with real local PostgreSQL users/grants and simulated peer readiness transport. Both workspaces' actual cache/storage JavaScript passed 10 partition/lifecycle cases each, including exact user/workspace/deployment/scope identity, no initial preload, revoked scopes, wrong-workspace rejection and online fallback when storage is unavailable. Twelve underlying switch/gate/cache files remain byte-identical to 0317.

### Package and schema checks

All 1,782 Python source files and 553 Jinja template sources parsed successfully. The 13 changed/new JavaScript files passed Node syntax checks. Both new Inventory batch table catalogs compiled with unique stable columns; their repeated preview declarations match. One pre-existing Life Item Analysis customization diagnostic remains in the unchanged 0317 file and is outside this correction.

The actual three inventory-index migration modules (Healthcare local/cloud and Life) executed against isolated canonical PostgreSQL tables through Alembic Operations. Each created the expected index, matched model metadata and retained the same index identity on retry. Existing rows with BIGINT IDs above 2^53 were unchanged. All 606 original migration-tree files remain byte-identical and none are missing.

## Measured performance

Measurements compare original 0317 code with 0318 on isolated representative datasets. Warm medians use repeated executions in the same local environment. These are affected operation measurements, not whole-page DigitalOcean response-time promises. Host load and database cache state affect timing.

| Operation | Fixture | Warm elapsed before → after | Database queries before → after | Python CPU before → after |
| --- | --- | ---: | ---: | ---: |
| Healthcare batch list | 36,002 positions / 12,001 batch groups | 462.39 → 219.95 ms | 2 → 1 | 10.54 → 8.52 ms |
| Life Qty batch list | 36,002 positions / 12,001 batch groups | 363.31 → 237.50 ms | 2 → 1 | 7.30 → 5.59 ms |
| Quality card aggregates | 36,000 batches | 93.28 → 65.49 ms | 8 → 2 | 7.14 → 2.64 ms |
| Ready to Dispatch request selector | 36,014 requests; bounded selector returns 100 | 424.37 → 2.29 ms | 1 → 1 | 554.48 → 2.16 ms |
| Factory Work scope and ten-row page | 36,009 Work records | 16.12 → 15.72 ms | 2 → 3 | 4.81 → 4.31 ms |

The Inventory counts above cover the expensive count/result projection, not ordinary authentication or the transaction-local statement-timeout setup. The updated projection combines complete totals and page metadata in one grouped query. Matching-batch receipt filtering happens before expensive balance calculations. The additive composite receipt index supports exact item/batch/MFG/EXP selection; new detail reads use a 15-second PostgreSQL statement timeout and a 30-second client request deadline.

Quality card SQL round-trip time decreased from 88.049 to 63.253 ms while returning identical aggregates. The request selector improvement comes from avoiding 36,014 ORM rows where only 100 options are displayed; complete results remain accessible through the request queue. Its serialized options decreased from 3,482,190 to 9,328 bytes. The actual ten-row request queue SQL plan executed in 37.098 ms in this fixture.

The access check intentionally adds one indexed active-team query. Its 3-query result returns only 18,005 authorized Work records instead of the old unrestricted 36,009. Median elapsed time was comparable; this is a security correction, not a claim of a broad speedup. DISTINCT verified-parent resolution also removes repeated ownership checks for works sharing one PO.

- **Healthcare Inventory:** first measured execution 589.81 → 339.52 ms; sampled PostgreSQL CPU 460 → 200 ms. Serialized projected page data 40,046 → 2,811 bytes. PostgreSQL backend RSS 73.85 → 72.38 MiB; cumulative Python peak RSS 187.70 → 189.33 MiB.
- **Life Inventory:** first measured execution 1200.41 → 273.96 ms; sampled PostgreSQL CPU 360 → 230 ms. Serialized projected page data 4,270 → 3,221 bytes. PostgreSQL backend RSS 64.73 → 64.98 MiB; cumulative Python peak RSS 264.56 → 265.44 MiB.

Inventory payload comparisons include the change from position rows to batch rows and the approved default size; they are not equal-row compression tests. First executions are not guaranteed cold operating-system caches. Python peak RSS is process-wide and cumulative, so it cannot prove per-operation memory reductions. The access fixture measured 219.37 MiB Python peak RSS and 77.84 MiB PostgreSQL backend RSS before and after. Quality measured 145.29 MiB process peak; the larger dispatch fixture measured 350.96 MiB. No full business cache is loaded into application RAM by these changes.

## Migrations and DigitalOcean deployment

Required additive migrations:

| Workspace/history | New revisions, in order | Purpose |
| --- | --- | --- |
| Healthcare local and cloud | `20261213_0318_dispatch` → `20261213_0318_inventory` | Request-fulfillment projection and indexed inventory batch lookup |
| Sierra Life independent history | `life_0028_dispatch_requests` → `life_0029_inventory_batches` | Permanent fulfillment associations, guarded reconciliation and indexed inventory batch lookup |

Existing migration inputs remain byte-for-byte unchanged. The local/cloud migration integrity manifests include the new revisions. The source-only DigitalOcean deployment gate passed in both local and production/cloud profiles with both current migration heads and 622 integrity checks. It validates the complete package, required reference catalogs, fonts, Excel assets and reviewed business-cache registry before database access.

Use the existing authorized paired-database updater or DigitalOcean PRE_DEPLOY migration job. Apply both histories before starting this release. Retain current database identities, reviewed peers, signing configuration and pending outbox/inbox events. Do not stamp revisions, reset either database, resend existing orders, recreate users or repeat the Factory history transition. No new runtime package is required.

After deployment, an authorized administrator assigns operational staff—including the Administrator if needed—to active lines under Master Data → Factory Teams. Existing module grants still control each action. Existing Healthcare/Life workspace entitlement and identity-repair safeguards remain in force.

## Verification limits

- This package was built and verified locally in isolated PostgreSQL; it has not been deployed to the live ERP or checked against live production data and pairing.
- The actual new migration functions and package migration graph are checked; the entire historical migration chain from an empty database was not replayed. Local service fixtures use current application metadata plus required real migrations.
- jsdom executed actual production JavaScript and DOM events. A usable graphical browser was unavailable, so pixel layout, native dialog rendering, animation and full browser end-to-end behavior remain unverified.
- Both switch preparation directions and cache isolation were checked, but full user SSO and persistent IndexedDB behavior were not exercised in a graphical browser. Signed business-event transport was separately exercised through the actual combined WSGI application.
- The performance evidence covers the changed factory/inventory operations. It does not assert a universal improvement across unrelated modules or guarantee the same latency on DigitalOcean.

The complete application ZIP contains production code, assets, migrations and deployment documentation. Temporary verification scripts, fixtures, databases, logs, bytecode and debugging files are excluded.
