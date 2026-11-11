# APEX GEN2 0153 implementation and local verification

Date: 8 November 2026. Baseline: complete APEX GEN2 0152 application.

This release implements the uploaded **Dual PostgreSQL Database Setup + Workspace Data Isolation + Existing Factory Data Transition** brief. It combines the existing independently implemented Healthcare and Life workspaces into one application entry point. It does not recopy modules or redesign ERP pages.

## Delivered architecture

| Area | Implementation |
| --- | --- |
| Application | Root `run.py` exports one `run:app` WSGI application. Healthcare is mounted at `/`; Life at `/life`. One local launcher, virtual environment, port and deployment component. |
| Independent source | `SIERRA_HEALTHCARE/app` and `SIERRA_LIFE/app` remain separate business implementations. Each has its own Python module namespace, SQLAlchemy extension, model metadata, engine and scoped session. Editing a Healthcare business module does not edit the Life implementation, or vice versa. |
| Healthcare database | Only `DATABASE_URL`. The existing DigitalOcean value for `defaultdb` remains the intended connection. |
| Life database | Only `SIERRA_LIFE_DATABASE_URL`. The existing DigitalOcean value for `apex_sierra_life` remains the intended connection. There is no Healthcare fallback. |
| Concurrency | The URL mount selects an immutable server-owned component, followed by authentication and permission checks. A query/form workspace name cannot switch its engine. |
| Login and Admin | Existing Healthcare identity remains authoritative. Life receives verified identity references and independent effective permissions. Life Admin routes remain blocked. No passwords or OAuth refresh tokens are transferred into Life. |
| Integration | Existing authenticated, signed envelopes and durable PostgreSQL outbox/inbox/mappings remain authoritative. In one process, their transport enters a fresh peer request context instead of making loopback HTTP calls to another worker/port. Public integration URLs are blocked. |
| Pooling | Default per-worker pools: two persistent connections plus one overflow for each database. One worker therefore permits at most six pooled database connections. Gunicorn starts with one worker and four threads; additional workers multiply pool limits. |
| Browser isolation | Workspace and authenticated-identity prefixes separate local/session drafts and preferences. Existing workspace handoff/animation state stays shared intentionally. Life URL handling keeps business links and requests under `/life`. |
| Storage | Independent product-image directories with explicit overrides. Existing Healthcare `PRODUCT_IMAGE_STORAGE_DIR` is still accepted. No uploaded files or business stock are copied automatically. |
| Failure handling | Missing/incompatible workspace schema stops that workspace. Life connection errors return a recoverable error/Retry without routing to Healthcare. Startup does not apply migrations or transfer Factory history. |

The two Flask components are internal parts of ONE deployment. They are not two separately launched ERP servers. Shared infrastructure is under `apex_runtime/`; business implementations stay separate.

## Active source changes

| Files/components | Change |
| --- | --- |
| Root `run.py`, `apex_runtime/application.py` | Single combined WSGI entry, immutable mounting, authenticated in-process integration boundary and public integration protection. |
| `apex_runtime/configuration.py`, each `app/core/config.py` | Exact existing database variable names; no child-folder dotenv loading; independent secrets/cookies and bounded pools. |
| `apex_runtime/database.py`, `tools/database.py`, `apex_runtime/legacy.py` | Explicit database checks, lineage checks, reviewed migration preview/apply/verify, target validation and migration lock. Historical import aliases exist only in the selected migration CLI process. |
| `apex_runtime/readiness.py`, each `app/core/module_loading.py` | Per-workspace migration readiness and sanitized recoverable database errors. |
| Each `app/federation/transport.py`, `app/federation/sso.py`, `app/independent/http.py` | Same-application authentication/transport, correct `/life` mount and full Life cutover gate. |
| `apex_runtime/transition.py`, `transition_support.py`, root `tools/factory_transition.py` | Reviewed format-3 Factory transition, separate component sessions, source fingerprints/locks, reconciliation, historical archive and explicit cutover. |
| Each `app/templates/layouts/base.html`, `app/static/js/workspace_storage.js`; affected existing JS storage calls | One helper include and scoped browser storage. No page-layout/CSS redesign. Life context/fallback URLs stay inside Life. |
| `launch_apex.py`, root BAT files, `Procfile`, `gunicorn.conf.py`, `Dockerfile` | One root setup/start procedure, single production WSGI command, no automatic migration/deployment/cutover hooks. Old child launchers forward to the root. |
| Existing Python modules/tools/tests | Absolute imports are namespaced to their owning application. Business services, calculations, validations, exports and PDF logic are otherwise unchanged. |

