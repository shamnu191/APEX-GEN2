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

Preserve special latest-50 behavior in existing Sales Orders and Delivery Schedule/Booked Qty workflows.

Responsive horizontal scrolling must not disable backend pagination.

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

## 8.16 Tasks, notifications and ERP email

Reuse canonical:

- Tasks.
- Task Messages.
- Notifications.
- Users.
- Existing centralized ERP email service.

Preserve existing configured ERP sender and CC functionality where implemented.

Deep links must open the exact authorized records.

Prevent duplicate sends, notifications, and business actions.

Optional email delivery failures must not create misleading business transaction outcomes.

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
