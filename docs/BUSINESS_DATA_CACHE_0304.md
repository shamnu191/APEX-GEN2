# APEX GEN2 Build 0304 — Business Data Cache

## Purpose and authority

Build 0304 extends the existing browser cache to approved ERP business records: previously requested list pages, detail records, quantities, references, statuses and permitted financial display values. It retains the existing lookup and preference functions. PostgreSQL remains authoritative for every business operation.

The deployment remains one application and one shared login with two independent workspaces:

| Workspace | Authoritative database | Connection |
| --- | --- | --- |
| Sierra Healthcare | `defaultdb` | `DATABASE_URL` |
| Sierra Life | `apex_sierra_life` | `SIERRA_LIFE_DATABASE_URL` |

Each workspace retains its own SQLAlchemy session, transactions and Alembic history. Revision tables live inside that workspace's existing database. Signed intercompany outbox/inbox communication remains the route for intercompany changes. The browser cache introduces no authoritative module database, Redis service, service worker or additional application dependency.

A cached value is a read-only display snapshot. Allocation, reservation, booking confirmation, invoice changes, payments, transfers, PO quantities, receiving and access changes continue through their existing authorized PostgreSQL services. The cache cannot approve transactions, queue offline writes or replay a mutation.

## Source files and explicit dataset policies

The common backend is `apex_runtime/business_cache.py`. Each workspace's `modules/browser_cache/services.py` and `routes.py` supply the live session context and retain the original lookup interface. The identical `static/js/browser_cache.js` implementations use one IndexedDB engine for business windows and existing lookups.

The shipped declaration is `apex_runtime/catalog_data/business_cache_0304.json`. Its workspace sections contain endpoint policies, approved JSON field vocabularies, source profiles, security sources and the installed submodule inventory. `business_cache_sources_0304.json` is the frozen migration source-table inventory. These declarations make coverage inspectable without querying business records.

A policy identifies:

- A stable dataset key and its existing Flask endpoint.
- Approved read methods and response format: JSON, reviewed HTML or mixed.
- Approved JSON fields, including nested fields, and bounded response size.
- Source tables whose committed changes can affect the response or its authorization.
- The existing endpoint and record authorization requirements.
- Whether the route may use the initial navigation loader, and whether an exact window check is required before any cached preview.

Unknown endpoints and unknown JSON fields are not implicitly approved. The existing endpoint still performs its original authorization and record filtering for initial reads and changed windows. A signed receipt of a previously successful exact query is required for an unchanged response to avoid executing that view again. Public route metadata and a trusted-device cookie are performance hints, never grants.

Policy membership does not guarantee persistence of every response. Runtime guards reject action tokens, sensitive fields, incompatible shapes, oversized responses, error responses, streamed documents and other excluded content. The ordinary authorized online response remains available.

## Trusted devices, capacity and isolation

The profile's Business Data Cache section controls trust, capacity and clearing saved data. Available maximum capacities are **10, 25, 50, 100, 250 and 500 MB**, with **50 MB recommended and selected by default**. The maximum is not a storage reservation. APEX progressively stores only data actually requested by the user; login does not download the ERP database.

Usage reports serialized cached-data bytes and saved query windows. Browser accounting and other origin storage may add overhead. The engine checks the browser's storage estimate, applies the smaller available allowance, and falls back to online reads if storage is blocked, unavailable or fails. A capacity choice is scoped to the shared user and deployment family and follows that trusted device across workspaces. The trusted-device setting retains its existing account/workspace controls.

IndexedDB has business windows, small metadata records and transactional byte/count accounting. Ordinary writes update accounting directly. Eviction walks an index of older access metadata only when space must be reclaimed; it does not load all cached ERP payloads into JavaScript memory. An unchanged response updates only small access metadata unless the server has advanced its signed receipt.

Each window is bound to:

