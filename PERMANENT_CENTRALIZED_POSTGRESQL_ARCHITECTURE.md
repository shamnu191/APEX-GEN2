# PERMANENT CENTRALIZED POSTGRESQL DATABASE ARCHITECTURE — MANDATORY / NON-NEGOTIABLE

**THIS IS A PERMANENT REQUIREMENT FOR EVERY APEX GEN2 BUILD, INCLUDING SMALL UI CHANGES AND BUG FIXES.**

## 8.1 One centralized database

APEX GEN2 must continue using **ONE CENTRALIZED POSTGRESQL DATABASE** for the entire ERP.

Required technology:

- Python / Flask.
- PostgreSQL.
- SQLAlchemy.
- psycopg.
- Shared SQLAlchemy engine and session configuration.
- Centralized connection pooling.
- Centralized relational transaction handling.

Strictly prohibit:

- SQLite runtime.
- Separate per-module databases.
- Independent duplicate SQLAlchemy engines.
- Duplicate canonical business master tables.
- Disconnected business records.
- JSON-only or EAV substitutes for genuine relational business data.

## 8.2 BIGINT primary keys and foreign keys

Preserve BIGINT numeric primary keys and BIGINT foreign-key relationships.

Reuse existing canonical entities:

- Users and Sales Profiles.
- Items and Item Types.
- Suppliers.
- Warehouses and Locations.
- Inventory and Batches.
- Purchase Orders and PO Lines.
- Shipments and Dispatches.
- Warehouse Receipts.
- Delivery Requests and Request Lines.
- Warehouse Responses and Revisions.
- Replacement Items and Groups.
- Sales Orders.
- Bookings and Holds.
- Invoices and Invoice Lines.
- Tasks and Task Messages.
- Notifications.
- Audit and Movement History.

Reuse the existing canonical model/table names.

Do not create duplicate models merely to match descriptive terminology.

## 8.3 Business reference generation

Human-readable PO, DRQ, INV, SHP, BK, TSK, ITM, LOC, RCV, TRO, TRR, and other reference numbers must remain separate from numeric relational IDs.

Use BIGINT keys internally.

Generate references through the existing concurrency-safe centralized reference service.

Never use MAX()+1 or COUNT()+1.

## 8.4 Procurement and PO lineage

Preserve canonical Procurement PO relationships:

Purchase Order → Purchase Order Line → Shipment/Dispatch → Warehouse Receipt → Inventory.

Purchase Order → Purchase Order Line → Invoice Header/Line.

Supplier responses must reference the canonical PO and PO-line identities.

Do not duplicate the PO merely because some lines are awaiting supplier responses.

Preserve legitimate Direct Entry transactions without invented PO relationships.

## 8.5 Supplier response versus Shortfall

Maintain separate authoritative concepts:

- Ordered Qty.
- Supplier Responded Qty.
- Shortfall Qty.
- Waiting Supplier Response Qty.
- Line Response Status.
- Header Response Status.

For an answered line:

Shortfall = MAX(Effective Ordered Qty − Supplier Responded Qty, 0).

Waiting for Confirmation = 0.

For an unanswered line:

Shortfall = 0 until an actual supplier response establishes a shortfall.

Waiting for Confirmation = Effective Ordered Qty.

Use authoritative response existence, not merely a nonzero quantity, to distinguish answered and unanswered lines.

Preserve response history, acting user, timestamp, and authorization.

## 8.6 Delivery Request and replacement lineage

Preserve canonical BIGINT relationships between:

- Delivery Request.
- Request Line.
- Original PO/PO Line.
- Original Item.
- Replacement Item.
- Replacement Group.
- Response and Revision.
- Batch.
- Warehouse / Location.
- Booking / Hold.
- Movement History.

Item-by-Item Replacement must remain isolated by original request-line BIGINT identity.

Group Replacement must preserve intentional many-to-many associations.

A proposed alternative without selected stock must not become a false physical commitment.

## 8.7 Atomic transactions and concurrency

All business-changing writes must be atomic.

Required pattern:

Authenticate → Authorize → Validate → Resolve canonical IDs → Lock affected records where appropriate → Recalculate authoritative quantities → Apply changes → Audit → Commit.

On failure, roll back the incomplete transaction.

Prevent:

- Duplicate confirmations.
- Duplicate Shortfall entries.
- Duplicate Warehouse responses.
- Duplicate replacement lines.
- Duplicate approvals.
- Duplicate bookings.
- Duplicate holds.
- Stock double-counting.
- Partial inconsistent saves.
- Orphaned records.
- Concurrent overselling.

Use established PostgreSQL locking, uniqueness, idempotency, and other safeguards.

## 8.8 Canonical Sales Orders quantities

Preserve:

**REMAINING QTY = ORDER QTY − EFFECTIVE INVOICED QTY − ACTIVE BOOKED QTY − ACTIVE ON HOLD QTY**

Rules:

- Exclude cancelled/void/non-effective invoices.
- Use canonical booked and held quantities.
- Do not double-count converted holds.
- Do not subtract deliveries twice.
- Preserve historical imported balances.
- Pending Sales Order approval requests do not contribute effective quantities.

The Stock Availability status update must not alter this formula.

## 8.9 Canonical Inventory Available

Use the existing shared Inventory Available calculation.

Respect:

- Item.
- Warehouse.
- Batch.
- Location.
- Expiry.
- SFDA.
- Flag status.
- Booking.
- Holds.
- Allocation.
- Transfers.
- Established stock eligibility rules.

Do not substitute On Hand for Available Qty.

Do not subtract the same commitment twice.

The Sales Orders Stock Availability column must only display a status. The backend may calculate precise inventory quantities internally as required.

## 8.10 Other canonical quantity services

Preserve separate metrics for:

- Ordered Qty.
- Supplier Responded Qty.
- Shortfall Qty.
- Waiting Supplier Confirmation Qty.
- Dispatched Qty.
- In Transit Qty.
- Arrived Qty.
- Received Qty.
- Invoice Remaining.
- Shipment Remaining.
- Booked Qty.
- Available Qty.
- On Hold Qty.
- Open Requirement.

Do not conflate supplier Shortfall with an unanswered response.

Do not change actual inventory quantities merely because a status is displayed.

## 8.11 Audit and Movement History

Reuse centralized Audit and Activity History.

Preserve:

- Canonical Record ID.
- Acting User ID.
- Timestamp.
- Action.
- Status.
- Relevant previous and new values.
- Remarks.

Preserve ONE centralized Inventory Movement History.

Supplier confirmations, filter operations, alternative suggestions, and Sales Orders stock-status display are not physical inventory movements.

## 8.12 Data integrity

Preserve existing populated business tables, historical records, relational constraints, and indexed associations.

Use normalized relational additions only where genuinely required.

Do not destructively recreate canonical business tables.

Do not use application startup to rebuild populated tables.

Maintain foreign-key, unique, check, and indexing integrity.

## 8.13 Data types and timezone

Use:

- BIGINT IDs/FKs.
- Appropriate exact numeric quantity types.
- NUMERIC/Decimal for money.
- DATE for business dates.
- Appropriate PostgreSQL timestamp types.
- VARCHAR for human-readable business references.

Preserve **Asia/Riyadh** business timezone.

Use correct inclusive date-range semantics and appropriate indexed timestamp boundaries.

## 8.14 Performance and scalability

Design for 20,000, 100,000, and 200,000+ records.

Require:

- PostgreSQL-side pagination.
- PostgreSQL-side sorting.
- PostgreSQL-side searching.
- PostgreSQL-side filtering.
- Efficient grouped aggregates.
- Indexed BIGINT relationships.
- Appropriate composite indexes.
- Bounded server-side searchable dropdowns.
- No N+1 queries.
- No entire master datasets loaded into browser selectors.
- No repeated full-table scanning for every visible row.

Preserve ordinary 10-row pagination where applicable.

Sales Orders use newest-first database pagination across all authorized records;
the main table uses ten rows and Full View uses fifty rows per page, initially
the latest fifty. Older records must remain reachable through pagination and
search/filter queries across the complete authorized scope. Preserve the existing
special latest-50 behavior in Delivery Schedule/Booked Qty workflows.

Responsive horizontal scrolling must not disable backend pagination.

### Shared table viewport behavior (0118 and later)

