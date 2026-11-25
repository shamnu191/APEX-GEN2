# APEX GEN2 0220 — Existing-PO confirmation and reference presentation

Use **[START_HERE_0220.md](START_HERE_0220.md)** for this complete local release based on 0219.

- Add items to an already placed external-supplier PO and use **Confirm Quantity** immediately, with no amendment email or separate issue step.
- Documented stuck additions regain the normal action; previous confirmations and Factory departmental ownership remain intact.
- Fully cancelled item re-addition and Full PO Ready with **Apply Ready Date**, editable quantities and separate staging records are preserved.
- Historical and new Inventory labels display **INT**; Operations Holdings display **OH**; Warehouse remains **WHH**. Stored references, current generators, counters and canonical IDs are unchanged.
- **275 selected tests passed**, including ten new 0220 cases. See [implementation report](IMPLEMENTATION_REPORT_0220.md) and [actual verification](docs/verification_0220/TEST_RESULTS.md).
- No new migration or runtime dependency. Independent Healthcare/Life databases, existing ASN allocation and DigitalOcean-compatible configuration are retained.

Local development only. Nothing was deployed. Earlier notes below are historical and superseded where they describe amendment email gating or future-only reference changes.

---

# APEX GEN2 0219 — Procurement, Ready to Ship and References

Use **[START_HERE_0219.md](START_HERE_0219.md)** for this complete local release based on 0218.

- Issued amendment lines have working **Confirm Quantity** actions in Pending Orders; unissued lines expose the existing supplier issuance workflow.
- Fully cancelled, reconciled Items may be re-added as new PO lines with original history preserved.
- **Full PO Ready** prepares eligible quantities across pages with one Ready Date, editable selections and canonical review/confirmation.
- New Inventory references use **INT**; Operations Holding uses **OH**; Warehouse Holding retains **WHH**. Historical references remain valid.
- **265 selected checks passed, including all 20 new tests.** Scope and limits: [implementation report](IMPLEMENTATION_REPORT_0219.md) and [test evidence](docs/verification_0219/TEST_RESULTS.md).
- No new migration or runtime dependency. Sierra Life source, independent databases and DigitalOcean-compatible configuration are retained.

Local development only. Nothing was deployed. Earlier notes below are release history.

---

# APEX GEN2 0218 — Expired Inventory and ASN Staff Access

Start with **[START_HERE_0218.md](START_HERE_0218.md)**. This complete local application continues from **APEX_0217_Inventory_Holding_Corrections_Complete.zip**.

- Normal Inventory on-hand, location/batch quantities, stock exports and current-stock analytics exclude expired batches server-side. Item Analysis retains expired-only Items at zero operational stock.
- Expired Stock retains actual physical quantities/locations until authorized clearance, with All as the default filter. Existing Holding and allocation ownership/history remain intact.
- Authorized ASN Staff can create eligible Active PO lines across Areas without a Sales profile; manual and Excel share explicit permissions, exact text identifiers and canonical remaining-quantity validation.
- One ASN parent and scoped Sales Delivery Schedule viewing are preserved. Physical allocation remains a separate authorized FEFO action.
- **No new migration or runtime dependency.** Sierra Life and DigitalOcean-compatible configuration remain unchanged.
- Actual latest results: **464 passed, 7 reproduced pre-existing legacy reset failures, 10 existing skips, 0 errors**. All **37 new cases passed**. See the [implementation report](IMPLEMENTATION_REPORT_0218.md) and [test evidence](docs/verification_0218/TEST_RESULTS.md).

Local development only. Nothing was deployed. Earlier notes below are retained release history; use the 0218 guide for this package.

---

# APEX GEN2 0217 — Inventory and Stock Holding Corrections

Start with **[START_HERE_0217.md](START_HERE_0217.md)**. This is the complete local application continued from **APEX_0216_Expired_Stock_Holdings_ASN_Complete.zip**.