1. The permanent workspace user identity, encoded as a string.
2. The workspace, deployment identity and authoritative database instance identity.
3. The current authorization scope, central schema and dataset schema.
4. The stable dataset key and committed query, filters or read-only request body.
5. Response variations, including full-page versus preview, results and invoice-fragment requests.

The committed request key includes `Accept`, `X-APEX-Preview`, `X-APEX-Cards-Only`, `X-APEX-Results`, `X-Requested-With` and `X-Invoice-Fragment`. A full invoice page and a compact fragment therefore cannot share the same response window accidentally.

A separate owner key combines the deployment family and permanent shared login ID. It allows dormant Healthcare and Life windows to coexist even when their local user IDs differ. Opening the other workspace still requires its own fresh authorized context. Different shared users, obsolete current-workspace grants and incompatible partitions are purged. Logout and detected revocation clear private data. A workspace transition cancels visible reads and watches while retaining isolated dormant windows for the same shared owner.

Permanent BIGINT IDs are serialized as strings; numeric identities that have already lost JavaScript precision are not persisted. Record arrays use their permanent IDs for reconciliation, rather than names, displayed references or row positions.

## Loading and authorization

The session endpoint validates the current login, workspace entitlement, account state and applicable grants. It returns a compact `allowed_business_datasets` list instead of repeatedly downloading the complete routing catalog. The client resolves those live keys against the code-owned public policy metadata already embedded in the verified page; the navigation loader needs only its current route's metadata. An empty list permits no persistent business dataset, and unknown keys cannot introduce a new route or field policy. This authorization list stays in memory and is never persisted. Conditional session responses omit unchanged context bodies while still checking current authorization. Older full-policy session responses remain compatible. Cached permissions are never authoritative.

Default business reads keep a saved body private until the original endpoint authorizes the current request and validates the exact signed window receipt. An unchanged response then reuses the local body. Explicit `onCached` previews additionally obtain a fresh session context. They are suppressed whenever either the context or the dataset policy sets `requires_window_authorization`. All non-administrator contexts wait for exact window validation; Life and record-owned policies such as Tasks also retain that protection.

The authorization scope includes the current user's grants, relationship revisions and account/shell state. An indexed digest of that user's own dashboard UI preferences detects presentation changes and deletion. Another user's layout change does not invalidate this user's partition or require loading that other user's preferences. Asset version, schema and business-date changes also participate in revision validation.

Approved read-only navigation pages can use `templates/browser_cache/loading.html` and `business_cache_loading.js`. This is a fresh initial document. It may show an authorized cached main section as an inert preview while checking the server. Inputs and actions remain disabled in the preview. Once the complete current HTML is verified, the loader releases its own cache-controller resources and initializes the ordinary application page once. It does not add an SPA router or retain controllers from a previously running business page.

CSRF values in approved HTML and JSON HTML fragments are stored as placeholders. The client inserts the currently verified token only into the returned in-memory presentation. Tokens, session context and credentials are not written to IndexedDB. Record responses that contain other fresh action tokens remain online.

## Revisions, dependencies and bounded history

`apex_runtime/business_cache_migration_0304.py` installs the following structures independently in each authoritative database:

| Table | Role |
| --- | --- |
| `browser_cache_sources` | Permanent BIGINT source ID, source table, identity column and current revision. |
| `browser_cache_pending` | Transaction-local source staging with a BIGINT ID and source foreign key. |
| `browser_cache_changes` | Bounded committed revision journal with a BIGINT ID, source foreign key, changed record ID and operation. |

Statement triggers cover inserts, updates, deletes and truncation, including bulk SQL and changes by other workers. The pending array is limited to **256 identity/change entries per transaction and source**. Updates can include old and new identities. An overflow, truncation or source without a supported single permanent identity produces an `R` refresh marker instead of an unbounded identity list.

A deferred constraint trigger flushes the staged sources at commit. It locks source rows in stable source-ID order, advances revisions, writes the bounded journal and removes the staging rows within the same transaction. Rollback removes the staged work and does not publish a revision. The deferred design avoids introducing inconsistent cache-clock lock ordering into ordinary business updates. It does not change existing business locking rules.

