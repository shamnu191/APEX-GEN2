# Latest Procurement UI + Cancellation History Refinement — 2026-09-08

Current Alembic head: `20260908_0016`.

This refinement keeps the existing centralized PostgreSQL Procurement architecture and preserves all PO/PCR/PCA/Dispatch/Shipment/Warehouse Receipt/Inventory history. It simplifies both Procurement list views to seven columns, stores a stable `supplier_name_snapshot` on the PO, and renders PCR requester requests and PCA Procurement actions as separate immutable history cards. The Cancellation header displays only the summed approved cancelled quantity; actors and quantities are shown only on their own PCR/PCA event. Requester PCR review options are now **Approve**, **Approve Partial**, and **Cannot Cancel**; Approve Partial must be strictly less than the requested quantity.


## Latest Phase 4 cancellation visibility fix (2026-09-08)

Procurement and requester cancellation displays now use the same centralized PCR/PCA history. Procurement-initiated PCA actions (`cancellation_request_id = NULL`) are visible in Purchase Orders and My Orders Status with quantity, source, remarks, actor and date/time. Purchase Orders/My Orders cancellation filters are DB-side and use the same derived state (`No Cancellation`, `Cancellation Requested`, `Partially Cancelled`, `Cancelled`, `Cannot Cancel`). No new database column or migration was added; Alembic head remains `20260908_0012`.

See `PHASE4_CANCELLATION_VISIBILITY_FIX_REPORT.md`.

# Company ERP — Final Phase 4 Procurement + Shipment Tracking

Current build: **Phase 1 Foundation + Phase 2 Item Master + Phase 3 Item/Location/Inventory/Stock Activity + final Phase 4 Procurement/Purchase Orders/Cancellation/Dispatch/Shipment tracking**.

This ERP uses **one centralized PostgreSQL database**. Modules are separated in code but share the same SQLAlchemy engine/session, migration history, concurrency-safe reference generator, audit trail, pagination rules, Excel utilities and authentication foundation.

## Current modules

- Login / Admin dashboard
- Central audit/activity history
- Admin → **Stock Activity**
- **Item & Location Master**
  - Items
  - Locations
- **Stock Master**
  - Inventory (existing Phase 3 active-stock module preserved)
  - Upcoming Shipments
- **Procurement**
  - New Order Request / My Orders + Status timeline
  - Purchase Orders
  - Supplier PO email preview/send/retry
  - Partial/full Dispatches
  - Shipment creation and controlled status progression
  - Arrived at Port → warehouse receiving into existing multi-location Inventory

Phase 4 intentionally does **not** add Supplier Master, quotation comparison, payments, invoices, customs, Factory, Production, HR, ASN or Sales.

## Permanent data architecture

- PostgreSQL is the only runtime database; there is no SQLite fallback.
- Internal PK/FK values use PostgreSQL BIGINT identities.
- Human IDs are separate, concurrency-safe references:
  - `ITM-000001`
  - `LOC-000001`
  - `INV-000001`
  - `PO-000001`
  - `DSP-000001`
  - `SHP-000001`
  - `STA-000001`
  - `RCV-000001`
  - `EML-000001`
- Inventory uses `inventory_receipts.item_id -> items.id`; storage uses `inventory_receipt_locations.receipt_id -> inventory_receipts.id` and `inventory_receipt_locations.location_id -> locations.id`.
- Item Name / Location text are not used as relational foreign keys.
- Schema evolution is Alembic-only. Runtime startup never uses `db.create_all()`.
- All operational list pages are PostgreSQL-paginated at **maximum 10 rows per page**.
- Large Item/Location selectors use limited server-side lookup endpoints; master tables are not preloaded into the browser.
- Excel import validation resolves existing masters in batches rather than doing one avoidable DB query per row.

## Migration history

```text
20260907_0001  Phase 1 Foundation
        ↓
20260907_0002  Phase 2 Item Master
        ↓
20260907_0003  Phase 3 Location Master
        ↓
20260907_0004  Phase 3 Inventory Receipts
        ↓
20260907_0005  Multi-Location Inventory
        ↓
20260907_0006  Integer Quantity + Secure Stock Removal
        ↓
20260907_0007  Stock Activity Operational History
        ↓
20260908_0008  Phase 4 Procurement + Dispatch + Shipments (legacy receiving linkage)
        ↓
20260908_0009  Phase 4 Draft/Send + Cancellation History + Simulated PO Delivery
        ↓
20260908_0010  Final Phase 4 Arrived-at-Warehouse Scope
```