Wide ERP data tables retain readable column widths and scroll inside their own
containers. While a table is visible, its horizontal scrollbar must be reachable
within the usable viewport; any companion scrollbar stays synchronized with that
table and releases at its end. Tables that fit need no companion scrollbar.

Headings and existing filter rows stay visible below the application header in
the actual page, modal or drawer scroll area, remain aligned during horizontal
scrolling and release at the table's end. Preserve sticky Action columns,
original controls/listeners/focus, selected columns and filter preferences.
Multiple tables manage their own bounds. These presentation behaviors must not
write business records, duplicate controls or cause page-wide horizontal overflow.

## 8.15 Permissions

Enforce both backend/API and database-query authorization.

Preserve:

- Admin.
- Staff.
- Sales Profiles.
- Supervisors.
- Procurement.
- Warehouse.
- Financial-field restrictions.
- Record-level scope.

An additional Sales Profile must not remove authorized Staff PO visibility.

Do not expose unauthorized information through details, selectors, Excel, notifications, or direct URLs.

### Authorized Item lookup and shared selectors (0116 and later)

- Item Master management and permission to select an existing Item for an
  authorized workflow are separate capabilities. Sales-only users and Sales
  Supervisors who may request a Sales PO must be able to search eligible active
  Items without receiving Item Master navigation, creation, editing, deletion,
  classification, NUPCO-maintenance or financial-data access.
- Reuse the one canonical centralized Item Master and its BIGINT identities.
  Do not create Sales-specific, Staff-specific, per-user or per-role Item
  tables, databases, authoritative lists or substitute free-text relationships.
- Read-only lookup authorization follows the calling business workflow and
  current account/profile eligibility. Preserve authorized Staff rights when
  the same user also has a Sales Profile. Unrelated workflow permissions,
  territory rules, stock eligibility and Item Master management restrictions
  remain in effect at their backend endpoints and query boundaries.
- Search by the existing Item Code, NUPCO Code and Item Name with bounded
  PostgreSQL queries. Return only the identifiers and permitted descriptive
  fields needed for selection, preserve leading-zero text, and serialize
  BIGINT identifiers without JavaScript integer rounding. Do not preload the
  entire Item Master or introduce per-result queries.
- Revalidate selected canonical Item identities and eligibility on final
  business submission and approval. A lookup or selection is read-only: it
  creates no Item, Sales PO, stock commitment, Audit write or Inventory
  Movement. Actual business writes retain the existing atomic audit process.
- A Sales PO request derives its Salesperson from the authenticated requester.
  It remains pending until authorized Admin approval creates the effective
  canonical Sales PO lines. Preserve idempotency, requester/Admin
  notifications, central ERP email/CC, current account revalidation and
  Sales-only Excel Upload restrictions.
- Shared searchable dropdowns must remain anchored to the actual triggering
  field. Body-mounted or reused popup nodes must declare their current anchor;
  do not infer an unrelated page control or let two components compete to
  position the same popup. Preserve existing appearance and selection rules,
  bounded height, keyboard/mouse access, scroll/resize behavior, modal/drawer
  layering and narrow-window containment. Ignore stale asynchronous results
  after the user changes the query, active field, line or form step.
- These lookup and presentation corrections do not change Remaining Qty,
  Inventory Available, quantities, Item identities, existing stock/PO lineage,
  reporting, allocation rules, Sales assignments or other business services.

## 8.16 Tasks, notifications and ERP email

Reuse canonical:

- Tasks.
- Task Messages.
- Normalized Task Assignments.
- Notifications.
- Users.
- Existing centralized ERP email service.

Preserve existing configured ERP sender and CC functionality where implemented.

Deep links must open the exact authorized records.

Prevent duplicate sends, notifications, and business actions.

Optional email delivery failures must not create misleading business transaction outcomes.

### One shared Task with multiple assignees (0117 and later)

- Keep one canonical `tasks.id`, one Task reference and one conversation for all
  assignees. Use `task_assignments` with BIGINT PK/FKs to canonical Tasks and
  Users; never clone Tasks or store authoritative comma-separated/JSON user IDs.
- Enforce one Task/User relationship and retain removed relationships, prior
  replies, notifications and centralized assignment audit history. Active
  membership is `removed_at IS NULL`; re-adding a user reuses the relationship
  and records the new assignment action in Audit History.