The journal retains the latest **128 source revisions**. Indexes support lookup by source/revision and source/record/revision. The detail shortcut refuses to rely on history that is outside its conservative horizon or contains a refresh marker.

Source profiles group policies with the same reviewed source dependencies. A policy's revision is derived from its local source clocks and revision epoch, not from a complete invoice or inventory register calculation. Identical source profiles reuse the same declared dependency set; this does not combine workspace databases or create copies of business records in application RAM.

Some quantities can change when time passes, before a scheduler writes a status. Policies that depend on delivery-request offers include an additional deadline token from bounded probes for the next applicable active expiry. That token changes when the deadline passes, forcing the next read to refresh even if a scheduler has not yet persisted the expiry. Detail routes that also finalize expiry, release holds or create audit entries retain their original online hook and are excluded from persistent detail caching.

### What incremental synchronization does

An unchanged signed query receipt and current source revision return `304` without running the expensive register view or downloading its body. When relevant data changes, the existing authorized query produces the requested bounded page or detail again. The server compares stable-ID record hashes with the signed earlier window, returning new or changed records, removed IDs, current ordering and refreshed metadata when that delta is smaller than a snapshot.

This handles records created, modified, deleted, cancelled or entering/leaving the requested result scope. It does **not** claim that every joined register can be reconstructed by selecting only changed table rows. Complex joins, financial/quantity projections and HTML windows use controlled refresh of the requested bounded query window. They do not treat a partially cached register as a complete searchable dataset. HTML has conditional reuse and controlled full-window refresh; it does not use JSON record deltas.

A missing, expired or oversized receipt, incompatible local window, incomplete journal or refresh marker causes a controlled snapshot refresh. The signed receipt is bounded to fit ordinary application-server header limits. The normal snapshot age and server receipt horizon are 24 hours; current authorization is still checked on every protected reuse.

### Nine reviewed detail shortcuts

These endpoints can use the indexed journal to prove that their exact record was unaffected by other changes to the same source table:

| Detail endpoint | Identity source | Route identity |
| --- | --- | --- |
| `items.item_details` | `items` | `item_id` |
| `suppliers.supplier_details` | `suppliers` | `supplier_id` |
| `item_types.item_type_details` | `item_types` | `item_type_id` |
| `po_types.details` | `po_types` | `type_id` |
| `facility_types.details` | `facility_types` | `type_id` |
| `hospitals.hospital_details` | `hospitals` | `hospital_id` |
| `hospital_codes.code_details` | `hospital_item_codes` | `mapping_id` |
| `warehouses.warehouse_details` | `warehouses` | `warehouse_id` |
| `locations.location_details` | `locations` | `location_id` |

The shortcut applies only when the record's source is the sole changed dependency, the epoch is unchanged, the gap is less than 128 revisions, and no matching identity or `R` marker appears. A final source-version check protects against concurrent changes. If another dependency changes, the normal authorized view runs. The client persists an advanced receipt when returned, so watched details do not repeatedly check the same unrelated change.

## Commit-driven and cross-user invalidation

For a trusted device, SQLAlchemy commit hooks collect compact staged source names and publish a dependency-group response header only after the transaction commits. `X-APEX-Business-Invalidated-Groups` identifies the affected source profiles. The client maps those groups to approved datasets and invalidates only matching windows in the current workspace, deployment and shared owner. Existing direct dataset invalidation through `X-APEX-Business-Invalidated` remains supported.

A later processing error does not undo an earlier successful commit. The group header therefore expires dependent windows even when the final HTTP response reports that later error. Rolled-back transactions do not publish the commit notification. If the optional notification lookup is unavailable, authoritative source-clock checks still detect the committed change on the next read.

Invalidation removes affected entries from both request-sharing queues and advances their read generations. A subsequent refresh starts a new request; an older response cannot replace current data. It preserves the selected invoice, filters, pagination and unrelated windows. Cross-tab messages carry workspace/deployment/owner identity, preventing a Healthcare mutation from evicting an unrelated Life partition with a similar dataset name.