- Expired lots are unavailable immediately by business date; Expired Stock now opens with All selected.
- Warehouse Holdings physically use Holding Area. New Operations Holdings reserve stock in place. Both remain indefinite.
- Unified Held Stock includes active manual and Sales response physical reservations once. The separate three-day Sales response workflow and Sales PO demand calculations are preserved.
- New Inventory **Item Booked/Hold Report**, scoped reference details/creators/history and Excel; corrected four-column Operations Item selector.
- Reviewed, authorized physical reconciliation for historical relocated Operations Holdings; no automatic migration of their physical stock.
- Apply Healthcare-only migration **20261124_0217_inplace_holds**. Sierra Life and DigitalOcean-compatible configuration remain unchanged.
- Actual latest results: **427 passed, 7 reproduced pre-existing legacy reset failures, 10 legacy skips, 0 errors**; all **32 new cases passed**. See the [implementation report](IMPLEMENTATION_REPORT_0217.md) and [test evidence](docs/verification_0217/TEST_RESULTS.md).

Local development only. Nothing was deployed. Earlier notes below are retained release history; use the 0217 guide for this package.

---

# APEX GEN2 0216 — Expired Stock, Holdings and ASN Booking

Start with **[START_HERE_0216.md](START_HERE_0216.md)**. This complete local application continues from **APEX_0215_Operations_Stock_Holding_Complete.zip**.

- Warehouse and Operations physical Holdings remain indefinite, physically accounted for and excluded from Available. The separate three-day requester-response hold retains its canonical deadline and server-side expiry.
- Inventory → Expired Stock provides exact-lot visibility, authorized physical clearance, history and Excel export. Held Stock is visible separately from Sales PO On Hold.
- Operations → ASN Booking provides manual and six-column Excel creation, one parent per ASN, FEFO allocation, optional dates, five statuses, Delivery Schedule integration and Sales Area access.
- Apply the Healthcare-only **20261123_0216_expired_asn** migration using the local guide. Sierra Life source and the two-database architecture remain unchanged.
- Actual verification: **395 passed, 7 known pre-existing legacy reset failures, 10 legacy skips, 0 errors** across latest distinct cases; all **51 new 0216 cases passed**. See the [implementation report](IMPLEMENTATION_REPORT_0216.md) and [test results](docs/verification_0216/TEST_RESULTS.md) for evidence and limits.

Local build only; not deployed. Use the 0216 guide for this package. The notes below are retained release history.

---

# APEX GEN2 0215 — Operations Stock Holding

Start with **[START_HERE_0215.md](START_HERE_0215.md)**. This complete local build continues from the supplied **APEX_0214_Sales_PO_Template_Fix_Complete(2).zip**.

- New **Sierra Healthcare → Operations → Stock Holding**: Item → Required Quantity → FEFO location/batch selection → Review & Confirm.
- Live required/selected/remaining counters, multi-item drafts, physical Holding integration, release/cancel/authorized transfer, history and Excel export.
- Uses the existing canonical Warehouse Holding ledger and Inventory movement services. The original Warehouse workflow remains available.
- Healthcare-only migration **20261123_0215_ops_holding** and independent Operations permissions are required. Sierra Life and existing DigitalOcean configuration are retained.
- Local build only; not deployed. See **[IMPLEMENTATION_REPORT_0215.md](IMPLEMENTATION_REPORT_0215.md)** and **[verification](docs/verification_0215/TEST_RESULTS.md)**.

---

The following notes are retained release history; use START_HERE_0215 for this build.

# APEX GEN2 0214 — Current Sales PO Excel template

Start with **[START_HERE_0214.md](START_HERE_0214.md)**. This complete local application continues from the supplied **APEX_0213(1).zip**.

