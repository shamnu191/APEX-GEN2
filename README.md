# APEX GEN2 0280

## Build 0280 — Healthcare invoice loading

Continue the complete 0279 DigitalOcean application from this root. The Invoice
register selects the requested page of authorized parent IDs before preparing
its cards. Summary totals and filter suggestions load when their panels open;
select an invoice to load its detail, and open Activity History for audit events.
Card fields, invoice tracking and financial quantities keep their existing rules.

Healthcare adds only the non-unique ordered paging index in
`20261207_0280_invoice_paging`, following `20261207_0279_quick_modules` in each
existing local/cloud history. The reviewed migration gate creates that index
concurrently. The guided local updater preserves its existing atomic transaction
and uses a short lock wait. Apply the pending revision through the documented
migration workflow; do not reset, recreate or stamp either database.

Sierra Life remains at `life_0014_quick_modules`. Keep the existing environment,
Gunicorn, scheduler, SMTP, signed intercompany communication and separate
SQLAlchemy sessions. No extra database, worker, cache service or dependency is
introduced. Personal Quick Modules remains available in both workspaces.

## Build 0279 — personal Quick Modules on the ERP border

Continues the complete 0278 application, retaining its invoice upload and parent
follow-up corrections. The approved 32 × 56 px Aurora shortcut tab is attached
to the main ERP container in both workspaces. Click to open inward at the same
vertical position; drag along either border or across the container to change
sides. Position is saved relative to the container height.

Every user starts with no shortcuts. The panel's Settings icon opens a searchable
catalog of the actual permitted submodules, grouped under their current main
module names. Select submodules, arrange them with Up/Down, remove entries, then
choose Save My Shortcuts. Cancel discards the unsaved selection. Main modules
cannot be selected. The ordinary panel contains only personally saved shortcuts
and highlights the current destination; it has no count or Add/Edit footer.

Selections, order, border and vertical position are stored against the local
logged-in BIGINT User ID in each workspace's existing PostgreSQL database.
Position saves and shortcut saves have independent revision checks so dragging
does not overwrite a draft selection. Stored shortcut IDs remain stable when
reordering. The registry resolves current labels, routes and permissions on
every request; newly registered submodules appear only in Settings, and revoked
destinations are omitted. Existing Home shortcuts and the Modules launcher stay
independent of this border panel.

Healthcare adds `20261207_0279_quick_modules` after the retained 0278 revision in
both local/cloud histories. Life adds `life_0014_quick_modules` after
`life_0013_notice_state`. Each migration creates empty preference and shortcut
tables with BIGINT identities and foreign keys. Existing users, business data,
financial records, permissions, audit history and signed intercompany state are
unchanged. No runtime dependency, service or additional database is required.

## Build 0278 — simple invoice follow-up and historical upload

Continue from the complete 0277 application. Invoices use one parent GR/status
editor and one shared set of document references. The item table retains exact
PO/line identities, issued quantities, prices, VAT and delivery connections.

Historical uploads show one invoice summary before confirmation. Any GR row
makes the invoice GR Received; POD is used when there is no GR evidence.
Distinct whole references are merged with ` - `, preserving leading zeros and
internal punctuation. The latest actual Payment Date is retained; mixed paid
and unpaid or unrecorded quantities show Partially Paid. Different valid linked
PO types display Multiple. Repeated rows contribute their combined quantity;
reordered reuploads preserve issued quantities and subsequent parent corrections.
Item quantity validation is expandable and paginated separately.

Historical follow-up edits preserve evidence without creating ASN bookings,
Marketplace submissions, payments or physical stock movements. Invoice lists,
details, PDF and Excel exports use the same parent values. Normal New Invoice
validation, financial/opening reconciliation, cancellation restrictions,
permissions and the two independent business databases are retained.

Healthcare adds the forward-only revision `20261207_0278_header_evidence` after
`20261207_0277_invoice_header` in both local and cloud histories. It repairs
historical reference evidence preserved by 0277 without changing later parent
edits, invoice lines, values or movement connections. Existing applied revisions
are unchanged. Sierra Life remains at `life_0013_notice_state`.

Run this complete application from the extracted root. Local setup is in START_HERE.md; existing DigitalOcean configuration is in DIGITALOCEAN_DEPLOY.md.

- Healthcare: DATABASE_URL → defaultdb.
- Sierra Life: SIERRA_LIFE_DATABASE_URL → apex_sierra_life.
- Entry points: launch_apex.py and run:app.
- Preserve existing database identities, independent migration histories, credentials, uploads and signed intercompany configuration.

