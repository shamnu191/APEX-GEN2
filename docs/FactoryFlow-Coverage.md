# APEX GEN2 0309 · FactoryFlow requirements coverage

> Historical 0309 reference. Current setup and operating instructions are in [Factory operations](FactoryFlow.md); current verification is in [0319 release notes](RELEASE_0319.md). The old Raw Lots, routine raw inspection and Customer Supplies workflow described below is superseded.

Sierra Life owns manufacturing. Healthcare retains one procurement PO. The December 12 build instructions take precedence over the original factory documents. The source references below are relative to `SIERRA_LIFE/app/modules/flow` unless a workspace or package is named.

| Mark | Meaning |
| --- | --- |
| R | Existing functionality reused |
| E | Existing functionality extended |
| N | New functionality implemented |
| X | Explicitly superseded or excluded by the December 12 instructions |
| Gap | A limitation or remaining requirement. Do not assume the missing behavior is available. |

These marks describe implementation. Consult the verification results for the tests actually run. A successful isolated test does not establish production readiness, official factory approval or physical stock segregation.

## Original Prompt.txt

| Section | Mark | Implementation and boundary |
| --- | --- | --- |
| 1 · Purpose | E, N | One APEX login, one original PO, existing Life customer order, stable child per line and item-level material, planning, batch, quality and shipping records. See `orders.py`, `bridge.py` and `shipping.py`. |
| 2 · End-to-end process | E, N, X | Signed receipt starts identity checks, routing and provisional reservations. Team confirmation follows. Approved schedules feed the planner, actual execution, quarantine, release, staged picks and signed receipt. The earlier confirm-first sequence is superseded. |
| 3 · People, companies and rights | R, E, N, Gap | Existing User Access, supplier grants, opt-in customer restrictions by permanent Life customer ID, line membership and separate Quality release and BOM approval grants. See the role mapping below. The configured Healthcare peer is the integrated customer portal. Factory Teams can restrict staff to selected Life customer accounts, including customers sharing a supplier and line. Capacity for other clients can be blocked anonymously. No independent external customer account provisioning or separate factory tenant administration is supplied. |
| 4 · Experience and visual design | E, N, Gap | Aurora work area, status labels, teal actions, review screens, user language choice, RTL layout, assigned queues and alerts. Stored master values retain their entered language. The Healthcare manufacturing panel supports Arabic. Some server or legacy labels remain English. |
| 5 · Master setup | R, E, N, X, Gap | Reuses users, permissions, item identities, units, suppliers, warehouses and locations. Adds product and material classifications, production teams, shifts, calendar blocks, per-line limits, product checks and workbook previews. Packaging and quarantine policies are excluded. No independent CRUD directory for every suggested organization, category, team or delivery-location type. Existing settings and order destinations apply. |
| 6 · Product requirements | E, N, X, Gap | Finished Products owns the approved per-piece BOM and alternate lines. Raw material units, revision history and approval are local. Approval changes the current version while saved assignments keep their version. No product rate, mandatory minimum batch, shelf life, packaging or timed policy. Separate translated product descriptions, yield factors and future-dated activation are outside the simplified editor. Use approved per-piece amounts. |
| 7 · Purchase orders | R, E, Gap | Healthcare Create PO retains supplier selection, manual or automatic number, draft, duplicate checks, reviewed placement, quantities, planned ETD, comments and existing document handling. Sierra supplier step 2 adds Excel lines in `procurement/factory_lines.py`. Customer order entry uses the existing pieces convention and order-level ETD. Independent requested dates by line, free unit selection at order entry and a separate customer destination selector at initial submission are not added. Actual transport destination is entered with shipping. |
| 8 · Review, decisions and changes | E, N | `orders.confirm` and `orders.decide` retain full schedule revisions, accepted and rejected proposals, approval actor, quantity, date and reason. Partial or changed commitments use the original PO and signed customer decision. Issued commitments cannot fall below consumed or booked work. Reductions needing replanning must release unused slots first. Conditions and delivery notes can be recorded in remarks. |
| 9 · Team routing | E, N, X | `Child` has a unique PO plus production line and a permanent suffix. `Work` owns one PO line assignment. Authorized planners can select eligible alternatives before confirmation. Unresolved items stay in setup. Routing now precedes team confirmation. |
| 10 · Raw stock | E, N | `RawLot` adds source, date and inspection to the existing receipt position. One position per raw receipt, manual lot openings, actual supplier or customer source, optional expiry, FEFO, reasoned adjustments and transaction locks. Legacy unclassified receipts require review. |
| 11 · Requirements and supply | N, E | `materials.reconcile` uses exact decimals, remaining quantities, approved BOM, priority, due date, existing allocations and expected supply. Supplier drafts group by material and supplier. Customer-owned supply is segregated. Arrival, inspection and release are distinct events. A late arrival never edits an agreed customer date. |
| 12 · Capacity | N | `LineLimits`, `Shift` and `LineBlock` store optional units per shift, batch bounds, changeover minutes, working days, overnight shifts, holidays, downtime and private commitments. No capacity is inferred. Same-line bookings serialize and independent lines run in parallel. |
| 13 · Scheduling | N, X | `planning.py` provides day, week and month lanes, available minutes, status filters, material ETA, schedule dates, quality estimates, conflict markers and Excel. Enter the duration through start and finish. Suggestions cover up to 31 days. A slot fits one shift. Customer approval of a later deadline precedes a later booking. No automatic quarantine date. |
| 14 · Production | N, E | `production.py` and `materials.py` require an active confirmed slot, correct line and released material. Record actual issue, consumption, return, waste, loss, downtime, interruption, incident or rework and actual batch dates. One batch per slot. Split across slots or share a batch across compatible items on the same PO, line, product and BOM. Extra use from the same lot needs a reason. |
| 15 · Quarantine and tests | N, X | Every completed output enters controlled quarantine. Configure applicable checks, record evidence and results, hold, investigate, retest and clear explicitly. Release requires a separate grant, verified actual requirements, available balance, current checks and evidence. Partial rejection and continued quarantine remain possible. No time-based release, elapsed-time override or policy exception. Physical segregation and disposal stay with the factory. |
| 16 · Finished goods | E, N | Existing inventory positions hold physical quantities. `BatchAllocation`, Quality decisions and picks identify usable, held, rejected, ready and dispatched subsets. Opening stock requires verification and a matching order assignment. Rejected stock stays controlled pending disposition. |
| 17 · Shipping and delivery | R, E, N, Gap | `shipping.py` uses Ready to Dispatch, local dispatch, selected released batches, transport details, signed partial approvals, shipment evidence, customer receipts and discrepancy settlement. The existing international arrival pathway remains separate. Evidence is private. Customer progress shares allowed facts without copying Life files to Healthcare. |
| 18 · Status rules | R, E, N | Separate state machines for orders, schedule revisions, material status, slots, batches, release balances, staged loads and discrepancies. Customer completion requires all affected items to be completed or formally cancelled. One completed run cannot close the PO. |
| 19 · Dashboards | R, E, N, Gap | The Healthcare home and PO panel summarize active, upcoming, risk and approval items. Life views route management, planning, production, Quality and shipping users to live work. Calendar, material, evidence and trip detail are reached through the respective module. The introductory screens do not duplicate every operational report. |
| 20 · Relational schema | R, E, N, X | See schema mapping below. Local foreign keys, signed external identities, BIGINT business IDs, decimal stock, indexed joins and audit history. No policy or packaging tables. Source models map to APEX records and extensions instead of a second ledger. |
| 21 · Reports | R, E, N | See report mapping below. The customer export is scoped to the viewer. Production planning includes time and capacity exports. Manufacturing reports require corresponding Life access. |
| 22 · Notifications and audit | R, E, Gap | Existing in-app notifications and audit events are emitted by manufacturing actions. Events include setup, supply, confirmation, schedules, batch checks, quality decisions and dispatch. Repeated actions in one transaction may be grouped. Delays are also calculated when lists are opened. No separate periodic alert scheduler or factory email preview service. |
| 23 · Attachments | E, N, Gap | `access.py` authorizes uploads and downloads by object. Work, raw lot, requirement, batch and load evidence is private in the Life database with digest, safe name, content validation and 8 MB limit. PDF, PNG and JPEG only. The database stores the new evidence directly. A separate configurable file-store adapter for these blobs is absent. |
| 24 · Security and operation | R, E | Reuses APEX login, Microsoft identity, session policy, CSRF, deployment environment and local database identity gates. Server checks apply to workflow actions and exports. Apply the deployment, backup, access and recovery instructions before rollout. Never exchange database credentials between components. |
| 25 · Technology | R, E, Gap | Existing Flask, SQLAlchemy, PostgreSQL, Alembic, responsive HTML and JavaScript. Existing Dockerfile and DigitalOcean pre-deploy controls plus optional local Docker Compose, described in [the local pilot guide](FactoryFlow-Local.md). The compose profile was checked as YAML only. Some endpoints support JSON while others expect authenticated forms. A complete standalone mobile API is outside this build. |
| 26 · Demonstration | X | Fictional records and test credentials belong only in isolated verification databases. The production ZIP intentionally omits seed data, demo reset operations and credentials. |
| 27 · Acceptance | E, X | See actual verification results. Timed policy tests are replaced by manual verification, failed or missing evidence, hold, authorization and remaining-balance checks. Isolated checks do not cover every deployment, browser or external account. |
| 28 · Delivery | R, E, N, X | One complete APEX ZIP includes both workspaces, backend, frontend, migrations, assets and operating guidance. Verification scripts, fixtures and demonstration seeds are excluded as instructed. No live deployment. |