## Migrations and existing databases

- Healthcare retains head `20261107_0151_federation` and its full revision history.
- Life retains its separate `alembic_version_life` lineage at `life_0009_central_scope`.
- This binding/transport release needs no new schema revision when both existing databases are already at those heads.
- All migration files in both source folders are preserved byte-for-byte; `MIGRATION_FILES_SHA256.json` records their hashes.
- The tool checks actual database/user/server identity, stored workspace identity, lineage, pending revisions and required columns. It rejects the opposite workspace, an unknown lineage, an untagged nonempty Life database, stale review, incorrect digest and incorrect expected database name.
- Apply takes a database advisory lock and rechecks the target. Remote writes require the explicit `--allow-remote` flag as well as a reviewed digest and expected database name. No remote operation was performed for this release.
- No reset, stamp, copied Healthcare `alembic_version`, automatic `create_all`, or rewritten applied revision was introduced.

Use `START_HERE_0153.md` for the exact commands. Do not use an ambiguous root `flask db upgrade` command to select between databases.

## Factory history transition

The explicit workflow is audit → plan → validate → confirmed apply → reconciliation → cutover. A new signed format-3 review includes database instance identities, order/component fingerprints, mappings, original Factory grants/scopes, receipt acknowledgements and relevant history.

Already-mapped live orders are not overwritten by a historical import. Existing verified cutover markers are preserved. Repeated verification does not overwrite subsequent Healthcare Admin permission decisions.

For unmapped reviewed orders, the transition retains original Healthcare references and maps each local BIGINT identity explicitly. It verifies relationships, confirmation quantities/ETA, requester decisions, separate Ready references/dates/quantities, dispatch identities, batch/MFG/EXP details and physical receipt acknowledgements. Source records remain in Healthcare. Healthcare inventory, bookings, holds and unrelated operational records are not imported into Life.

Factory-related audit/notification records and reliably linked task/assignment/message threads are preserved as read-only snapshots in Life Audit History with source identity and checksum. Their original actionable records remain in Healthcare. Generic tasks without a reliable Factory link are not inferred or copied. A separate reviewed task-ownership migration would be required to make those old generic tasks Life-owned actionable tasks.

The historical transition has explicit size bounds of 10,000 orders and 20,000 records per communication-history table. Larger histories stop with an instruction to use a separately reviewed staged transition; they are not silently truncated.

## Tests actually performed

All database tests used disposable local PostgreSQL 17 databases with synthetic records. No production database, production dump, user business database, DigitalOcean console, GitHub deployment or cloud secret was accessed.