Explicit watched reads check up to 32 dataset revisions in a batch while the page is visible, approximately every 30 seconds and on return to the page. Only changed watched data is retrieved. A local committed-group notification can trigger that check sooner. Changes from another user are detected by PostgreSQL revisions, rather than depending solely on browser broadcasts. No unrelated module is preloaded.

## Frontend integration

Existing approved GET reads can use the common `fetch` wrapper without changing their response shape. Unknown routes remain ordinary online requests. POST is never automatically treated as a cached read. A specifically registered read-only POST must use the explicit API.

```javascript
const controller = new AbortController();
const data = await window.ApexBrowserCache.read(readUrl, {
  method: 'GET',
  signal: controller.signal,
  onCached(snapshot, info) {
    // Optional read-only preview. This callback is suppressed when the
    // context or policy requires exact record-window authorization first.
    renderReadOnlyPreview(snapshot, info.refreshed_at);
  },
  onUpdated(current, info) {
    renderCurrentRecords(current, info.refreshed_at);
  },
  watch: true
});
```

`read()` resolves with current authorized JSON. `fetch()` returns a Response and also supports approved HTML. `onCached` and `onUpdated` are optional. Use an AbortSignal and the view's own selected-record/committed-filter checks when replacing the active selection. Abort or `unwatch(url)` stops the old watched read. The caller must not enable transaction actions solely because a cached preview was displayed.

For an explicitly approved read-only POST, pass its JSON body, existing CSRF headers and other existing options to `read()`. The method, body and committed scope participate in the window identity. Never wrap a mutation as a read.

Other public methods are `getContext()`, `setEnabled(value)`, `setCapacity(megabytes)`, `usage()`, `clear()` and `invalidate(datasetOrArray)`. `diagnostics()` exposes local counters. These controls do not change authoritative business records. `releaseForNavigation()` is reserved for the initial navigation loader.

Auto Allocation is intentionally different from ordinary list-page restoration. Opening the hub or Choose POs shows the lightweight controls and options only. Demand caching is invoked only after Enter or Search commits the filters. Cached demand remains read-only until current operational quantities are synchronized and transaction services still revalidate before allocation or booking. Saved Allocations load only when explicitly selected.

## Registering a future submodule

Register a new reviewed dataset during application startup, after its authorized route exists and before `install()` and the first request. Use the common `register_dataset(app, workspace, policy)` API. Registration is a declaration of a safe display contract; its `authorization` text is not an authorization implementation or a permission grant.

The following is an integration pattern for a future module, not an installed module or sample business data:

```python
from apex_runtime.business_cache import register_dataset

register_dataset(app, "healthcare", {
    "key": "shipment_notes.list_rows",
    "endpoint": "shipment_notes.list_rows",
    "methods": ["GET"],
    "format": "json",
    "sources": ["shipment_notes", "shipments"],
    "fields": ["ok", "results", "id", "shipment_id", "text",
               "created_at", "page", "pages", "total"],
    "authorization": "Existing shipment permission and per-shipment scope",
    "read_only": True,
    "requires_window_authorization": True,
    "max_bytes": 2 * 1024 * 1024,
})
```

The developer must also:

1. Keep permanent BIGINT business identities and appropriate same-database foreign keys, and serialize IDs losslessly.
2. Preserve the route's current login, workspace, submodule, activity and record-scope checks.
3. Declare every source that can change the displayed result or its authorized scope, including joined relationships. Do not omit sources merely to obtain more cache hits.
4. Add a forward migration for any new source clock and triggers. Do not modify the frozen Build 0304 migration or create module databases.
5. Approve the complete safe JSON vocabulary and stable record identities; exclude sensitive fields and fresh action capabilities. Review any HTML policy separately.
6. Keep reads bounded, filters committed, database operations indexed and timeouts appropriate. Add no per-row lookup requests or automatic register preloading.
7. Verify initial, unchanged, changed, deleted and scope-changing reads, rollback, revocation and storage fallback. Measure cold/warm queries, time, response bytes and memory using representative data.