## Original flowcharts, all nine pages

| Page | Mark | Operator path and branch |
| --- | --- | --- |
| 1 · Complete process | R, E, N, X | Start in Healthcare Create PO. Life splits before acceptance, plans supply immediately and finishes through receipt or resolution. |
| 2 · Setup | R, E, N, X | Verify peer and users. Set lines, hours, suppliers, raw materials, products, BOM and release grants. Quality checks replace duration settings. |
| 3 · Create and confirm | R, E | Validate items and PO identity before submission. Request changes on each line, accept or reject on the original PO and retain approved dates until the replacement is accepted. |
| 4 · Divide by team | N, X | Stable child references group Bakery, Liquid Formula, Powder or additional lines immediately on receipt. No empty children for absent teams. |
| 5 · Raw materials | E, N | Reserve released eligible stock. Record shortages and incoming supply. Inspect receipts, block held or rejected lots and refresh coverage on authorized release. |
| 6 · Plan | N, X | Choose a confirmed item, enter duration, check availability and adjust or confirm. Planner suggestions exclude unavailable periods. Quality may enter an estimate. |
| 7 · Production | N | Start within a confirmed shift, issue actual lots, log problems or interruptions, resume, settle materials and complete a batch. |
| 8 · Quarantine | N, X | Record actual hold start and tests. Correct failed checks through retest or rejection. An authorized person confirms real requirements before release. |
| 9 · Shipment | R, E, N | Stage only released stock. Enforce configured partial approval, record transport and proof, compare actual receipts and resolve discrepancies before full closure. |