Delivery Note creation starts with With PO or Without PO. PO documents retrieve
their stored source descriptions; documents without PO retain independently
entered customer, facility, city and reference text. Connect PO, Connect Invoice
and Convert to Invoice use explicit Original or Replacement methods, server-side
search and line-level quantity assignments. Delivery Note reconciliation does
not require descriptive customer or destination names to match. Original item
identity, authorized scope, outstanding quantities, returns and duplicate
allocation protection remain authoritative. Replacement physical quantities and
invoice coverage remain independent. Planned PO assignments do not represent a
physical delivery, an invoice or a stock movement.

Invoice Excel Upload uses the Sales PO upload layout with a paginated validation
preview. Its existing invoice classifications, upload modes and opening-balance
accounting remain separate. Final confirmation validates the actual workbook
again and commits the complete accepted upload atomically.

Invoice Excel Upload requires an explicit Historical Invoices (Old) or New
Invoices classification. Historical delivery exemptions remain separate from
the existing opening-balance financial reconciliation choices. Existing invoice
classifications are protected during updates; manual invoice creation stays New.

Operations → Request Report provides a read-only, line-level history of Delivery
Requests, ASNs and independent direct customer deliveries. Assigned Sales
Representative, original requester or source creator, and Transfer Out confirmer
remain distinct. Request numbering uses the complete authorized PO-line history
before report filters. Replacement physical stock remains separate from original
requested coverage. Table Customization and filtered Excel export are available.
ASN details show original creator and, when recorded, the original Excel uploader.
The preceding 0272 report and authorship functionality is retained.

Build 0271 adds source-backed Delivery Schedule outcomes and movement history.
The preceding 0270 update supports booked-stock staging and partial issue progress.

Build 0269 uses one confirmed-delivery status projection for ASN Booking and
Delivery Schedule, including partial delivery and older stored header statuses.
Opening a record never changes inventory or rewrites its delivery history.

Booked Transfer Out keeps its original Scheduled Delivery Date and records the
actual Transfer Out Date separately. The earliest permitted dispatch is ten
calendar days before the scheduled arrival, inclusive, using Asia/Riyadh dates.
Approved arrival ranges retain both endpoints and use their start for this limit.
Existing overdue, cancellation, approval and return rules still apply. Physical
stock moves only on successful confirmation with a valid actual transaction date.
ASN delivery remarks use the actual ASN Number and preserve additional user text.

Show Transfer Out in ASN, Delivery Schedule and invoice details opens an exact
confirmed record, or the current source-filtered history when several exist.
Source and Warehouse access are checked again at navigation time. Invoice details
show Pending when there is no connected physical transfer; existing list and
connection-picker labels remain unchanged. Transfer Out details show actual Area,
Facility Name and Delivery Mode from immutable confirmation snapshots or original
source evidence, preserving distinct values and historical destinations.

The included Healthcare head is 20261207_0280_invoice_paging in both independent
local/cloud histories. Sierra Life's head is life_0014_quick_modules. Existing deployment
configuration is unchanged; apply pending migrations through the approved gate.
The two additive 0273 revisions retain Delivery Note descriptions and planned
PO sources, then add revision references for audited PO connection corrections.

Build 0268 starts Invoice Creation with two explicit choices: Create Against
Active Booking and Create Invoice. Active booking selection searches the existing
Delivery Schedule records. PO bookings supply their original invoice items,
eligible coverage and financial values and continue directly to the summary.
Private/Cash bookings without PO supply their recorded customer and items and
use the existing manual price and applicable VAT entry. Final confirmation
creates the invoice and exact booking-line connections together, preserving all
physical stock allocations.

Bookings with sufficient valid invoice connections skip repeated invoice
selection during Transfer Out. Complete existing allocations continue directly
to confirmation; incomplete stock still uses the common preparation interface.
ASN Booking and Delivery Schedule show the same current Invoice Number, multiple
invoice references, or Pending Invoicing. Delivered references follow the existing
shared reconciliation ledger. Opening preparation or creating an invoice never
posts a physical inventory movement.

Independent invoice items show Invoiceable Qty: Ordered Qty minus effective
Invoiced Qty. Bookings and holds do not reduce that financial eligibility or
silently attach themselves to an independent invoice. Explicit booking invoice
connections remove only the overlapping operational deduction while keeping
the physical reservation. Sales PO Excel export retains Operational Remaining
Qty and adds adjacent numerical Actual Remaining Qty, calculated as Ordered Qty
minus effective Invoiced Qty. The upload template is unchanged.