New custom policies use their stable key as the dependency group when they do not use a shipped source profile. Registration rejects duplicate keys, unknown routes, unsupported methods and sensitive field declarations. Missing source clocks fail safely to the existing online route and must be corrected through the migration/deployment process.

## Exclusions and online-only cases

| Content or workflow | Reason and retained behavior |
| --- | --- |
| Credentials, password information, access/reset tokens, mail connections, private mail, federation secrets and sign-in state | Never persisted as browser business data. Existing online authentication and communication remain authoritative. |
| User Access, user-account security management and temporary passwords | Security administration stays live. Cached permissions do not authorize reads or transactions. Approved audit/stock-activity display records have their own policies. |
| Temporary uploads, import previews, confirmation state and historical-import capability reads | Original owner/token validation is required for each request. `X-Import-Token` batch reads are excluded. |
| Fresh reply, workflow, form, nonce, request or operation tokens in action-detail HTML | These pages remain online. Tasks and applicable factory/proposal or delivery-request lists can still reuse their safe policies; token-bearing detail responses do not persist. |
| Delivery-request detail routes that finalize expiry or release held stock | Their authoritative expiry, hold-release and audit hook runs online. Related safe lists and data APIs retain cache integration. |
| Signed private document URLs, PDF/Excel/binary downloads and streamed responses | Not stored in the business-data cache. Existing document download and reporting functionality remains available. |
| Create/edit forms and their unsaved state | Form state and action capabilities are not restored as business snapshots. Approved list, detail and lookup/data reads used by those workflows remain available. |
| Auto Allocation's initial hub and new working review | Old demand is not restored automatically. Only an explicitly committed search can reuse its exact authorized window. |
| Unknown endpoints/fields, failed responses, oversized or unbounded reads | Online fallback. A response beyond the declared byte/collection limits is not misrepresented as a complete cached search. |

Blank cache, browser quota limits, disabled trust, expired receipts and storage failure do not enable offline access. If authorization cannot be verified, protected local records are not displayed. Error handling does not convert a failed or uncertain business transaction into a cached success.

## Deployment and operational review

Healthcare advances through `20261210_0304_invoice_remarks` to `20261210_0304_business_cache`; Life advances from `life_0018_user_access` to `life_0019_business_cache`. Healthcare's local/cloud histories retain their existing separation. The existing DigitalOcean predeployment migration gate applies the required forward migrations to the correct databases; application workers do not create or reset databases on startup.

The schema precheck verifies the revision tables, permanent BIGINT keys, source foreign keys, array bounds, checks, indexes, registered source clocks and trigger infrastructure. Existing business rows, permissions, accounts, reservations and audit records are retained. The cache infrastructure does not change FEFO, operational remaining quantities or invoice financial rules.

Runtime diagnostics distinguish cache reuse, snapshots/deltas, unchanged responses, storage failures and eviction. Performance results must separate browser/HTTP fixtures from actual PostgreSQL measurements. A warm display can reduce register SQL and payload transfer, while authorization and local storage still have a measurable cost. Do not treat policy coverage or a simulated dataset count as proof that every production workflow has been load-tested.

## Coverage appendix — installed submodules

The tables below enumerate all **89 installed submodule entries: 50 Healthcare and 39 Life**. Labels come from the current installed navigation/access catalog. Policy counts are derived from the shipped cache registry and canonical endpoint ownership, with the authenticated Tasks family explicitly associated with its installed Tasks entry.

“Policies” means reviewed registered read policies associated with that submodule. Shared endpoint ownership can contribute to more than one row; the column is not additive. Runtime authorization, response safety, boundedness and the exclusions above still apply. In particular, a registered Tasks detail route returns fresh action tokens and therefore remains online. Coverage is not permission to persist every response, every field or unsaved form state.