## Detailed workflow, all eleven pages

| Page | Mark | Steps and exception paths |
| --- | --- | --- |
| 01 · System setup | R, E, N, X | Existing organizations and users, scoped teams, calendar commitments, product line assignments, BOM versions and test definitions. Missing line or BOM blocks affected work. No product hold-duration rules. |
| 02 · One PO | R, E, X | Create manually or import lines, validate and issue one PO. Correct unresolved products and discuss changes through proposals. Child assignment precedes confirmation. |
| 03 · Three teams | E, N | Per-line orders, production visibility by team, alternate assignment before confirmation, consolidated status for the customer. |
| 04 · Material planning | E, N | Approved requirements, eligible FEFO stock, priority, supplier drafts or customer promises, receipt and release. Remaining shortages stay visible. |
| 05 · Schedule | N, X | Calendar, shifts, external commitments, proposal, adjustment, publication, before and after audit. No invented duration, quarantine finish or shipment date. |
| 06 · Batch records | N | Confirmed slot, reservation check, issue at start, timestamps, exceptions, output, loss, unused material returns and automatic quarantine. Short output leaves demand open. |
| 07 · Quality | N, X | Checklist, test evidence, failures, retest, explicit hold clearance and controlled partial decisions. No automatic earliest release calculation or time exception. |
| 08 · Dispatch | R, E, N | Prepare a full or partial pick, obtain applicable approval, enter carrier and dates, recheck batches and record dispatch. Revise transport ETA with reason. |
| 09 · Receipt | R, E, N | Healthcare warehouse receipt, signed acknowledgement, accepted and damaged counts, missing or disputed balance, proposed resolution and customer decision. Record replacement or return movements through the appropriate existing operation. Settlement itself is a decision. |
| 10 · Exceptions | E, N | Order rejection and revision, supply delays, priority changes, maintenance blocks, reported downtime, failed tests, delivery discrepancies and audit. A human must review changes and arrange physical corrective work. |
| 11 · Controls | R, E, X, Gap | Web access through APEX, workspace separation, signed exchange, role grants, backups and isolated pilot. No Android app or live deployment. Independent laboratory and carrier services remain outside the workflow. |