- The approved 37 Sales PO columns remain intact; **PO Status** is the final column **AL**, immediately after **AK — Penalty Description**.
- Template download, legacy generation entry point, importer and export share the current contract. The downloaded workbook is validated before serving.
- Upload instructions, template styling, typed cells, dropdowns and cache handling are corrected.
- Existing Delivery Mode / Facility Name / Facility Type / DOE / Penalty / partial-update / PO Status business rules are preserved.
- No new migration, no deployment, and no business-data changes. Separate Healthcare/Life databases and the existing DigitalOcean-compatible configuration remain intact.

See **[IMPLEMENTATION_REPORT_0214.md](IMPLEMENTATION_REPORT_0214.md)** and **docs/verification_0214/** for actual test results and limitations.

Everything below is historical release documentation; its earlier heads, template counts and test totals describe those earlier releases.

---

# APEX GEN2 0212 — Sales Order fields and customizable queue cards

Start with **[START_HERE_0212.md](START_HERE_0212.md)**. This complete local application continues from the supplied **APEX_0211.zip**.

- Sales Order previews and cards use canonical **Delivery Mode**, **Facility Name** and effective line **Schedule Date**.
- My Profile → Side Card Customization accepts any one to three supported fields; **Reference / PO Number is optional**.
- Field order and independent percentage widths control both Live Preview and actual queue cards.
- Status remains a separate final badge; the compact card height and queue panel proportions are preserved.
- Saved layouts survive search/pagination updates, refresh and application restart through the existing per-user/workspace preference store.
- Existing Excel upload/partial-update rules, Sales quantities, inventory and other business workflows remain unchanged.

**No new migration.** Healthcare remains at `20261122_0209_facility_name`; independent Life remains at `life_0011_proposal_terms`. All 480 migration-integrity entries verify, and all 1,043 Life files and both Sales PO workbooks are unchanged from APEX 0211.

**Executed verification:** 114 selected Python/Flask/PostgreSQL cases and 46 existing JavaScript DOM cases passed. The new integration suite also executes 33 embedded DOM/controller assertions against actual Flask-rendered HTML. Native Chromium launch was blocked by the environment; native desktop/tablet/mobile geometry is not certified. Twelve optional native geometry cases are included but were only collected, not executed.

See **[IMPLEMENTATION_REPORT_0212.md](IMPLEMENTATION_REPORT_0212.md)**, **[tests/README_0212.md](tests/README_0212.md)** and **docs/verification_0212/** for findings, commands, evidence and limits.

Local development only. No production business database was accessed and nothing was deployed. Existing two-database and DigitalOcean-compatible configuration is retained.

Everything below is **historical release documentation**; its earlier heads and test totals describe those earlier releases.

---

# APEX GEN2 0210 — Line-by-line supplier confirmations

Start with **[START_HERE_0210.md](START_HERE_0210.md)**. This complete local application continues from the attached **APEX_0209.zip**.

- A partially confirmed Procurement PO stays in **Pending Orders** until every required line response and purchaser decision is resolved.
- The same canonical PO can appear in **Open Orders**, with only eligible accepted operational lines.
- Later line confirmations preserve earlier answers, remarks, ordered quantities and movement history.
- Selected-line permissions, retry identity, real concurrent updates and transaction rollback are enforced by the existing confirmation service.
- Compact per-line Confirm controls, counts, badges, filters and previews stay synchronized.
- Read-only **Confirmation Diagnostic** exposes historical queue misclassification and ambiguous evidence without fabricating confirmations.
- Canonical Open/detail/Excel balances include cancellations, legacy dispatches, receipts and approved Factory excess.

**No new migration.** Healthcare remains at `20261122_0209_facility_name`; independent Life remains at `life_0011_proposal_terms`. All 480 recorded migration-integrity entries verify. All 1,043 Life files and the existing 37-column Sales PO template are unchanged.

**Executed verification:** 148 unique Python/Flask/PostgreSQL cases and 188 current JavaScript DOM cases passed. Native Chromium could not launch in this environment. The report also records 35 obsolete historical test failures reproduced on 0209 and two incorrectly invoked helper entrypoints from an initial wildcard probe; it does not claim the entire historical test archive passes.

See **[IMPLEMENTATION_REPORT_0210.md](IMPLEMENTATION_REPORT_0210.md)**, **[tests/README_0210.md](tests/README_0210.md)** and **docs/verification_0210/** for findings, commands, evidence and limits.

Local development only. No real business database was accessed, no real stock was moved, no supplier email was sent and nothing was deployed. Retained DigitalOcean-compatible configuration is included without deployment changes.

Everything below is **historical release documentation**. Its earlier heads, features and test totals describe those earlier releases.

---

# APEX GEN2 0208 — Transfer Out navigation and delivery status

Start with **[START_HERE_0208.md](START_HERE_0208.md)**. This complete local
application continues from the attached **APEX_0207.zip**.

- Fixed the missing Transfer Out controller on the Operations delivery route.
- Valid prepared deliveries open Step 2 with their locked approved stock;
  genuinely missing delivery locations receive actionable Step 1 correction.
- Ordinary Continue, Back, Review and final confirmation retain the existing
  Transfer Out service and stock protections.
- Shared effective Delivered status and green badges across Sales requests,
  Warehouse requests and Delivery Schedule; partial fulfillment stays distinct.
- Pending and Delivered filters remain available after facet refresh.
- Existing compact previews, five-column comparison, inline item identity,
  collapsed batches, location privacy and live response coverage are retained.
- The Delivery Request PO selector includes the retained 0207 opening Delivered
  Quantity in its canonical remaining balance.

**0208 adds no migration.** Healthcare stays at
`20261122_0207_opening_delivery`; Life stays at `life_0011_proposal_terms`.
All 1,043 Sierra Life files and all 478 migration-directory files are unchanged;
all 478 recorded migration-integrity entries verify.

**Actual selected verification:** 474 Python/Flask/PostgreSQL/Jinja
checks passed with 13 skips; 146 JavaScript/DOM checks passed. Twelve
skips are the new native-browser cases, which could not run in this environment;
one is an optional obsolete-archive replay. Native layout is not certified.
See **[IMPLEMENTATION_REPORT_0208.md](IMPLEMENTATION_REPORT_0208.md)**,
**[tests/README_0208.md](tests/README_0208.md)** and **docs/verification_0208/**.

Local development only. No real business database was accessed, no real stock
was moved and nothing was deployed. Keep the existing separate Healthcare and
Life database configuration. The full source, migration histories, update tools
and existing deployment configuration are retained.

Everything below is retained **historical release documentation**. Its older
heads, feature descriptions and test totals describe those releases.

---

# APEX GEN2 0206 — Delivery Request and Delivery Schedule review screens

Start with **[START_HERE_0206.md](START_HERE_0206.md)**. This complete local
release continues from **APEX_0205.zip**, including its corrected Sales PO
36-column Download Template.

- Coverage inside Sales **Review & Decide** and Warehouse **Review & Send**.
- One actual five-column requested/proposed comparison in Sales, Warehouse and
  DRQ-linked Delivery Schedule right previews, including all authorized items.
- Canonical PO numbers, separate Hospital/Destination and Delivery Location,
  and new optional destination capture with audit and Transfer Out persistence.
- Compact scoped Aurora layout, inline item name/code and expandable batches.
- Requester-safe source-location privacy and retained shared delivery actions.

**New Healthcare head:** `20261122_0206_drq_location`. It adds one nullable
request destination column without backfill or stock changes. Independent
Life remains `life_0011_proposal_terms`. All 474 previous migration files and
all 1043 Life files remain unchanged.

**Actual selected verification:** 330 Python/Flask/PostgreSQL/Jinja checks
passed, one optional historical case skipped; 136 JavaScript/DOM checks passed.
The 19 new native-browser cases were collected but not executed because Chromium
could not create its process socket. Native desktop/tablet/mobile geometry is
not certified. See **[IMPLEMENTATION_REPORT_0206.md](IMPLEMENTATION_REPORT_0206.md)**,
**[tests/README_0206.md](tests/README_0206.md)** and **docs/verification_0206/**.

Local development only. No user business database was accessed and nothing
was deployed. Preserve the existing two-database configuration and use the
reviewed local migration instructions before starting against existing data.

Everything below is retained **historical release documentation**. Its older
heads, feature descriptions and test totals describe those releases.

---

# APEX GEN2 0204 — Sales PO export, Facility Types, DOE and penalties

Start with **[START_HERE_0204.md](START_HERE_0204.md)**. This complete local release continues from **APEX_0203.zip** and implements the latest attached Sales PO specification and revised 36-column workbook.

- Exact **PO** worksheet with **36 columns A:AJ**, one PO Type, typed quantities/dates and preserved identifier text.
- **Healthcare → Master Data → Facility Types**, with permissions, audit and active/inactive control.
- **NUPCO WH / HOSPITAL WH** Delivery Mode and Facility Type assignment in existing PO create/edit/approval workflows.
- **DOE & Penalty History** from Sales PO line details: authorized DOE posting/reversal, immutable history, descriptive penalties/corrections and shared remaining quantities.
- Weighted DOE difference, actual DOE value, current business Update Date and one export row per canonical PO line.
- The existing **Admin → Remove Items from Inventory** button and its email-independent transaction remain included.

**New Healthcare revision:** 20261122_0204_sales_doe. Independent Life remains life_0011_proposal_terms. The additive migration does not post DOE, modify historical PO quantities or remove inventory. The existing local updater and two-database architecture remain intact.

The full report is **[IMPLEMENTATION_REPORT_0204.md](IMPLEMENTATION_REPORT_0204.md)**. Actual verification: **550 passing Python/Flask/PostgreSQL tests**, one optional historical-controller case skipped, and **103 passing JavaScript DOM/controller checks**. Migration integrity verified **474 files**, with all **470 prior files unchanged**. Native Chromium could not start in this environment; desktop/tablet/mobile visual behavior is not certified. See **[tests/README_0204.md](tests/README_0204.md)** and **docs/verification_0204/** for scope and commands.

Local development only. No user database was accessed, no real inventory was removed and nothing was deployed. Nonblank Delivery Mode/Facility Type Excel edits require the validated PO editor; the revised export is a report, not an unrestricted transaction upload template.

Everything below is retained **historical release documentation**. Its older heads, feature descriptions and test totals describe those releases.

---

# APEX GEN2 0203 — Remove Items from Inventory

Start with **[START_HERE_0203.md](START_HERE_0203.md)**. This complete local release continues from **APEX_0202.zip** and adds **Sierra Healthcare → Admin → Remove Items from Inventory**.

- Item-level search, multi-selection, persistent selection, required remarks and one authoritative confirmation.
- Transactional removal across selected Items' current batches/locations, selective commitment releases and stale-draft protection.
- Existing Item Master, receipts, shipments, completed deliveries and audit history preserved; new receiving remains available.
- Stock removal commits independently of email delivery, with separate failure logging and notification retries.
- Fresh-stock reselection through existing Booking, Warehouse response and Auto Allocation workflows.

**New Healthcare schema revision:** `20261122_0203_item_removal`. Independent Life remains at `life_0011_proposal_terms`. Read the local migration instructions before starting this release. Applying its schema never removes stock.

The current report is **[IMPLEMENTATION_REPORT_0203.md](IMPLEMENTATION_REPORT_0203.md)**. Commands and evidence are in **[tests/README_0203.md](tests/README_0203.md)** and `docs/verification_0203/`. No real inventory operation or deployment was performed. UI state/controller tests passed; native browser geometry is not certified.

Everything below is retained **historical release documentation**. Its migration heads, feature descriptions and totals describe those earlier releases.

---

# APEX GEN2 0202 — Delivery Request and Schedule improvements

Start with **[START_HERE_0202.md](START_HERE_0202.md)** for this complete local
release, built from **APEX_0201.zip**. The current implementation report is
**[IMPLEMENTATION_REPORT_0202.md](IMPLEMENTATION_REPORT_0202.md)**.

- Live Available Stock Coverage and Warehouse Response Coverage, with shared
  calculations and explicit unknown-equivalence states.
- Compact Sales, Warehouse and Delivery Schedule previews; full details retain
  the five-column requested/proposed comparison and expandable batches.
- Canonical, permission-aware **View Request** links and schedule return paths.
- Shared **Delivered** and **Cancelled** actions, synchronized request/schedule
  outcomes, duplicate protection and transactional stock handling.
- Validated Transfer Out **Step 2** initialization from approved request data.

**No new migration.** Healthcare remains at `20261121_0200_business_reset` and
independent Life at `life_0011_proposal_terms`. The 0201 migration repair and
existing safe updater are retained. No real database/reset/deployment was used.

Executed tests and limitations are recorded in `docs/verification_0202/` and
[tests/README_0202.md](tests/README_0202.md). Native browser execution was blocked
before page assertions; native desktop/tablet/mobile layout is not certified.

Everything below is retained **historical release documentation**. Its migration
counts, feature descriptions and test totals describe those earlier releases,
not new actions or verification performed for 0202.

---

# Historical 0197 release notes — Inventory & Operational Reset

Start with **[START_HERE_0197.md](START_HERE_0197.md)**. This is one complete
application release continuing from **APEX_0196.zip**, implementing the revised
two-mode Healthcare administration request. Older release documents below are
historical; the 0197 guide, report and migration head apply to this package.

## Current release

- **Admin → Inventory & Operational Reset**, restricted to active central ERP
  administrators with backend checks on every endpoint.
- Two mandatory, initially blank modes: **Inventory Only Reset** and
  **Complete Healthcare Operational Reset**.
- Read-only diagnostics, exact impact/protected-dependency references, item-specific
  stock summaries and complete Excel preview/report exports.
- Mandatory full PostgreSQL backup with actual isolated restore/content verification,
  current database identity, fresh administrator password and exact typed phrase.
- One atomic maintenance service, concurrency locks, stale-snapshot rejection,
  rollback/failure audit, idempotent retry and truthful authoritative results.
- Inventory Only preserves historical evidence and zeroes all canonical physical
  positions with explicit reset adjustments. Complete Operations clears the
  reviewed transaction graph, retaining masters, protected Procurement/financial
  data, integration evidence and permanent Admin audit.
- Source/replay guards prevent old receipts, imports and delayed transactions from
  recreating stock. Valid new receiving, placement, Sales Orders and Bookings work.

One application and two independent PostgreSQL business databases remain:
`DATABASE_URL` → Healthcare `defaultdb`; `SIERRA_LIFE_DATABASE_URL` →
`apex_sierra_life`. Sierra Life source and business data are outside this reset.
The Aurora global shell and Module Launcher are preserved; no sidebar is added.

**New Healthcare migration:** `20261121_0197_inventory_reset`, under both retained
profiles. It creates metadata/guards only; it never performs a reset. Life remains
at `life_0011_proposal_terms`. All 456 migration files pass integrity verification.

## 0197 documentation and verification

- [IMPLEMENTATION_REPORT_0197.md](IMPLEMENTATION_REPORT_0197.md): authority,
  scopes, protected dependencies, security, transactions, actual test results and limits.
- [START_HERE_0197.md](START_HERE_0197.md): local migration preview/apply and Admin flow.
- [docs/INVENTORY_RESET_BACKUP_0197.md](docs/INVENTORY_RESET_BACKUP_0197.md): actual
  full dump/restore verification, private evidence and authorized recovery boundaries.
- [tests/README_0197.md](tests/README_0197.md): reproducible isolated test commands.
- `docs/verification_0197/`: sanitized final evidence and source preservation.
- `RELEASE_MANIFEST_0197.json`: complete package file hashes.

Executed: **419 passing Python/Flask/PostgreSQL tests**, one skipped retained
native-browser case, and **96 passing DOM/CSS checks**. The backup suite was rerun
with four fresh application-process startups, verifying zero stock after both
modes and only the new 100-unit batch after receiving. Tests used disposable local
databases exclusively. No native visual/browser pass is claimed. Windows ACL,
managed-provider infrastructure and production-scale load remain untested.

No user's real database was accessed or reset. Nothing was deployed or pushed.
Protected financial/Procurement dependencies and unreviewed schema changes
intentionally block the complete mode; there is no force-delete or backup bypass.

---

# Historical 0196 release notes — retained

Start with **[START_HERE_0196.md](START_HERE_0196.md)**. This is one complete
application release continuing from **APEX_0195.zip**. The 0196 change is limited
to Sierra Healthcare Delivery Request presentation.

## Included changes

- Requested and proposed items display **Item Name - Item Code** in one inline
  text element, in the same cell. There is no separate code sublabel, row or column.
- Exactly five columns: **Requested Item**, **Requested Quantity**, **Warehouse
  Proposed Item**, **Proposed Quantity**, **Batch Details**.
- Scoped Aurora borders, compact padding, aligned quantities and 27/13/33/13/14
  column proportions, with internal horizontal scrolling.
- One requested item with several proposals uses real requested-side rowspans.
  Multi-original Group Replace uses independent lists without fabricated matches.
- Batch details start collapsed. All batches, dates and quantities remain
  available. Internal Warehouse locations are absent from Sales output.
- Shared presentation across requester preview/detail, Warehouse View Request,
  prepared response, Review & Send and draft preview.

Add/Edit/Remove, preparation state, original/replacement permissions, approvals,
FEFO, stock calculations, requested/confirmed dates and Delivery Schedule are
unchanged. Remaining Eligible Quantity remains the Warehouse PO requirement
balance. Original PO Quantity is not restored to preparation tables.

Seven existing presentation files changed and two presentation files were added.
All production Python, existing migrations/stylesheets, Sierra Life source,
global Aurora layouts and deployment configuration are byte-identical to 0195.
No existing source file was removed.

## Databases and migrations

| Workspace | Configuration | Business database |
| --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

**0196 adds no migration.** An installation current at 0195 keeps Healthcare
`20261120_0195_drq_timing` and Life `life_0011_proposal_terms`. All prior
histories and the 0193 migration-width repair remain included. Older schemas
still require the applicable retained migrations; see the local start guide.

## Documentation and executed verification

- [IMPLEMENTATION_REPORT_0196.md](IMPLEMENTATION_REPORT_0196.md): verified findings,
  changes, source preservation, executed tests and remaining limits.
- [START_HERE_0196.md](START_HERE_0196.md): local installation and migration guidance.
- [tests/README_0196.md](tests/README_0196.md): setup, commands and test matrix.
- `docs/verification_0196/`: final JUnit, DOM/CSS, real HTTP/PostgreSQL evidence
  and protected-source hashes.
- `RELEASE_MANIFEST_0196.json`: exact complete-package inventory and SHA-256 hashes.

Final combined runs passed **238 Python/HTTP/PostgreSQL checks** and **84 DOM/CSS
checks**, with zero failures or skips. All **450 migration files** pass integrity
verification. Tests cover the new presentation and retained stock, approval,
transaction, retry, date, Celiac, report, schedule and migration behavior.

**Native browser visual tests were not executed:** the supported environment
denied local app access. Six portable 0196 browser cases are included, but
desktop/tablet/mobile geometry, pixel alignment and real keyboard/touch behavior
are not recorded as passed. DOM/CSS checks have no native layout engine. Backend
authentication uses seeded principals, not an interactive sign-in walkthrough.

Local development only. No deployment, Git push or change to your business
databases was performed. Existing DigitalOcean-compatible configuration remains.
Older release documents are historical; use the 0196 guide for this package.