| Check | Actual result |
| --- | --- |
| Fresh Healthcare migrations | Passed the complete retained chain to `20261107_0151_federation` using explicit preview/apply/verify and the final migration lock. |
| Fresh Life migrations | Passed the complete independent chain to `life_0009_central_scope` on a separate empty local database. |
| Schema constraints | Healthcare: 519 validated foreign keys. Life: 528 validated foreign keys. Zero unvalidated FK/check constraints in either test database. Required-column/head checks passed. |
| Independent records | Created distinct warehouse records through each owning session; each existed only in its database. Healthcare stock did not appear in Life inventory exports. |
| Concurrent isolation | Twelve concurrent authenticated requests selected the correct actual database. Life did not switch to Healthcare when a Healthcare selector was submitted. Direct cross-target ORM connection access was rejected. |
| Shared identity/permissions | One login reached both workspaces. Healthcare Admin granted Life Factory permissions through the real permission form. Non-Admin administration and an ungranted Life Inventory route were denied. Life Admin URLs and public integration APIs were blocked. |
| PO placement and retry | Actual Healthcare PO placement produced one mapped Life Factory order. Simulated lost acknowledgement and retry did not duplicate the order. |
| Factory exact confirmation | Authorized non-Admin Factory user accepted the request and confirmed 100 units with ETA; Healthcare received the result. |
| Quantity deviations | Both 80/100 and 120/100 confirmations required the original requester. Admin approval was denied. The lower-quantity flow retained its shortfall, and a later revision to 100 closed it. |
| Ready and batch dispatch | Two Ready records, 40 and 60 units, retained separate references. Dispatch retained batch quantities and dates. Lost-acknowledgement retry did not duplicate dispatch. |
| Physical receipt | Factory dispatch added no Healthcare stock. Authorized Healthcare physical receipt subsequently posted 100 units; Life received the receipt acknowledgement. |
| Life outage | A real failed Life connection returned 503/Retry. Healthcare login remained usable; no fallback database was used. |
| Historical cutover | A new disposable clone contained 7 eligible POs, confirmations, quantity decisions, Ready records, dispatches and receipt history. Transition and repeated verification passed. All 155 fingerprinted source operational tables, containing 348 rows in the final fixture, were unchanged. |
| Historical communications | Preserved 53 archive snapshots: 49 audit events, one notification, one linked task, one assignment and one reply. The unrelated generic task was not copied. Source history remained intact. |
| Transition safety | A real source modification after preview invalidated the plan. Repeat verification created no duplicate imported business records. A subsequent plan contained no missing orders. No stock or password hashes were copied. |
| Excel files | Ten real endpoints across both workspaces produced parsable XLSX files: inventory summary, item analysis, movements, active-stock export and upload template. |
| PDFs | Actual Healthcare PO PDF and Life Factory purchase-order document routes returned valid PDF documents. |
| Browser route audit | Chromium opened all 89 registered submodule links discovered from the rendered Module Hubs: 47 Healthcare and 42 Life. All returned usable HTML with HTTP 200; no JavaScript errors or HTTP 5xx errors occurred in that pass. |
| Browser interactions | Real CSRF-protected form login; both original switch confirmation dialogs and animations; distinct browser storage; no Life Admin menu; populated Factory detail; Healthcare permission form; separate non-Admin Factory login, queues and detail. |
| Browser sizes/themes | Captured existing Item Analysis at 1366, 1440, 1600, 1920 and 820 pixels, light and dark. Visually inspected representative desktop/light, desktop/dark, narrow/light and populated Factory-detail captures. No CSS redesign was applied. |
| Server entry | Started the actual root Gunicorn `run:app` entry locally, one port; health endpoint, Healthcare login and Life central-auth redirect passed. Packaged fresh-fixture bootstrap and initial cutover also passed. |
| Syntax/source preservation | Parsed 2,174 Python files; checked 57 changed JS files with Node syntax checking; no errors. Each workspace's 318 business Python files match 0152 after reversing only the namespace substitutions. Each workspace's 66 CSS files, six workspace animation/media files and six branding files are byte-identical. |

The registry browser pass completed its 89 module visits before a later test selector encountered a hidden legacy heading. The selector was corrected and the focused login/switch/responsive/detail/non-Admin pass then completed successfully. This was a test-selector issue, not an application route failure.

Observed Chromium `goto` through `networkidle` times for the 120 recorded page visits in that pass: median 647 ms, 95th percentile 1,179 ms, maximum 4,322 ms. These include browser readiness/network-idle waiting on synthetic local data; they are not production latency, database-query benchmarks or a before/after improvement claim.

Executable verification sources are included under `tests153/`. Their runtime data, credentials, screenshots, logs and disposable databases are excluded from the ZIP.

## Verification limits and operational handoff

- The actual DigitalOcean databases `defaultdb` and `apex_sierra_life` were not connected to or inspected. Their current schemas/history/cutover must pass the provided read-only checks before any separately authorized cloud migration.
- Native Windows BAT execution and a Docker image build were not performed in this Linux environment. The Python launcher source and the actual Gunicorn entry were checked; the complete Windows procedure is documented.
- Microsoft 365/OAuth sign-in with a real tenant, live SMTP/email delivery and cloud TLS/ingress were not exercised. Their business implementations/configuration fields are retained.
- The browser registry audit is a page-load test, not a claim that every form, report, import variant, PDF type, approval branch, FEFO scenario or stock workflow was exercised. In particular, Excel upload application and the full historical regression suites were not rerun. Their business source is preserved; representative exports/templates/PDFs and the cross-company transaction path were tested.
- No production-volume benchmark or proof of all possible N+1 patterns was performed. Existing server-side pagination/filtering/query services were retained; pool bounds and concurrent isolation were tested.
- Browser-local old unscoped drafts are not automatically adopted into either new workspace scope. Server-stored customization records remain intact.
- This release is a complete source application, not a production cutover. Keep the existing databases, use one root `.env`, perform explicit checks, and follow the reviewed transition only when the configured pair requires it.