## Bakery dashboard reference

| Reference element | Mark | Treatment |
| --- | --- | --- |
| Header, language and visual hierarchy | E | Aurora navigation with clear section names, English or Arabic choice, RTL, prominent teal actions and labeled statuses. |
| My orders, update production, ready for delivery | E, N | Assigned order and production links follow grants. Ready-to-dispatch actions require shipping permissions. |
| Current product, quantity, stage and next step | N | Actual authorized records feed task views. The sample biscuit order, quantity, date and branding are reference content only. |
| Narrow screens and shared access | E, Gap | Layouts wrap controls on smaller screens. Dense reports and calendar lanes scroll horizontally to preserve dates and row alignment. Full device and accessibility certification remains outstanding. |

## December 12 change request

| Section | Mark | Trace and qualifications |
| --- | --- | --- |
| 1 · Continue APEX | E | The base is the supplied 0308 Administrator Identity Repair application. Both source PDFs, the original text and the dashboard are traced above. |
| 2 · Three permanent rules | R, E, N, Gap | Existing dispatcher, workspace engines, signed messages and separate migration histories. Local BIGINT identities, foreign keys, indexes and string IDs in new browser payloads. Shared pagination, filtered lists and cache registration. Final operations lock live records. Cache and query measurements have the scope stated in the verification results. Exhaustive performance and browser identity auditing are outstanding. |
| 3 · Explicit changes | E, N, X | Routing and shortages precede confirmation. Master classification replaces the Life general editor. No separate app, mapping editor, standalone BOM, packaging, lead time, product rates, shelf life, mandatory minimum or release timer. |
| 4 · Modules | E | Master and Factory work within APEX navigation. Existing order, procurement and inventory records remain authoritative. Factory Teams manages additional grants. |
| 5 · Finished products | E, N | `masters.py`, `master_excel.py` and Finished Products. Exact item identity, active state, UOM, primary line, alternate lines, versioned requirements. Finished Products and BOM sheets have validation, preview and a review step before approval. |
| 6 · Automatic matching | E, N | `bridge.match_masters`, `bridge.snapshot`, `orders.intake` and `orders.revalidate` retain origins and validate exact code, normalized name and unit. A missing product remains an unclassified PO mirror until an authorized user classifies it. No speculative BOM. Existing Healthcare POs use pieces. A conflicting permanent relationship needs investigation. |
| 7 · Raw materials | E, N | Existing Item, supplier and unit identities with a raw classification. The Life migration widens affected inventory and procurement measures to nine decimal places. Dates come from actual supply data. |
| 8 · Embedded BOM | N | Version and entry records belong to the product. Approval validates active inputs and snapshots conversion data. Superseded versions remain traceable. No inferred conversion between pack and piece. |
| 9 · Lines and teams | N | Three initial lines, additional editable lines, active flag, named team and user grants. Working calendar belongs to the planner. Capacity is optional. |
| 10 · Automatic split | E, N | One local PO with source reference, one stable child per applicable line, one unique work record per PO line. Signed replay and existing assignments are checked before creation. |
| 11 · Material calculations | N | `materials._reconcile` groups active requirements, eligible lot balances, other reservations and supply coverage. The limiting material determines whole pieces. Reservations change after order and stock actions. |
| 12 · Pending procurement | E, N | Generated drafts use existing supplier POs, shortage-source links and canonical cancellation history. They remain pending until authorized placement. Changed demand retires or adjusts unplaced lines. Issued surplus stays visible. Customer-supplied ingredients follow a separate supply plan. |
| 13 · Confirmation | E, N | Order detail supports full, partial or multiple schedules. Each approved revision retains date and quantity history. A further change supplies the complete replacement schedule. A pending change leaves existing approved commitments intact. |
| 14 · Raw receiving | E, N | `material_routes.py` records actual receipt, lot, supplier or customer, warehouse location, optional expiry, holds, adjustments and release. Opening uses manual entry followed by inspection. The raw supplier path uses direct receipt against a confirmed order. |
| 15 · Planner | N | `planning.py` and `planning.html` provide a bounded visual calendar, separate work and agenda pages, dates, conflicts, optional capacity, suggested windows, current delays and Excel. Up to 1,000 matching slots per calendar window. Filter by line or use a shorter view beyond that limit. |
| 16 · Production | E, N | `floor_routes.py`, `production.start`, `production.finish`, `materials.issue` and `materials.consume` control reservations, issues, actuals, unused returns, losses and reasoned correction with batch-to-lot links. |
| 17 · Quarantine | N | `production._inventory` records actual MFG, expiry, location and controlled stock. No eligibility until authorized release. |
| 18 · Quality | N | Product test definitions and batch checks use recorded results, evidence and hold history. `production.decide` validates verification, approver, revision and remaining balances. Rejection reduces usable output and recalculates unmet demand. |
| 19 · Finished inventory | E, N | Batch and allocation views derive quarantine, holds, release, rejection, staging, dispatch and available quantities from controlled positions and decisions. Opening goods are verified before use, even when a prior physical sign-off exists. |
| 20 · Shipments | R, E, N | Existing ready, dispatch and receipt documents remain linked. Transport and decision fields extend those records. Approved partial dispatch and outstanding discrepancies remain visible. Same-day manufacture is supported for eligible production batches. |
| 21 · Healthcare visibility | E | `SIERRA_HEALTHCARE/app/modules/procurement/factory_progress.py` projects approved fields, multiple dates, material status, physical progress and loads on the original PO, home and Excel. Updates depend on delivery of signed messages. |
| 22 · State management | R, E, N | State is recorded at the correct level. The customer projection combines quantities and unresolved discrepancies. Open work, holds and split shipments can coexist. |
| 23 · User access | R, E, N, Gap | See role matrix. Use explicit permissions and test real organization boundaries. The inherited administrator model and one configured Healthcare peer remain constraints. |
| 24 · Dashboards | E, N, Gap | APEX home plus `dashboard.py`, `flow/base.html` and `dashboard.html` display role-filtered actions and actual counts. Existing launcher, shortcuts and office access stay available. Localization and customization are limited to the supported controls. |
| 25 · Reports, evidence, alerts | R, E, N, Gap | See the report index and original sections 21–23. New documents are database-bound, protected and private. Detailed evidence sharing, external email workflows for each factory event and independent file-store selection remain limited. |
| 26 · Setup | E | Follow the release guide and in-product workbook templates. Enter real units, recipes, capacity and tests. Run the first pilot on isolated databases. |
| 27 · Migrations and security | E, N | Life manufacturing tables extend existing records. Historical orders stay outside manufacturing unless explicitly initialized. Initialization filters out previously answered or dispatched orders. Widening measures may hold table locks. Rehearse against backups and size the maintenance window. |
| 28 · Verification | E | See verification results for exact cases, fixtures, substitutions and remaining unverified paths. A local test does not demonstrate cloud performance or physical controls. |
| 29 · Documentation | N | This matrix links original and revised requirements to the implementation. Companion operating and verification notes cover setup, actions, assumptions, recovery and testing. |
| 30 · Delivery | E, X | Package the combined APEX application, dependencies, migrations and guidance. Omit tests and sample production data. No deployment or writes to production are part of delivery. |

