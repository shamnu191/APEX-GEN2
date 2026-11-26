# APEX GEN2 0228

Complete application updated from APEX_0227_Sales_Stock_Visibility_Complete.zip. Local development only. Read START_HERE.md before running the application. This release adds no migration or runtime dependency.

## ASN Booking detail

Open Operations → ASN Booking and select an ASN. The detail page has one top-right **Update** button, with optional Delivery Date and ASN Status side by side. Current batches and their exact Warehouse/Location allocations appear inline. No Reason input or separate date/status/allocation save is required.

- **Allocate Batch** opens the inline source selector. Choose a Warehouse, use Auto Select FEFO or select eligible sources, and adjust the pending quantities. Several batches, locations and warehouses can be selected.
- **Remove Allocation** stages release of the line's active physical reservation. The existing reservation stays active until Update succeeds. Choose Allocate Batch after staging removal to replace the sources instead.
- **Update** commits all pending date, status and allocation changes in one transaction. If any source or permission check fails, every change rolls back. Other lines remain unchanged unless explicitly edited or affected by an authorized header-level cancellation.
- Removing or replacing physical sources preserves Booked Quantity. Date-only edits preserve allocations. Rejected/Cancelled statuses retain their canonical cancellation behavior. Delivered requires confirmed delivery evidence.
- **Complete Delivery**, at the bottom-right, opens the existing four-step Transfer Out workflow for the selected eligible line. Fully allocated stock, delivery permissions and saved edits are required. Only final Transfer Out confirmation deducts physical Inventory. A multi-line ASN becomes Delivered after all its lines are delivered.

Date changes update the linked canonical Bookings and their Delivery Schedule representation. The Sales PO Schedule Date is unchanged. Exact source identities and history are preserved even when a batch summary combines stock from several locations.

## Update recovery and access

An unsaved-change indicator identifies pending edits. Stale pages must be reloaded before making a new update. If a submitted response is interrupted, **Retry Update** checks the same transaction using its saved request identity; it does not repeat a successful release or reservation.

Existing per-action Date, Status, Cancel, Allocation and Delivery/Transfer Out permissions apply separately. Sales Area scope limits visible lines and their quantities. Users who cannot manage every child line cannot edit the shared ASN date or status. Audit history records the actor, time, references, old/new values and system-generated action descriptions.

## Retained workflows

The complete source retains ASN creation and six-column Excel upload, Operations Booking, FEFO and Auto Allocation, Delivery Schedule, Inventory and Item Analysis, invoices, and the existing Sales request workflow.

Salesman and Sales Supervisor accounts cannot see live eligible-stock quantities on Delivery Request creation screens. The server still enforces the original stock and replacement validations. Replacement Allowed remains an explicit mandatory choice; Warehouse stock visibility and fulfillment controls remain available to authorized users.

Warehouse and Operations physical Holdings remain indefinite until an authorized manual action. Sales/requester proposal-response holds retain their separate three-day expiry. Expired held stock remains accounted for and ineligible for new allocation. Expired Stock and Expired Return continue to use canonical physical Inventory and movement services.

Sales PO partial Excel corrections retain PO Number + Line Number identification for existing records, blank/omitted No Change behavior, explicit quantity targets, independent line/PO statuses and preview/confirmation. Historical corrections do not create physical delivery evidence. Auto Allocation retains separate Sales PO Reference and Direct Entry Excel modes.

## Application and databases

- One application with two independent workspaces.
- Sierra Healthcare: DATABASE_URL → defaultdb.
- Sierra Life: SIERRA_LIFE_DATABASE_URL → apex_sierra_life.
- Separate PostgreSQL sessions, migration histories, permissions and signed intercompany integration.
- Healthcare local/cloud migration head: 20261126_0226_po_corrections.
- Sierra Life migration head: life_0011_proposal_terms.

Sierra Life source and all migration files remain unchanged from 0227. Existing DigitalOcean-compatible configuration, dependencies, startup files and runtime integrity checks are included. No deployment is performed by this update. Credentials, signing keys, test suites, verification results, temporary files and old ZIPs are excluded from the application package.