## Actual browser route inventory

The following routes were opened through Chromium with an authenticated Admin. A check means page-load verification only unless a stronger interaction test is listed above. The Life column refers to the same path with `/life` prepended.

| Route | Healthcare | Life |
| --- | --- | --- |
| `/admin/#activity` | HTTP 200 | Not a Life registry entry |
| `/admin/modify-modules` | HTTP 200 | Not a Life registry entry |
| `/admin/stock-activity` | HTTP 200 | Not a Life registry entry |
| `/admin/users` | HTTP 200 | Not a Life registry entry |
| `/admin/workspace-access/integration` | HTTP 200 | Not a Life registry entry |
| `/admin/workspace-access/permissions` | HTTP 200 | Not a Life registry entry |
| `/damage-reports/` | HTTP 200 | HTTP 200 |
| `/delivery-requests/` | HTTP 200 | HTTP 200 |
| `/delivery-requests/approval` | HTTP 200 | HTTP 200 |
| `/delivery-requests/operations/status` | HTTP 200 | HTTP 200 |
| `/factory/confirmed-orders` | Not a Healthcare registry entry | HTTP 200 |
| `/factory/order-requests` | Not a Healthcare registry entry | HTTP 200 |
| `/inventory/` | HTTP 200 | HTTP 200 |
| `/inventory/add` | HTTP 200 | HTTP 200 |
| `/inventory/item-analysis` | HTTP 200 | HTTP 200 |
| `/inventory/movements` | HTTP 200 | HTTP 200 |
| `/inventory/pending-allocation` | HTTP 200 | HTTP 200 |
| `/inventory/summary` | HTTP 200 | HTTP 200 |
| `/invoices` | HTTP 200 | HTTP 200 |
| `/invoices/add` | HTTP 200 | HTTP 200 |
| `/invoices/bulk` | HTTP 200 | HTTP 200 |
| `/items/` | HTTP 200 | HTTP 200 |
| `/locations/` | HTTP 200 | HTTP 200 |
| `/master-data/minimum-stock/` | HTTP 200 | HTTP 200 |
| `/masters/hospital-codes/` | HTTP 200 | HTTP 200 |
| `/masters/hospitals/` | HTTP 200 | HTTP 200 |
| `/masters/item-types/` | HTTP 200 | HTTP 200 |
| `/masters/po-types/` | HTTP 200 | HTTP 200 |
| `/masters/suppliers/` | HTTP 200 | HTTP 200 |
| `/masters/warehouses/` | HTTP 200 | HTTP 200 |
| `/notifications/` | HTTP 200 | HTTP 200 |
| `/operations/` | HTTP 200 | HTTP 200 |
| `/operations/booked-qty` | HTTP 200 | HTTP 200 |
| `/procurement/analytics` | HTTP 200 | HTTP 200 |
| `/procurement/my-orders` | HTTP 200 | HTTP 200 |
| `/procurement/new-order-request` | HTTP 200 | HTTP 200 |
| `/procurement/open-orders` | HTTP 200 | HTTP 200 |
| `/procurement/pending-orders` | HTTP 200 | HTTP 200 |
| `/procurement/purchase-orders` | HTTP 200 | HTTP 200 |
| `/procurement/ready-to-ship/` | HTTP 200 | HTTP 200 |
| `/procurement/shortfall-orders` | HTTP 200 | HTTP 200 |
| `/shipments/` | HTTP 200 | HTTP 200 |
| `/shortage-reports/` | HTTP 200 | HTTP 200 |
| `/tasks/` | HTTP 200 | HTTP 200 |
| `/transfer-out/` | HTTP 200 | HTTP 200 |
| `/ui/table-layouts/` | HTTP 200 | Not a Life registry entry |
| `/warehouse-map/` | HTTP 200 | HTTP 200 |
| `/warehouse-receipts/` | HTTP 200 | HTTP 200 |
| `/warehouse/holdings/` | HTTP 200 | HTTP 200 |