Build 0267 extended Amend Invoice to eligible Sales PO, PO lines, items,
quantities and authorized financial changes, including no-PO Direct Customers.
Search Item pages actual eligible records on the server and retains selections.
Review shows the existing and revised invoice, financial totals and delivery
relationships; confirmation requires a reason and preserves the Invoice ID and
Number. PO quantity changes and reconciliation corrections commit together.

Warehouse Transfer Out History includes Update Connected Invoice. Delivery Notes
includes Connect Invoice, Manage Connections and Convert to Invoice. Their shared
reconciliation service enforces actual item and net quantity matching for Original
deliveries, preserving independently booked PO relationships. Replacement physical
products and quantities remain separate from invoice financial coverage. Authorized
corrections retain superseded connections and their reasons, actors and dates.
These actions do not recreate, return or alter physical inventory movements.

Cancelled Invoices is an internal Invoicing view with its own filters, saved
customization and export. Fully cancelled invoices are excluded from active lists
and delivery selection. Partially cancelled invoices remain active. Issued and
amended financial history, cancellation records and historical delivery references
remain available. Corrections update the affected cards without replacing the page.

Build 0266 introduced Direct Customers inside the existing Invoicing module, separate
from Direct Purchase. Customer Name and City are required; Customer Reference is
optional. Without a PO, select actual Item Master records and enter quantity,
unit price and the applicable existing 0% or 15% VAT rate for each item. Currency
is SAR. A genuine optional Sales PO retains its authoritative price, VAT,
customer relationship and available quantity. Review and final confirmation use
the existing transactional invoice and audit records; creation does not move stock.

Direct Customers uses No / POD and Paid No / Yes, with recorded dates and the
Invoiced → POD Received → Paid lifecycle. It supports delivery, returns,
Delivery Note reconciliation, amendments, cancellation, PDF and reports without
an upload process or an artificial PO. Saved customer details and original
invoice destination snapshots are usable for Transfer Out without requiring a
separate canonical Customer or Facility ID. Genuine missing destinations and
cross-customer connections retain targeted validation.

Edit Status Update enables only the selected invoice's applicable fields.
Saving updates its current card, status and lifecycle without navigating or
reloading the register. Shared Marketplace reference changes refresh any
actually affected visible linked cards. Each Marketplace invoice can record its
own final NUPCO Invoice Number when its own GR/submission prerequisites are met,
independently of outstanding PO quantities and other invoices' progress.

Invoice Creation includes Search Item beside PO Number. Search and pagination
run on the server across all eligible lines; the default page contains ten items.
Entered quantities and accumulated selections remain keyed to permanent line or
Item IDs while searching and paging. Existing Inventory Entry List Item Name and
Batch Number card options and all saved presentation preferences are retained.

Customer Transfer Out requires an existing Invoice or Delivery Note. Select the
source documents and original quantities before choosing the delivery date and
actual stock. A complete allocated booking opens directly in stock review after
its source documents are connected. Direct deliveries do not require a Delivery
Request, ASN or booking. Authorized internal warehouse, branch and expired/damage
movements retain their separate internal-transfer route.

Operations → Delivery Notes supports documents with or without a Sales PO,
system-assigned permanent references, partial deliveries, later PO or invoice
connections, and invoice conversion. Creating a note does not move stock or create
an invoice. Conversion uses the existing invoice creation service and reconciles
the already delivered stock in the same transaction, without another Transfer Out.

Original Item delivery uses the same actual Item and exact original quantities.
Replacement permits original items, alternatives or a mixture; actual physical
quantities and original covered quantities remain independent. Repeated shipments
and authorized zero-additional-coverage shipments use the existing arrangement.
Returns preserve their exact Transfer Out history. Replacement coverage changes
only through an explicit authorized correction with a reason.

PO-linked invoice creation immediately records the financial claim against the Sales PO.
Transfer Out deducts only actual stock. The canonical Remaining Qty calculation
continues to subtract effective invoiced, active booked and active on-hold
quantities. Explicit booking-to-invoice allocations transfer the overlapping
commitment once; Delivery Note planning and conversion retain their own existing
commitment checks. Independent invoice entry uses the separate financial balance.
Invoice financial status and physical delivery status are independent. Existing
explicit upload classifications govern historical delivery exemptions; unknown
legacy classifications remain visible for review.

Warehouse Stock Response uses one four-step interface for PO, Celiac and
Private/Cash requests: Select Items, Confirm Delivery Date, Select Stock, then
Review & Send. Request type and replacement permission come from the approved
Sales request. Each proposed Item retains its own physical quantity and exact
Batch/Location sources; eligible group replacements retain individual original
coverage. Original-only requests can propose partial original quantities.