## Role mapping

A role describes a combination of grants. View and Edit apply independently. Shipping, production, master editing and release are separate privileges. Use named users and restrict supplier, customer and line scope before admitting new operators.

| Original role | APEX configuration and remaining boundary |
| --- | --- |
| Platform administrator | Existing APEX user and workspace administration. Existing privileged administrator visibility remains. Separate time-limited support access is not added. |
| Customer administrator | Healthcare user administration and approved Procurement access. |
| Customer order user | Healthcare Create PO and Order Requests, with existing order ownership. |
| Customer approver | Healthcare order decision rights under the existing requester rule. A separate delegated approval directory is absent. |
| Factory administrator | Life administration, Factory Teams, Production Lines and selected master grants. |
| Factory order team | Order Requests and Confirmed Orders. |
| Factory planner | Production Planning and applicable order review or revision access. |
| Materials and warehouse | Material Requirements, inventory and applicable supplier grants. Purchasing additionally needs Procurement access. |
| Bakery production | Production plus Bakery line assignment. |
| Liquid Formula production | Production plus Liquid Formula line assignment. |
| Powder production | Production plus Powder line assignment. |
| Quality Control | Quarantine & Quality for checks, investigations and holds. |
| Quality release approver | Quarantine & Quality Edit plus explicit release grant. |
| Shipping | Ready to Dispatch and applicable finished stock and receipt access. |
| Read-only | Grant only View in the relevant modules and line scope. |