The Phase 2 permission-aware Item popup required no schema change because `items.is_active` already existed, so no empty migration was created for it.

## Windows — easiest startup

If this is an upgrade of your existing working ERP, keep your existing `.env` and PostgreSQL database. Copy the new code over the existing project, then double-click:

```text
RUN_ERP.bat
```

The launcher:

1. creates `.venv` on first run if required;
2. installs `requirements.txt` on first run;
3. checks `.env`;
4. runs `flask --app run.py db upgrade`;
5. starts the ERP at `http://127.0.0.1:5000/`.

Do **not** delete the PostgreSQL database when upgrading. Alembic adds the Phase 3 tables while preserving existing users, audit records and Items.

## First-time `.env`

```text
SECRET_KEY=<long-random-secret>
DATABASE_URL=postgresql+psycopg://postgres:<password>@localhost:5432/company_erp
TEST_DATABASE_URL=postgresql+psycopg://postgres:<password>@localhost:5432/company_erp_test
APP_TIMEZONE=Asia/Riyadh
DB_POOL_SIZE=10
DB_MAX_OVERFLOW=20
DB_POOL_TIMEOUT=30
DB_POOL_RECYCLE=1800
DB_POOL_PRE_PING=true

# Supplier PO SMTP delivery. Send PO attaches the official server-generated Purchase Order PDF automatically.
MAIL_SERVER=smtp.example.com
MAIL_PORT=587
MAIL_USERNAME=
MAIL_PASSWORD=
MAIL_USE_TLS=true
MAIL_DEFAULT_SENDER=procurement@example.com
MAIL_TIMEOUT=20
```

Generate a secret:

```bat
.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

## Initial Admin account

Only if you do not already have an Admin:

```bat
.venv\Scripts\activate
flask --app run.py create-admin
```

The bootstrap CLI requires a password of at least 10 characters. Credentials are not hardcoded in source.

## Item & Location Master

### Items tab

The working Phase 2 Item Master is preserved: Add Item, Excel upload/template/export, DB-side search, 10-row pagination, `ITM-xxxxxx`, Active/Inactive, permission-aware View/View-Edit modal, explicit Enable Edit and centralized audit.

### Locations tab

Current business fields:

```text
Main Location *
Rack *
```

Rules:

- Main Location can repeat.
- Rack is normalized to uppercase and is globally unique.
- New Locations default Active.
- Inactive Locations remain stored for historical relationships.
- `LOC-xxxxxx` is user-facing; `locations.id` is the relational BIGINT key.
- Excel headers are exactly `Main Location`, `Rack`.

## Inventory

Current receipt fields:

```text
Item Code *           searchable from Active Items
Item Name             auto-filled/read-only
Batch *
Received Quantity *   PostgreSQL BIGINT, whole number > 0
MFG Date *            past date in Asia/Riyadh
EXP Date *            future date in Asia/Riyadh
Storage Allocations   one or more Active Locations; whole-number quantities
```

The server trusts numeric `item_id` and allocation `location_id` values, then derives Item/Location display data from PostgreSQL. It never trusts a typed Item Name from the browser. The sum of allocation quantities must exactly equal Received Quantity.

Inventory Excel headers are exactly:

```text
Inventory Group
Item Code
Batch
Received Quantity
MFG Date
EXP Date
Main Location
Rack
Location Quantity
```

Unknown or inactive Items/Locations are validation errors; imports never create new masters silently.

## Permissions

The current application still has Admin accounts only, so active Admins receive View + Edit by default through the centralized resolver in `app/core/security.py`.

Every Phase 3 module is compatible with a later permission service:

- View only: list/details allowed, edits blocked server-side.
- Edit: implies View, shows `View / Edit`, and requires explicit **Enable Edit** inside the popup.
- Manually calling an edit endpoint without Edit permission is rejected server-side.

## Phase 3 Secure Change Controls (2026-09-07)

Migration `20260907_0006` adds the secure-control foundation.

- Inventory Received Quantity and Location Allocation Quantity are PostgreSQL `BIGINT` whole numbers only. Decimal values are rejected; the migration aborts if historical fractional quantities exist and never rounds them silently.
- Quantity fields use deliberate manual text entry with numeric keyboard hints; mouse-wheel input changes are disabled without blocking normal page scrolling.
- Item, Location and Inventory edits require a non-blank **Reason for Edit** whenever an actual change exists. The reason is stored in centralized audit metadata with the old/new change set.
- **Remove Stock**, **Remove Item**, and **Remove Location** require a removal reason plus the currently logged-in user's own password. Passwords are verified against the existing secure password hash and are never stored or audited.
- Remove Item/Location is logical: the master record remains in PostgreSQL and becomes inactive, preserving historical foreign-key resolution.
- Remove Stock creates `inventory_stock_removals` with `SRM-xxxxxx`, preserves the original `INV-xxxxxx` receipt and rack allocations, and makes available stock zero. A row lock plus a unique receipt constraint prevents double-removal.
- Current Edit permission authorizes protected removal. The payload exposes a separate `can_remove` capability so a future dedicated removal permission can be introduced without redesigning these modules.

### Important migration safety

Before converting existing `NUMERIC(18,4)` quantities to `BIGINT`, migration `0006` checks for fractional values. If any exist, startup stops with a clear migration error. Resolve those historical fractional records explicitly, then rerun `RUN_ERP.bat`; do not round them silently.

## Verification on your PostgreSQL PC

After `RUN_ERP.bat` successfully applies migrations:

```bat
.venv\Scripts\activate
flask --app run.py db current
python verify_phase4.py
```

For the complete PostgreSQL test suite, configure a separate disposable `TEST_DATABASE_URL` and run:

```bat
pytest -q
```

The test fixture intentionally refuses to use SQLite and rebuilds the **test** schema from Alembic migrations. Never point `TEST_DATABASE_URL` at production or valuable data.

Dependency-free/source verification:

```bat
python offline_verify.py
```

## Future expansion

Add future Item, Location or Inventory columns through **new Alembic migrations**. Existing IDs and records remain intact. Future transaction modules should continue referencing master rows through numeric IDs and should normally allow only Active master records for new selections while preserving historical resolution of inactive records.

## Phase 3 Inventory Multi-Location Enhancement (2026-09-07)

This build adds migration `20260907_0005` and preserves all earlier migrations.

Key changes:

- fixes the Inventory Location submission path by posting numeric PostgreSQL Location IDs in explicit allocation rows
- one `inventory_receipts` parent can now have many `inventory_receipt_locations` child rows
- existing single-location receipts are migrated into one child allocation with the same quantity
- `UNIQUE(receipt_id, location_id)` prevents duplicate racks inside one receipt
- every allocation quantity must be positive and the exact allocation sum must equal `received_qty`
- MFG must be before the current Asia/Riyadh business date
- EXP must be after the current Asia/Riyadh business date
- Inventory View/Edit popup shows and edits all storage allocations
- Excel import groups rows by `Inventory Group`; the active Stock Report now aggregates by Item + Batch + MFG + EXP and combines all Locations in the last column

After applying the patch, start normally with `RUN_ERP.bat`; it runs `flask --app run.py db upgrade` automatically.

## Critical Inventory Item Binding Fix (2026-09-07)

The Add Inventory page previously rendered `item_id` twice because `form.hidden_tag()` included the `HiddenField` and the template rendered `form.item_id(...)` again for the searchable selector. This could submit an empty `item_id` before the selected numeric ID and cause the false **Item Code is required** error.

This build renders only `form.csrf_token` plus one authoritative `item_id` field. Item Code remains a searchable display label; the submitted/stored relationship remains `items.id`. A safe route-level compatibility guard also allows one already-open stale page with the old `item_id= & item_id=<PK>` payload to save correctly.

No new migration is required for this fix. Multi-location Inventory, Riyadh date rules, View/Edit, Excel and existing PostgreSQL data remain unchanged.

See `INVENTORY_ITEM_BINDING_FIX_REPORT.md` for the root-cause analysis and verification details.


## Phase 3 Active Inventory + Stock Activity Fix (2026-09-07)

Migration `20260907_0007` adds the centralized `stock_activities` operational-history table. It does **not** replace the global `audit_events` table; Inventory edits/removals create both records in one transaction.

### HTTP 500 root cause and fix

Inventory update change metadata previously placed Python `date` objects directly into the JSONB audit payload. Valid MFG/EXP edits therefore reached JSON serialization and could fail with `TypeError: Object of type date is not JSON serializable`, rolling back the update and surfacing as HTTP 500. The update service now converts only history metadata to JSON-safe ISO strings before persisting Stock Activity/audit data. The Inventory business columns remain PostgreSQL `DATE`.

### Active Inventory

- Normal Inventory is current active stock only.
- Fully removed receipts are excluded in PostgreSQL using the indexed removal relationship; they are not filtered in Python/browser memory.
- Historical `INV-xxxxxx`, Item, Batch, dates and allocations remain stored and can be inspected through Stock Activity.
- Received Quantity remains editable for authorized users; all allocation quantities must still sum exactly to the new quantity.

### Admin → Stock Activity

- Human activity IDs use `STA-000001` through the centralized concurrency-safe reference service.
- Tracks Inventory updates and full stock removals with reason, actor, timestamp, old/new quantity and structured changed-field metadata.
- MFG/EXP edits, quantity edits, Item/Batch changes and allocation changes are captured.
- Search/filter/pagination execute in PostgreSQL; maximum 10 activities/page.
- Migration `0007` backfills existing Inventory edit audit events and existing stock removals so prior Phase 3 history is not lost from the new page.

### Stock Report Excel

The normal Inventory Excel export is now a current-stock report with columns:

```text
Item Code
NUPCO Code
Item Name
Batch
MFG Date
EXP Date
Total Quantity
Locations
```

PostgreSQL performs a two-stage aggregation: first by Item/Batch/date/Location, then by Item/Batch/date. The final `Locations` cell combines each storage Location and its quantity. Fully removed stock is excluded from both Total Quantity and Locations. Active search terms are respected and the export is not limited to the visible 10-row page.


## Phase 4 — Procurement + Purchase Orders + Upcoming Shipments (final scope, 2026-09-08)

### PO is the workflow root

Every Phase 4 downstream record stores numeric `purchase_order_id` and displays the same permanent human PO reference. Child transactions still receive their own IDs (`DSP-...`, `SHP-...`, `STA-...`, `EML-...`, `PCR-...`, `PCA-...`). Human-readable IDs are display/business references; BIGINT IDs remain the relational keys.

### Purchase Orders and requester

Purchase Orders show **Requested By** from the numeric `requester_id → users.id` relationship. New PO creation lives behind the compact `+ New Purchase Order` action on the Purchase Orders page. The requester-facing navigation is **My Orders** and remains read-only apart from submitting cancellation requests for the requester's own PO.

Item Code uses the existing server-side searchable Item lookup. The browser displays Item Code while submitting `items.id`; Item Name, Manufacturer and supplier Email are derived read-only values.

### Draft PO and deliberate Send

Creating a Purchase Order and sending it are separate business actions:

```text
Create PO → Draft / Not Sent → reopen later → Preview PO → Send PO → Open / Sent
```

The **Send PO** action uses the configured SMTP transport and automatically attaches the official server-generated PO PDF. The PO is marked `SENT` only after SMTP reports success. Failed delivery keeps the same PO ID, records the failed attempt, and allows Retry Send. Draft/Not Sent POs are rejected by the backend if a Dispatch is attempted.

### Cancellation history and effective quantity

Cancellation never overwrites the original ordered quantity. History is relational:

- `purchase_order_cancellation_requests` → requester requests (`PCR-...`)
- `purchase_order_cancellation_actions` → Procurement decisions/direct actions (`PCA-...`)

The single source of truth is:

```text
Effective Qty = Original Ordered Qty - Approved Cancelled Qty
Remaining to Dispatch = Effective Qty - Dispatched Qty
Cancellable Qty = Remaining to Dispatch
```

Requester cancellation is limited to the undispatched balance and creates only a pending request. Procurement may approve the remaining request, partially approve it, return it as Cannot Cancel, or initiate an authorized cancellation directly. Requester reason and Procurement remarks are stored separately and remain visible in requester Status. Approval and Dispatch both lock/recalculate the PO inside PostgreSQL transactions.

### Dispatches and dedicated Dispatch popup

A PO may have multiple Dispatches. Each Dispatch gets its own `DSP-...`, one linked `SHP-...`, its own card, and its own dedicated **View / Update** popup. Dispatch Qty, Transport Mode, Dispatch Date and ETA are editable only for authorized users after Enable Edit and with a mandatory reason.

The Add Dispatch form shows a live counter:

```text
Original Qty
Cancelled Qty
Effective Qty
Already Dispatched
Remaining to Dispatch
Remaining After Dispatch
```

The counter is UX only; the backend recalculates authoritative quantities under a PostgreSQL row lock.

### Final Phase 4 Shipment lifecycle

Phase 4 ends at physical warehouse arrival:

```text
Dispatched → In Transit → Arrived at Port → Arrived at Warehouse
```

There is **no** `Received into Inventory` Shipment status in final Phase 4. There is no active `Transfer to Warehouse` status either. The UI shows only the next logical status action and uses a four-step horizontal timeline for each Dispatch/Shipment.

Every status update creates a new `STA-...` activity, requires a reason, preserves the PO root, and writes centralized audit history.

### Planned vs actual dates

- **Dispatch Date** = actual dispatch date.
- **ETA** = planned arrival date and may be today or future, but must satisfy `ETA >= Dispatch Date`.
- **Actual Port Arrival Date** = actual event date, must be `>= Dispatch Date` and `<= current Asia/Riyadh business date`.
- **Actual Warehouse Arrival Date** = actual event date, must be `>= Actual Port Arrival Date` and `<= current Asia/Riyadh business date`.

Actual event chronology remains:

```text
Dispatch Date <= Actual Port Arrival <= Actual Warehouse Arrival
```

### Warehouse Receiving is not Phase 4

When a Shipment reaches **Arrived at Warehouse**, the UI shows:

```text
Next Process: Awaiting Warehouse Receiving
```

Phase 4 does **not** create Inventory, ask for Batch/MFG/EXP, allocate racks, or create a warehouse receipt. Warehouse Receiving is intentionally reserved for a future phase.

Migration `20260908_0010` preserves historical warehouse-receipt/Inventory records created by older Phase 4 builds while removing receiving from the active workflow. Legacy Shipment statuses are normalized to `ARRIVED_AT_WAREHOUSE`; no historical rows are deleted.

### Requester Status

Requester Status displays Original, Cancelled, Effective, Dispatched and Remaining quantities, cancellation request/decision history, and every Dispatch independently. Each Dispatch shows Qty, Mode, Dispatch Date, ETA, actual Port/Warehouse dates when completed, and its own four-step horizontal timeline. Requesters cannot update Dispatch/Shipment data unless separately authorized.

### Popup UX rule

- successful top-level popup action → commit, close completed popup, refresh affected data, show success notification;
- successful nested Dispatch edit/status action → close the Dispatch child popup, refresh the underlying PO popup, keep the PO popup open where practical;
- validation/server failure → rollback/no change, keep the current popup open, preserve entered values, and show a precise inline error.

### Phase 4 reports and scale rules

Purchase Orders Excel includes PO ID, Requested By, Item Code, NUPCO Code, Item Name, Original Ordered Qty, Cancelled Qty, Effective Qty, Dispatched Qty, Remaining Qty, PO Status, Email Status and cancellation summary fields. Upcoming Shipments Excel includes PO ID, Dispatch ID, Shipment ID, Item, Dispatch Qty, Mode, Dispatch Date, ETA, Actual Port Arrival, Actual Warehouse Arrival and Current Status.

Purchase Orders, My Orders and Upcoming Shipments retain maximum **10-row** PostgreSQL-side pagination and DB-side search/filtering.

### Phase 4 verification

After upgrading on the PostgreSQL PC:

```bat
.venv\Scripts\activate
flask --app run.py db current
python verify_phase4.py
pytest -q
```

Expected Alembic revision:

```text
20260908_0010
```

The pytest suite requires a separate disposable `TEST_DATABASE_URL` and deliberately refuses SQLite fallback.


---

## Phase 4 correction — future milestone dates + confirmation-only status progression

Current migration head: `20260909_0022`.

Shipment milestone testing now allows future Port Arrival and Warehouse Arrival dates as long as chronology remains valid:

```text
Dispatch Date <= Port Arrival Date <= Warehouse Arrival Date
ETA >= Dispatch Date
```

Normal Shipment status progression no longer asks for a reason. It uses a confirmation popup and still creates the `STA-...` activity plus centralized audit entry. Port/Warehouse transitions require the corresponding milestone date. Stored-data edits still require `Reason for Edit`, and cancellation/removal reasons remain mandatory.

Migration `0011` changes only `shipment_activities.reason` to nullable so normal confirmed status activities can store `NULL`. It does not create another database or rebuild Shipment tables.


## Phase 4 Shipment Status Root-Cause Debug Guard (0012)

The Shipment status transition pipeline now performs post-COMMIT persistence verification and returns the persisted status plus STA activity reference. Migration `20260908_0012` reasserts that normal status activities may store `reason=NULL` and that the canonical four Shipment status values are enforced. If a live transition still fails, the ERP console logs the precise stage (Shipment flush, activity insert, audit insert, commit, or post-commit verification) without logging secrets.

## Phase 4 — PO Details Shipment Status Restore (2026-09-08)

Shipment progression controls are restored directly beside each Dispatch in **Purchase Orders → PO Details**. The Dispatch View / Update popup is again reserved for correcting Dispatch Qty/Mode/Dispatch Date/ETA with Enable Edit + mandatory edit reason. Normal Shipment status progression does not depend on Enable Edit or Save Changes.

The forward-only Phase 4 sequence remains `Dispatched → In Transit → Arrived at Port → Arrived at Warehouse`. Future Port/Warehouse milestone dates are allowed when chronological order is valid. No Warehouse Receiving is implemented. Database head remains `20260908_0012`; no new migration is required for this UI-placement restoration.


## Phase 4 — Shipment Status Responsibility + UI Cleanup

The current operational responsibility is now:

- **Purchase Orders**: PO/Dispatch administration + read-only Shipment progress.
- **Upcoming Shipments**: the only page authorized users use to progress Shipment status.
- **My Orders**: requester tracking only.

Shipment status action controls were removed from Purchase Orders. All views still read the same centralized Shipment record, so changes made in Upcoming Shipments automatically appear in Purchase Orders and My Orders.

The shared horizontal Shipment timeline was cleaned up so the connector line runs only through milestone dots while labels and dates sit below it with dedicated spacing. The current milestone uses a subtle theme-consistent emphasis and smaller screens can scroll the four milestones without label collision.

The Shipment status confirmation popup now uses a centered inner container with responsive margins/padding instead of stretching fields edge-to-edge.

No backend Shipment status route/service/model was rebuilt, and no migration was needed. Current Alembic head remains `20260908_0012`.

## UI readability polish — 2026-09-08

The current UI-only patch increases shared operational table typography and fixes the collapsed sidebar toggle clipping without changing any ERP business/database behavior. The Alembic head remains `20260908_0012`.

Key UI changes:
- operational table rows use readable ~13–13.5px text instead of legacy 8–11px compression;
- table headers/badges/action buttons are correspondingly readable;
- long descriptive values use compact ellipsis/tooltips while business IDs remain visible;
- dense tables fit desktop widths by reducing padding/min-width pressure rather than shrinking text;
- collapsed sidebar stacks the brand/toggle inside its available width, eliminating the half-visible expand button;
- the single sidebar control now shows `‹` when expanded and `›` when collapsed with accessible labels and the existing subtle hover motion.

---

# Phase 5 — Warehouse Receipt + Inventory Integration

**Current Alembic head: `20260908_0013`.**

Phase 5 adds the controlled warehouse receiving stage after the existing Shipment movement lifecycle:

```text
My Orders
→ Purchase Order
→ Dispatch
→ Shipment
→ Upcoming Shipments
→ Dispatched
→ In Transit
→ Arrived at Port
→ Arrived at Warehouse
→ Warehouse Receipt
→ Inventory
```

Shipment movement remains `ARRIVED_AT_WAREHOUSE` after physical receiving. Warehouse receiving has its own derived state: **Awaiting Receipt / Partially Received / Received**.

## Stock Master

```text
Stock Master
├── Inventory
├── Upcoming Shipments
└── Warehouse Receipt
```

- **Upcoming Shipments** remains the only Shipment-movement status workspace.
- **Warehouse Receipt** is the physical acknowledgement/stock-receiving workspace.
- **Inventory** remains current active stock.
- **Admin → Stock Activity** remains the historical stock-action view.

## Warehouse Receipt rules

Only the same centralized `shipments` rows whose movement status is `ARRIVED_AT_WAREHOUSE` appear in the receiving queue. The page uses PostgreSQL-side search/status filters and maximum 10-row DB pagination.

Every physical receipt creates a new concurrency-safe `RCV-xxxxxx` reference. Partial receiving is supported, so one Shipment may have multiple RCV records. Receiving status is never copied into a separate Shipment status column; it is derived from `SUM(warehouse_receipts.received_qty)` versus the Shipment quantity.

The final receipt transaction locks the Shipment and recalculates remaining quantity before writing anything. One atomic transaction creates/links:

```text
PO (BIGINT root)
→ Dispatch
→ Shipment
→ RCV Warehouse Receipt
→ INV Inventory Receipt
→ Inventory Location Allocations
→ STA Stock Activity
→ Centralized Audit
```

Any validation/integrity failure rolls the entire transaction back. Two users therefore cannot both consume the same remaining Shipment quantity.

## Receiving data

Warehouse user enters only the physical receiving data:

- whole-number Received Quantity;
- Batch;
- MFG Date;
- EXP Date;
- one or more active Locations/Racks with exact quantity allocation.

The Item is never re-selected. It is derived from the Shipment's numeric `item_id`. Location search is a server-side limited lookup protected by `warehouse_receipt.edit`, so Warehouse Receipt users do not need unrelated Inventory edit permission.

Existing Inventory date/location validation is reused. Allocation quantities must be positive whole numbers, unique per Location within the receipt, and sum exactly to Received Quantity.

## Inventory traceability

Procurement-origin Inventory keeps numeric links to:

- `purchase_order_id`
- `dispatch_id`
- `shipment_id`
- `warehouse_receipt_id`

The Inventory list/report shows the original company **PO Number**. Inventory View shows PO, Dispatch, Shipment and Warehouse Receipt references. Existing manual Inventory remains valid with no PO/RCV linkage.

The active stock Excel report groups Procurement-origin stock by PO + Item + Batch + MFG + EXP before aggregating Locations, so identical batches from different POs are not merged into one traceability row.

Warehouse-created Inventory is read-only in the normal Inventory correction popup to prevent a later independent edit from diverging from the physical Warehouse Receipt. A dedicated stock-affecting Warehouse Receipt correction workflow can be added later if required.

## Stock Activity traceability

Phase 5 Stock Activity retains numeric links for PO, Dispatch, Shipment and Warehouse Receipt and shows their human references in Admin → Stock Activity. Normal Warehouse Receipt creates a `RECEIVED` Stock Activity with its own `STA-xxxxxx` reference.

## Phase 5 migration

Migration `20260908_0013` preserves the existing Phase 1–4 `warehouse_receipts` table and activates/extends it rather than building a duplicate receiving database. It adds reverse numeric traceability from Inventory and Stock Activity and purposeful indexes. Previous migrations are not rewritten.

## Verification on the PostgreSQL PC

```bat
.venv\Scripts\activate
flask --app run.py db current
python verify_phase5.py
pytest -q
```

Expected revision:

```text
20260908_0013
```

`pytest` requires a separate disposable PostgreSQL `TEST_DATABASE_URL`; the suite deliberately refuses SQLite fallback.

## Phase 5.1 Warehouse Receiving Damage Upgrade

- Alembic head: `20260908_0014`.
- Warehouse Receipt now separates Good/Accepted quantity from Damage quantity while preserving `warehouse_receipts.received_qty` as total accounted quantity for backward compatibility.
- Effective PO quantity and Shipment remaining quantity are both recalculated under PostgreSQL row locks before commit.
- Damage creates an automatic `DMG-xxxxxx` relational report linked to PO / Dispatch / Shipment / RCV / Item.
- Only Good quantity creates active Inventory and Location allocations.
- Damage Reports is a separate read-only Stock Master page with DB-side search, 10-row pagination and Excel export.
- Existing Phase 5 receipts are migrated as fully accepted; no current Inventory is changed.


## Procurement Supplier Review upgrade (20260909_0018)

PO Send now means **Waiting for Supplier Review**, not supplier confirmation. Procurement records an auditable `SPR-xxxxxx` response with Supplier Approved Qty, Supplier Reference and ETD. Dispatch and Cancellation remain hidden and server-blocked until Approved Qty is positive; downstream quantities then use Supplier Approved Qty as their base. Supplier shortfall is separate from PCR/PCA cancellation. Historical POs that already contain downstream activity remain operational for backward compatibility.

## 2026-09-09 — Global Quantity Overage Counter / Warehouse Receipt UI Cleanup
- Warehouse Receipt no longer displays Effective / Original / Cancelled PO quantity; Shipment quantity remains the receiving basis.
- Editable quantity workflows now show actual negative Remaining values in red instead of clamping to zero.
- Shared frontend counter styling/helper is used across Warehouse Receipt/Allocation, Transfer Out/Return, Dispatch, Supplier Review and cancellation inputs.
- Backend PostgreSQL validation is unchanged and remains authoritative.
- No schema change; Alembic head remains `20260909_0023`.