The detailed endpoint keys, route declarations, safe field profiles and dependency sets are shipped in `apex_runtime/catalog_data/business_cache_0304.json`, rather than being inferred from displayed names.

### Sierra Healthcare

The workspace registry declares **291 distinct endpoint policies**.

| Installed submodule | Stable entry endpoint | Policies | Coverage note |
| --- | --- | ---: | --- |
| Delivery Request Approval | `delivery_requests.approval_list` | 3 | Approved bounded reads; runtime safety checks apply. |
| Tasks | `tasks.list_tasks` | 3 | List/user lookup eligible; token-bearing detail stays online. |
| Dashboard / Audit | `admin.dashboard` | 1 | Approved bounded reads; runtime safety checks apply. |
| Stock Activity | `admin.stock_activity` | 2 | Approved bounded reads; runtime safety checks apply. |
| Item Celiac Denomination | `celiac_denominations.index` | 1 | Approved bounded reads; runtime safety checks apply. |
| Minimum Stock Levels | `minimum_stock.list_levels` | 3 | Approved bounded reads; runtime safety checks apply. |
| Item Master | `items.list_items` | 4 | Approved bounded reads; runtime safety checks apply. |
| Supplier Master | `suppliers.list_suppliers` | 2 | Approved bounded reads; runtime safety checks apply. |
| PO Type | `po_types.list_types` | 2 | Approved bounded reads; runtime safety checks apply. |
| Facility Types | `facility_types.list_types` | 2 | Approved bounded reads; runtime safety checks apply. |
| Item Type Master | `item_types.list_item_types` | 2 | Approved bounded reads; runtime safety checks apply. |
| Hospital List | `hospitals.list_hospitals` | 2 | Approved bounded reads; runtime safety checks apply. |
| Hospital Codes | `hospital_codes.list_codes` | 4 | Approved bounded reads; runtime safety checks apply. |
| Warehouse Master | `warehouses.list_warehouses` | 2 | Approved bounded reads; runtime safety checks apply. |
| Location Master | `locations.list_locations` | 2 | Approved bounded reads; runtime safety checks apply. |
| Inventory | `inventory.list_inventory` | 9 | Approved bounded reads; runtime safety checks apply. |
| Inventory Summary | `inventory.inventory_summary` | 2 | Approved bounded reads; runtime safety checks apply. |
| Expired Return | `expired_return.index` | 3 | Approved bounded reads; runtime safety checks apply. |
| Expired Stock | `expired_stock.index` | 3 | Approved bounded reads; runtime safety checks apply. |
| Item Booked/Hold Report | `item_commitments.index` | 3 | Approved bounded reads; runtime safety checks apply. |
| Item Analysis | `inventory.item_analysis` | 2 | Approved bounded reads; runtime safety checks apply. |
| Movement History | `inventory.movement_history` | 2 | Approved bounded reads; runtime safety checks apply. |
| Entry List | `inventory_entry_list.index` | 2 | Approved bounded reads; runtime safety checks apply. |
| Direct Inventory Entry | `inventory.add_receipt` | 3 | Creation form excluded; approved item/supplier reads retained. |
| Pending Allocation | `inventory.pending_allocation` | 2 | Approved bounded reads; runtime safety checks apply. |
| Warehouse Receipt | `warehouse_receipts.list_receipts` | 8 | Approved bounded reads; runtime safety checks apply. |
| Delivery Requests | `delivery_requests.list_requests` | 12 | Expiry-finalizing detail hooks and token-bearing forms remain online. |
| Damage Reports | `damage_reports.list_reports` | 3 | Approved bounded reads; runtime safety checks apply. |
| Shortage Report | `shortage_reports.list_reports` | 2 | Approved bounded reads; runtime safety checks apply. |
| Celiac Holding | `warehouse_stock_holdings.list_holdings` | 9 | Approved bounded reads; runtime safety checks apply. |
| Transfer Out | `transfer_out.list_transfers` | 15 | Includes authorized transfer/return/history and document read APIs. |
| Order Request | `procurement.my_orders` | 8 | Approved bounded reads; runtime safety checks apply. |
| Create PO | `procurement.new_order_request` | 6 | Creation form excluded; approved supplier/item and related reads retained. |
| Pending Orders | `procurement.pending_orders` | 9 | Approved bounded reads; runtime safety checks apply. |
| Open Orders | `procurement.open_orders` | 12 | Approved bounded reads; runtime safety checks apply. |
| Ready to Ship | `ready_to_ship.list_ready` | 11 | Approved bounded reads; runtime safety checks apply. |
| Shortfall Orders | `procurement.shortfall_orders` | 5 | Approved bounded reads; runtime safety checks apply. |
| Shipments | `shipments.upcoming_shipments` | 3 | Approved bounded reads; runtime safety checks apply. |
| Purchase Orders | `procurement.purchase_orders` | 9 | Approved bounded reads; runtime safety checks apply. |
| Sales Orders | `operations.order_tracking` | 29 | Includes authorized Sales PO detail, history and related read APIs. |
| ASN Booking | `asn_booking.index` | 8 | Approved bounded reads; runtime safety checks apply. |
| Stock Holding | `operations_stock_holdings.list_holdings` | 8 | Approved bounded reads; runtime safety checks apply. |
| Auto Allocation | `auto_allocation.hub` | 20 | Hub does not restore demand; explicit search and saved/detail APIs retained. |
| Delivery Schedule | `operations.booked_qty` | 13 | Approved bounded reads; runtime safety checks apply. |
| My Delivery Requests | `delivery_requests.operations_requests` | 10 | Expiry-finalizing detail hooks and token-bearing forms remain online. |
| Delivery Notes | `delivery_notes.list_notes` | 16 | Approved bounded reads; runtime safety checks apply. |
| Request Report | `request_report.index` | 3 | Approved bounded reads; runtime safety checks apply. |
| Invoices | `invoices.list_invoices` | 28 | Includes applicable invoice list/detail/report data; binary downloads excluded. |
| Procurement Analytics | `procurement.procurement_analytics` | 1 | Approved bounded reads; runtime safety checks apply. |
| 3D Warehouse | `warehouse_map.warehouse_map` | 6 | Approved bounded reads; runtime safety checks apply. |