## Database crosswalk for original section 20

| Proposed entities | Actual records |
| --- | --- |
| Organizations, relationships, factories, users, permissions and memberships | Existing Life customers, supplier access, workspace identity, user and submodule grants. TeamAccess, Profile and ProductionLine extend this model. |
| Calendars, shifts, exclusions and commitments | LineLimits, Shift, LineBlock, Slot and SlotPart. Other customer commitments use private capacity blocks without customer identifiers. |
| UOM, conversion, supplier, item categories, product assignment and requirements | Existing Item, MeasurementUnit and Supplier plus FactoryItem, ProductionLine, AlternativeLine, UnitConversion, Bom and BomEntry. |
| Purchase orders, order revisions, items, routing, decisions | PurchaseOrder, PurchaseOrderLine, LifeCustomerOrder, SourceLine, Child, Work, Change and Schedule. Existing supplier responses and signed identities remain in use. |
| Material lots, receipts, issues, reservations, shortages and plans | InventoryReceipt, InventoryReceiptLocation, stock activities, RawLot, Requirement, Reservation, RawRequest, Coverage, MaterialUsage and supplier PO lines. |
| Execution, batches, allocations, incidents and checks | Slot, SlotPart, Batch, BatchAllocation, ProductionEvent, CheckDefinition, QualityCheck and QualityDecision. Assignment and state history remain linked by IDs. |
| Release, shipment, POD and discrepancies | Canonical ready, dispatch, dispatch batch, inbound receipt and signed receipt records with Load, LoadLine and lot picks. |
| Evidence, comments, preferences, notifications and events | Document, Profile, work and batch remarks, existing APEX notifications, audit events and signed inbox and outbox. Excel validation uses a bounded preview. It does not create a permanent import-job table for every preview row. |