Replacement planning displays Group by Group before Item by Item and requires
an explicit eligible choice. Original-only requests continue directly to stock
selection. Remaining Qty follows Requested Qty and uses the canonical Sales PO
balance. The existing eligible quantity limits preparation separately from
warehouse Available Qty; Private/Cash requests show a dash for Remaining Qty.

Add to Response accumulates the current item's or group's selected stock and
stays on that preparation. Add More Stock allows additional eligible products,
batches and locations; Next Item or Continue to Review advances explicitly.
Each product's batches can be inspected, edited or removed independently.
Summary PDF on the final review renders the complete current preparation as an
unsubmitted summary without saving a response or reserving stock.

Preparation exists only in the current page's memory. Refresh and leaving
the editor clear preparation, including an uncommitted Celiac PO choice.
The internal Back action and history edits retain the current temporary selection. Only Send
Warehouse Response saves the response, revalidates current stock and applies
the existing approval, reservation or booking rules transactionally. New Private
responses retain accepted stock until the existing Delivered action confirms
physical Transfer Out. Exact original responses still auto-approve; choosing
Replacement requires the existing approval even when only original items are
proposed. Historical
Private responses retain their original fulfillment behavior.

Both Healthcare profiles end at `20261205_0270_booked_staging`, following
`20261205_0268_booking_invoice`; the independent Life head remains `life_0013_notice_state`.
The preceding 0268 revision follows `20261205_0267_invoice_links` and extends the existing booking invoice
allocation with an exact approved Private/Cash offer-line source and audited
revocation identity. Unique active source/line pairs retain superseded connections
as history. Existing issued quantities, values, physical movements, foreign keys
and historical migrations remain intact. Apply the selected
Healthcare migration profile through the existing gate; never merge the local and
cloud histories.

Direct Entry Allocation saves availability proposals without creating stock
reservations, bookings or Sales PO commitments. Proposed quantities do not
reduce Available Qty. Actual booking and physical stock workflows continue
to revalidate availability when committed. The Healthcare migration releases
only legacy availability reservations proven by their original audit and stock
relationships, preserving their IDs and history. Unproven reservations remain
visible for authorized reconciliation.

Inventory → Entry List displays existing Direct Stock Entry transactions and
identifiable legacy entries using their original quantities, batches and
placements. Later stock movements do not change this entry history. Search,
filters, Excel export and the standard card, table and permission controls use
the existing centralized Healthcare records.

PO-linked Manual Invoice Creation requires Invoice Number, Invoice Date, Sales PO
selection and positive item quantities. Eligible lines show financial Invoiceable
Qty, calculated from ordered quantity minus effective invoiced quantity;
source prices and VAT supply the financial snapshot. Missing or blank source
currency defaults to SAR for a new invoice; explicit currencies remain
authoritative and historical financial snapshots remain unchanged. The Check
button verifies the normalized Invoice Number on demand; final creation retains
transactional uniqueness validation. Compatible
PO lines share one invoice parent. Every invoice created here uses the NEW workflow,
including backdated invoices, without booking or moving stock. The approved
universal Invoice Excel upload and subsequent invoice lifecycle remain intact.

Healthcare Celiac requests use independent Bread and Meals counts with the
saved denomination master for the selected box size, before Warehouse selects
the Sales PO. The selected eligible PO determines the applicable Items; the
saved configuration determines their requested quantities. Duplicate PO lines
share one calculated Item requirement, subject to PO remaining quantities.
Small Box appears before Big Box, with the existing box-selection default.
Warehouse may select only eligible items and prepare partial quantities within
each line's current PO and stock limits. Full denomination quantities remain
the original requested quantities, including exhausted or unselected lines.
Replacement Qty to Cover defaults to the permitted Celiac quantity and can be
reduced. A partial response retains uncovered quantities and requester review;
automatic approval still requires an exact match to the full original request.
Before creating new requests,
an authorized user must assign Bread or Meals to each applicable item in the
combined Celiac Denomination table. Existing box quantities are preserved;
historical categories and Bread counts are not inferred. Submitted requests
retain their applied configuration when the denomination master changes.

New ASN bookings require a Proforma Number in manual entry and the updated
seven-column Excel template. One ASN parent can contain multiple PO lines with
the same Proforma Number. Historical ASNs retain their recorded references and
can continue through the existing authorized workflow without a fabricated value.

Apply pending migrations and retain the existing bounded notification
reconciliation described in START_HERE.md before starting this build. The
existing authorized DigitalOcean pre-deploy command performs both steps.
Warehouse uses its existing PO selection, response, allocation and delivery
workflow. The indexed Notification bell and deliberate page refresh behavior
remain unchanged.