- Preserve legacy Tasks through additive backfill. The old scalar assignee is
  only a synchronized compatibility projection, never an independent source
  for authorization, list visibility, counts, notifications or email details.
- Use membership `EXISTS` predicates for assigned lists, filters, Home and
  attention counts. Shared Tasks appear once per authorized list; obtain the
  visible page's assignee labels in one batch. Search eligible canonical Users
  with bounded server queries without User Master management permission.
- Preserve creator/team permissions and existing shared Task statuses. Adding,
  removing and replacing an assignment set are explicit, reviewed actions.
  Lock the Task, verify assignment freshness, validate all selected identities,
  update normalized relationships, audit and notify in the same transaction.
  At least one assignee must remain; never silently overwrite a stale set.
- Notify newly added assignees without notifying retained users again. Replies
  notify the creator and current assignees under existing communication rules,
  excluding the acting user. Keep exact Task/reply deep links and central ERP
  sender/CC settings. Former assignment alone grants no access after removal.
- Task assignment and conversation actions are not Inventory Movements and
  must not modify invoices, Sales quantities or warehouse commitments.

## 8.17 Reports and Excel

All operational reports must use canonical centralized PostgreSQL data.

Preserve:

- Correct supplier Shortfall and Waiting statuses.
- Accurate Sales Order Remaining Qty.
- Canonical inventory calculations.
- Delivery Date and Schedule Date filtering.
- Existing selected optional columns.
- Correct permissions.
- Canonical PO and Item lineage.

For Sales Orders Stock Availability specifically, export the text status only, not the numeric physical availability.

Do not create separate reporting databases.

### Sales quantity consistency (0117 and later)

Sales Orders main/full lists, line detail and selected-column Excel export must
use the same canonical effective-invoice, booking, hold and Remaining Qty
service. Do not render absent or expired ORM loader fields as authoritative
zero balances. Resolve authorized visible line BIGINT IDs and obtain immutable
read-only quantity snapshots in batches; exports use bounded batches too.
Keep SQL-side filtering, sorting, authorization and stable pagination: ten rows
on the main Sales list and fifty on Full View.
Preserve historical openings/matches, effective invoice status rules, line-type
semantics, negative balances and the canonical Remaining Qty formula. Correcting
display state must not rewrite legitimate invoices or operational commitments.

### Sales Delivery Type and Delivery Location (0118 and later)

The existing Sales `hospital` field retains its stored values and preference key;
its Sales-facing label is Delivery Type. Other modules' genuine Hospital Name
fields, including Celiac requests and Hospital Master, keep their meaning.

Delivery Location is an independent nullable relational `VARCHAR(300)` on
`operations_order_lines`, with corresponding typed storage in pending
`sales_order_approvals`. Historical rows remain NULL until an authorized entry.
Do not copy Delivery Type, invent locations, duplicate Sales records or alter
canonical quantities, dates, invoices or inventory commitments for this field.

Use the same canonical field for authorized entry/edit, details, request/review/
approval, filtering, reports and Excel. The official headings are Delivery Type
and Delivery Location. Accept the previous official Hospital heading only as an
explicit compatibility alias to Delivery Type; conflicting duplicate headings
must be rejected. Existing-line partial imports preserve omitted fields and
blank optional cells, display each proposed old/new value, offer the difference
workbook and write only after confirmation with current authorization and
freshness checks. Manual and confirmed import changes retain centralized audit
history and are not physical inventory movements.

### Sales PO Excel comparison and confirmed updates

The existing Sales Orders Excel upload uses the centralized PostgreSQL import
batch and row infrastructure. Upload, comparison, pagination, report download,
and cancellation must not change canonical Sales Orders or their commitments.

- Match the globally unique Operations PO reference and its exact text line
  reference, then retain the actual BIGINT parent and line IDs. Preserve leading
  zeros. Item identity, PO/line identity, and lifecycle state cannot be silently
  reassigned by an ordinary matched-line Excel update.
- Store each proposed field difference as normalized comparison/audit metadata,
  linked to its existing import batch, source row, canonical PO and line. The
  live Operations tables remain the only authoritative Sales Orders records.
- Compare numeric inputs with Decimal/integer rules and dates as DATE values.
  Blank optional input preserves an existing value. The explicit `[CLEAR]`
  marker may clear supported optional text, date or assignment fields only.