## Reporting index for original section 21

| Requested information | Where to look |
| --- | --- |
| Customer orders, open items, requested versus approved dates and pending decisions | Healthcare Order Requests, the existing PO preview, home counters and manufacturing Excel export. |
| Customer progress by line, delayed or at-risk work, upcoming shipments, discrepancies and outstanding balances | Healthcare PO line details and progress export with active, review, risk, upcoming or completed filters. |
| New, unassigned, revised and confirmed production items | Life Order Requests, Confirmed Orders and order history. Filter by item, line, customer reference or status. |
| Production calendar, capacity and existing commitments | Production Planning shows free minutes, availability, changeover, explicit blocks, slots and conflict markers. The planning workbook includes schedule, per-order allocations and line availability. |
| Material demand, existing allocations, available stock, missing supply and procurement | Material Requirements, raw lots, incoming supply and existing Pending Orders or Open Orders. The sum of incoming and unplaced demand is separate from physical availability. |
| Batches, output, actual material consumption, variance, waste, downtime and incidents | Production and batch history, source-lot usage and actual-versus-planned output. |
| Quarantine, failed tests, pending checks, evidence, holds, release review | Quarantine & Quality filters and decision history. A review candidate still needs a manual release decision. |
| Released stock, selected batches, shipment progress, disputes and balances | Finished Goods, Ready to Dispatch and detailed trip and receipt records. |
| On-time and delayed work, changes and traceability | Compare planned and actual slots, the late filter, customer due dates, batch and lot relationships, change history and authorized audit events. |

## Acceptance crosswalk for Prompt section 27

| Original item | Mark | Verification target |
| --- | --- | --- |
| 1 · Create one PO | E | One customer document with eligible products from all three lines. |
| 2 · Assign teams | N | Child count matches distinct configured lines. Replayed deliveries preserve identifiers. |
| 3 · Unknown products | N | Unclassified or invalid item stays in setup with no speculative material demand. |
| 4 · Shared stock | N | A second work requirement cannot allocate material already reserved for higher priority work. |
| 5 · Shortages | N | Check per-material decimal deficit, limiting whole pieces and supplier draft totals. |
| 6 · Held or expired lots | E | Recalculate supply on a hold or release and revalidate every issue against the current date. |
| 7 · Double-booking | N | Attempt a conflicting confirmation, changeover and blocked maintenance start. |
| 8 · Parallel lines | N | Confirm the same time on distinct lines. |
| 9 · Proposed date | E | Confirm the earlier approved customer date stays in force until a signed decision. |
| 10 · Hold condition | X, N | Check recorded verification and active holds. Elapsed time has no release effect. |
| 11 · Tests | N | Block pending and failed checks or missing required evidence. Verify retest and explicit hold clearance. |
| 12 · Unauthorized release | N | Deny a Quality or production user missing the explicit release grant. |
| 13 · Unreleased shipment | E | Select only released, eligible allocations. Verify a subsequent hold blocks dispatch. |
| 14 · Partial shipment | E | Remaining balances and unresolved discrepancies keep the parent open. |
| 15 · Excess shipment | E | Refuse picks above the allocation or confirmed balance and block duplicate dispatch. |
| 16 · Customer access | R, E | Check original PO ownership, decision rights and private document access. |
| 17 · Factory access | R, E | Review both supplier boundaries and line assignments. Test each configured account combination. |
| 18 · Audit | E | Inspect schedule and reservation changes in Change history with actor, timestamp, reason and values. |
| 19 · Traceability | E | Change a master and approve a replacement BOM. Verify a previous work item keeps its earlier version and relationships. |
| 20 · English and Arabic | E | Exercise language change, field direction, date and quantity display and confirmation controls on actual devices. |

The additional clean-database, pilot, screen-size, startup and loading-state checks belong to release verification. Do not treat the targets in this table as a pass count.