### Sierra Life

The workspace registry declares **179 distinct endpoint policies**.

| Installed submodule | Stable entry endpoint | Policies | Coverage note |
| --- | --- | ---: | --- |
| Delivery Request Approval | `delivery_requests.approval_list` | 3 | Approved bounded reads; runtime safety checks apply. |
| Order Request | `factory.order_requests` | 7 | Token-bearing action details remain online. |
| Confirmed Orders | `factory.confirmed_orders` | 11 | Token-bearing action details remain online. |
| Tasks | `tasks.list_tasks` | 3 | List/user lookup eligible; token-bearing detail stays online. |
| Minimum Stock Levels | `minimum_stock.list_levels` | 3 | Approved bounded reads; runtime safety checks apply. |
| Item Master | `items.list_items` | 5 | Approved bounded reads; runtime safety checks apply. |
| Supplier Master | `suppliers.list_suppliers` | 2 | Approved bounded reads; runtime safety checks apply. |
| PO Type | `po_types.list_types` | 2 | Approved bounded reads; runtime safety checks apply. |
| Item Type Master | `item_types.list_item_types` | 2 | Approved bounded reads; runtime safety checks apply. |
| Hospital List | `hospitals.list_hospitals` | 2 | Approved bounded reads; runtime safety checks apply. |
| Hospital Codes | `hospital_codes.list_codes` | 4 | Approved bounded reads; runtime safety checks apply. |
| Warehouse Master | `warehouses.list_warehouses` | 2 | Approved bounded reads; runtime safety checks apply. |
| Location Master | `locations.list_locations` | 2 | Approved bounded reads; runtime safety checks apply. |
| Inventory | `inventory.list_inventory` | 9 | Approved bounded reads; runtime safety checks apply. |
| Inventory Summary | `inventory.inventory_summary` | 2 | Approved bounded reads; runtime safety checks apply. |
| Item Analysis | `inventory.item_analysis` | 2 | Approved bounded reads; runtime safety checks apply. |
| Movement History | `inventory.movement_history` | 2 | Approved bounded reads; runtime safety checks apply. |
| Direct Inventory Entry | `inventory.add_receipt` | 3 | Creation form excluded; approved item/supplier reads retained. |
| Pending Allocation | `inventory.pending_allocation` | 2 | Approved bounded reads; runtime safety checks apply. |
| Warehouse Receipt | `warehouse_receipts.list_receipts` | 7 | Approved bounded reads; runtime safety checks apply. |
| Delivery Requests | `delivery_requests.list_requests` | 6 | Expiry-finalizing detail hooks and token-bearing forms remain online. |
| Damage Reports | `damage_reports.list_reports` | 3 | Approved bounded reads; runtime safety checks apply. |
| Shortage Report | `shortage_reports.list_reports` | 2 | Approved bounded reads; runtime safety checks apply. |
| Holded Stock by Warehouse | `warehouse_stock_holdings.list_holdings` | 5 | Approved bounded reads; runtime safety checks apply. |
| Transfer Out | `transfer_out.list_transfers` | 12 | Includes authorized transfer/return/history and document read APIs. |
| Order Request | `procurement.my_orders` | 7 | Approved bounded reads; runtime safety checks apply. |
| Create PO | `procurement.new_order_request` | 6 | Creation form excluded; approved supplier/item and related reads retained. |
| Pending Orders | `procurement.pending_orders` | 8 | Approved bounded reads; runtime safety checks apply. |
| Open Orders | `procurement.open_orders` | 11 | Approved bounded reads; runtime safety checks apply. |
| Ready to Ship | `ready_to_ship.list_ready` | 10 | Approved bounded reads; runtime safety checks apply. |
| Shortfall Orders | `procurement.shortfall_orders` | 5 | Approved bounded reads; runtime safety checks apply. |
| Shipments | `shipments.upcoming_shipments` | 5 | Approved bounded reads; runtime safety checks apply. |
| Purchase Orders | `procurement.purchase_orders` | 8 | Approved bounded reads; runtime safety checks apply. |
| Sales Orders | `operations.order_tracking` | 25 | Includes authorized Sales PO detail, history and related read APIs. |
| Delivery Schedule | `operations.booked_qty` | 12 | Approved bounded reads; runtime safety checks apply. |
| My Delivery Requests | `delivery_requests.operations_requests` | 10 | Expiry-finalizing detail hooks and token-bearing forms remain online. |
| Invoices | `invoices.list_invoices` | 6 | Includes applicable invoice list/detail/report data; binary downloads excluded. |
| Procurement Analytics | `procurement.procurement_analytics` | 1 | Approved bounded reads; runtime safety checks apply. |
| 3D Warehouse | `warehouse_map.warehouse_map` | 6 | Approved bounded reads; runtime safety checks apply. |

### Creation and hub exceptions

`inventory.add_receipt`, `procurement.new_order_request` and Healthcare's `auto_allocation.hub` are represented in the installed inventory even though the initial creation/working screen itself is not a persistent page snapshot. Their approved associated reads remain registered. Direct Inventory Entry has its item/supplier lookup policies; Create PO retains supplier/item and related authorized reads; Auto Allocation retains its options, committed demand, saved plans, stock/batch and applicable detail/report-data APIs. These associations do not trigger automatic loading on entry.

Applicable self-service, history and auxiliary read endpoints can exist outside an assignable navigation row. They are audited in the same explicit endpoint registry and retain their original authorization. The coverage tables do not grant those endpoints access through an unrelated submodule.