- Detect New, Changed, Unchanged, Invalid and Conflict rows. Every duplicate
  uploaded PO/line identity blocks the whole import, including identical copies.
  Omitted workbook lines never imply deletion.
- Provide a Changes Excel report from the exact saved comparison version,
  including one row per changed field, old/new values, new lines and validation
  issues. Preview and report queries must hold a consistent batch snapshot.
  Financial data remains subject to the existing Staff/Admin upload permission.
- Require an explicit final confirmation. Recheck current authorization,
  canonical line/master identities, compared values, and effective invoice,
  booking and hold quantities under the established transaction locks.
  A stale comparison requires a fresh review; it cannot overwrite a later edit.
- Update only reviewed fields and their required derived caches. Unchanged rows
  receive no UPDATE, timestamp change or per-field audit. Preserve effective
  invoices, historical openings, bookings, holds, allocations and movements.
- Persist actual result counts, the confirmation actor/time, file checksum and
  every changed field's before/after values in the same atomic transaction.
  Repeated confirmation returns its committed receipt without applying twice.
- Use bounded server-side parsing/validation checkpoints, batched lookups,
  indexed PostgreSQL pagination and set-based writes. Confirmation has an
  enforced deadline and statement/lock budgets; any failure rolls back the
  complete business transaction. Do not revive the retired import executor.
- Keep confirmed comparison/audit evidence durable. Expired unconfirmed staging
  may be removed in bounded cleanup without affecting business records.

New-line historical Remaining inputs retain the established opening rules.
Matched-line live Remaining, Booked, On Hold, Invoiced, Stock Availability and
system Update Date are not directly editable workbook fields. Existing Admin
historical-opening correction/reconciliation remains a separate authorized
business operation inside the same import workspace.

### Dynamic partial-column Sales PO updates (0115 and later)

- Existing item-backed Sales PO updates require only the current official
  identification headings **PO Number**, **Line Number**, and **NUPCO Code**.
  Every other current template column is optional. Resolve PO/line by their
  canonical BIGINT identities and verify NUPCO against the linked Item; never
  match a different line by NUPCO alone or reassign the Item through a patch.
- Use the same official template-column registry for generation and detection.
  Columns may appear in any order; case and whitespace normalization do not
  authorize guessed aliases or spelling corrections. Unknown, duplicate or
  missing required headings produce blocking, downloadable validation issues.
- Persist the uploaded-column set and per-row explicit values in the immutable
  input snapshot. An absent column or blank optional cell is not an edit.
  A literal numeric zero is a value. `[CLEAR]` remains the only workbook clear
  instruction for supported nullable fields. Missing new-line creation data
  must not be inferred from an update-only workbook.
- For an existing line, a supplied Remaining target is interpreted through
  the unchanged canonical formula. When safe, propose Ordered Qty = target +
  effective invoiced + active booked + active held. Preserve all historical
  openings, invoices, bookings, holds and delivery records. Preview both the
  requested target and actual underlying Qty adjustment. If Qty and Remaining
  are both submitted, they must agree exactly or the row is conflicted.
- An unchanged historical negative Remaining balance is preserved. A new target
  that requires quantity below current commitments is rejected. Do not invoke
  the separate Admin historical-opening correction workflow automatically.
- Retain omitted Supervisor/Med Rep counterparts by canonical User ID, never by
  a mutable or ambiguous display name. Validate the resulting pair. Changing
  teams requires explicitly supplied compatible assignments; a missing retained
  Supervisor is not silently filled. Preserve unchanged assignment display
  snapshots, and distinguish different users with identical display names in
  the review when an explicit unique identifier resolves the proposed change.
- The same saved diff includes required calculated consequences, such as live
  Remaining, current-price totals, VAT-inclusive price and stock coverage
  status. Distinguish requested targets, physical field modifications and
  calculated effects. Calculated metadata must never become direct SQL input
  for Remaining, stock or totals, or cause unchanged-line timestamp updates.
- Version these interpretation rules in immutable input metadata. Existing
  saved v1 comparisons retain their prior meaning and audit snapshots; newly
  uploaded v2 comparisons use partial-column/Remaining-target semantics.
- Preserve the full-template new NORMAL and PENALTY workflows, including the
  established itemless PENALTY exception and new-line historical openings.
  No new canonical table, separate database or duplicate sales engine is needed.

## 8.18 Permanent architecture verification

Verify for every relevant build:

1. One centralized PostgreSQL database.
2. Shared SQLAlchemy configuration.
3. BIGINT PK/FK integrity.
4. Canonical model relationships.
5. Correct Procurement/PO lineage.
6. Accurate supplier-response and Shortfall classification.
7. Correct Delivery Request replacement lineage.
8. Atomic business writes.
9. Accurate Sales Order Remaining Qty.
10. Accurate internal Inventory Available calculations.
11. No duplicate stock commitments.
12. Preserved Audit and Movement History.
13. Backend authorization.
14. Efficient indexed and grouped queries.
15. No N+1 patterns.
16. Preserved historical records and existing module functionality.

**THIS ARCHITECTURE IS PERMANENT AND NON-NEGOTIABLE.**

## Celiac Delivery Requests (0113)

- Existing Sales Order area text is retained. `sales_areas` supplies connected
  BIGINT area identities, populated from those values and synchronized by a
  PostgreSQL trigger on Sales Order insert/update. No separate manual area list
  or second permission system is introduced.
- Celiac classification uses the existing `po_types` identity on Sales Order
  lines. Ordinary PO Delivery excludes POs containing active Celiac lines.
- Celiac intake records the authorized Area, requester, manually entered
  Hospital Name, positive integer Number of Meals, and explicit replacement
  Boolean. The meal count never becomes a PO-line or stock quantity.
- Before a response, Warehouse resolves one actual `operations_orders` PO and
  selects its authorized `operations_order_lines` identities and quantities.
  These are the established customer Sales PO records in this application;
  Procurement records are not copied or fabricated.
- Salesman/Supervisor scope is reapplied to selectors, intake, detail queries,
  PO selection, final stock response and requester acceptance. Existing Staff
  permissions remain independent of additional Sales Profiles.
- Original Only and Replacement Allowed reuse the existing stock, revision,
  hold, booking and transfer services. A submitted response's PO is immutable.
- Requester PDFs contain actual Batch/MFG/EXP/Qty and omit Warehouse-only
  Inventory IDs and Locations. Warehouse drafts and Transfer Out PDFs retain
  their proper internal or actual-transfer lineage.


## Internal Sierra Factory workflow —0121

Sierra classification uses the canonical Supplier Master name containing SIERRA anywhere, case-insensitively. Manufacturer and Product Name do not decide the route. Internal placement attaches an immutable versioned PO PDF and uses the existing in-app notifications without an email prerequisite. Non-Sierra email and international Shipment workflows retain their existing authorization and lifecycle.

Factory review state, action history, immutable document versions and dispatch idempotency are normalized relational records in the same PostgreSQL database. They reference the existing canonical Purchase Order, User and Dispatch BIGINT identities. They do not copy authoritative ordered, confirmed or physical stock totals. Factory responses remain SupplierResponse/SupplierResponseLine with canonical confirmation event history. The same PO retains amendments and prior responses.

For newly placed Sierra orders, local Dispatch is PurchaseOrderDispatch/PurchaseOrderDispatchLine with LOCAL mode and no mandatory arrival/port/Shipment. WarehouseReceipt.dispatch_line_id links actual receiving to the exact canonical Dispatch line; services validate its Dispatch header, PO, PO Line and Item identities before commit. Physical receiving and later Pending Allocation remain separate operations. Legacy direct local receipt and real historical Shipment lineages are retained and reconciled without double-counting.

Local dispatch authority preserves explicitly confirmed excess using the response's original ordered basis. Approved cancellation and existing commitments remain effective; ETA-only revisions cannot reset that basis. This local rule does not change international dispatch caps, canonical Sales Remaining Qty or Inventory Available.

The0121 migration preserves every original business column/value and adds five connected workflow/history tables, the nullable WarehouseReceipt Dispatch-line relationship and precise local/international Dispatch constraints. Confirmed Orders permissions are an explicitly verified copy of existing Factory View/Edit grants; original permission rows remain in preservation fingerprints. The startup guard checks validated/enforced constraints and complete valid/ready/live indexes for the0121 additions. No canonical table is destructively recreated.
