# Local setup and update — APEX GEN2 0308

## Build 0308 — Administrator identity review

No new migration is required from fully migrated 0307. Use `python -m tools.admin_identity_repair status --admin-id 1 --all` to inspect the active Administrator bindings and follow [the reviewed 0308 procedure](docs/ADMIN_IDENTITY_REPAIR_0308.md). Never confirm ambiguous historical ownership. No automatic data change occurs at deployment.

## Build 0307 — global identity repair review

From 0306 apply Life migration `life_0022_retired_actors` through the existing reviewed gate. Healthcare has no new revision. Preserve both database identities and all existing migration history. Use [the 0307 repair guide](docs/IDENTITY_REPAIR_0307.md) to scan all stale bindings and review retirement; no grant is transferred or account automatically retired by deployment. Validate on staging first.

## Build 0306 — reviewed user identity repair

From fully migrated 0305 apply only the new Life revision `life_0021_identity_repair` using the existing migration gate. Healthcare has no new revision. Back up both databases, verify the upgrade and read-only reciprocal pairing on a staging copy, and follow [the identity repair guide](docs/IDENTITY_REPAIR_0306.md). Do not repeat the Factory transition, reset accounts or transfer historical grants.

Use this complete application in a clean folder. Preserve the existing local
configuration and user uploads. Apply only pending revisions through the
existing independent database histories.

## Build 0305 — pairing repair and required forward migrations

From fully migrated 0304, apply one new revision in each independent database: Healthcare `20261211_0305_pairing_repair` and Life `life_0020_pairing_repair`. Use the existing reviewed local update process or DigitalOcean PRE_DEPLOY migration gate. These migrations add durable BIGINT repair receipts and targeted outbox indexes; they do not create or change peers.

Run `python -m tools.pairing status` from the configured application root. If pairing needs repair, follow [the signed plan/apply procedure](docs/PAIRING_REPAIR_0305.md). Review both actual UUIDs and the exact old/new peer records. Do not repeat the Factory history transition, reset permissions, rotate keys or invent an identity. Afterwards reload Saved Access or retry its existing pending operation.

The strict read-only check is `python -m deploy.predeploy_gate --check --require-pairing`. Normal startup emits precise pairing warnings while retaining administrator access to the repair tooling. This build adds no Python dependency and retains the existing one-application/two-database configuration.

## Build 0304 — required forward migrations

From a fully migrated 0303 installation, Healthcare has two new revisions and Life has one. The new heads are `20261210_0304_business_cache` and `life_0019_business_cache`. Use the existing `tools/database.py` preview/apply workflow or approved updater. The deployment gate now verifies actual cache tables, BIGINT keys, constraints, indexes and enabled/deferred triggers; an Alembic head alone does not prove the contract.

Both PostgreSQL connections, shared login and signed pairing stay unchanged. Cache staging and revision metadata live inside their own existing workspace database. No business quantities, existing IDs or user grants are reset. No new Python package or external service is required.

After updating, enable **Business Data Cache** under My Profile on each trusted workspace/device and choose the maximum local capacity (50 MB default). This opt-in stores only requested authorized display records. Logout clears private records; unavailable storage safely uses online reads. The cache never permits offline business writes.

The architecture/exclusion list and measured verification are in `docs/BUSINESS_DATA_CACHE_0304.md` and `docs/PERFORMANCE_0304.md`. This source ZIP has been checked with isolated PostgreSQL and Chromium; it does not certify that your deployed databases have already applied the new revisions.

## Build 0301 — Sales PO entry

Apply Healthcare revision `20261210_0301_approval_area` to preserve per-line
Area on Sales approval requests. The existing Sierra Life head is unchanged.

## Build 0297 — invoice workflow correction

Historical and newly created invoices now use the same current-action reference,
status, receipt and payment rules. Celiac, Low Protein and Gluten Free tenders
retain their own PO Types and share the RGR workflow. Legacy ASN dates do not
block their Proforma ASN updates. Actual ASN and mixed-invoice dependencies
remain enforced.

Historical physical exemptions and existing document/payment evidence remain
separate. No retrospective stock movement or manual invoice resave is needed.
This build adds no migration or dependency. Keep the existing migration gate;
Healthcare head remains `20261209_0296_e_inv_number` and Life head remains
`life_0018_user_access`.

## Build 0296 — continuous invoice entry and bilingual invoice PDF

Sierra Healthcare Invoice Creation opens with **Create Invoice**, followed by
**Create Against Active Booking**. Both retain the existing authoritative
creation and booking services. The optional **E-Inv Number** is an external
reference of 1–21 digits stored as text, including leading zeros; it does not
replace NUPCO references or prove electronic-invoice issuance.

After a successful commit, the creation screen resets the invoice-specific
fields in the current mode and presents the actual last-created invoice's View
and Download actions. Failed submissions retain the draft; the existing action
receipts protect retries from duplicate creation.

The requested A4 bilingual PDF uses the fixed Alasgmary Trading Company seller
profile and the saved invoice's facility, city, item and financial information.
Arabic fonts and rendering resources are included. Missing city, batch or
fiscal data is not fabricated; an unverified fiscal document is identified as
an invoice preview. Existing record scopes, invoice View/Edit permissions,
financial calculations and inventory workflows remain authoritative.

Apply Healthcare revision `20261209_0296_e_inv_number` through its existing
local or cloud Alembic history before running this build. Sierra Life remains
at `life_0018_user_access`; no Life business functionality or schema is changed.
Install the pinned dependencies using the existing setup/update process.

Build 0295 replaces ordinary permission activity rows and the Factory Account
toggle with one workspace-specific submodule matrix in User Access. View is
read-only; Edit includes the submodule's ordinary activities. Existing mixed
rights remain marked for review until explicitly changed. Save Access reports
Healthcare and Life results independently; use Retry for a pending Life update.
Account roles and record scopes remain separately protected.

For installations older than 0295, the existing migration process also applies
the pending Healthcare revision `20261209_0295_user_access` and Life revision
`life_0018_user_access`. They retain existing login identities and activity
history while adding permanent local submodule grants and versioned access
synchronization. Do not reset or recreate either database.

Build 0294 corrects Celiac Unable to Supply preparation. Use the line action to
confirm a full or partial shortage, edit its reason, or undo it. Existing stock
allocations remain intact. Existing database structures store the new decision
metadata; no new migration is introduced. Continue running the existing migration
gate so installations behind the bundled Healthcare and Life heads are updated.

Build 0293 adds explicit Shipment Arrival Location during Sierra Life port
clearance and a dedicated destination correction before arrival. Healthcare
destinations use signed item verification, authorized mapping/creation and the
existing Healthcare Warehouse Receipt process. Unresolved mappings remain
visible and do not block actual clearance; all items must pass verification
before warehouse arrival. Destination changes are fenced by a versioned source
authorization and lock as soon as arrival is authorized. Retrying a pending
arrival preserves its original operation, date and warehouse.

Sierra Life Item Master now uses four business fields and an internal canonical
Unit of Measurement catalog. Standard units and inline Custom Unit creation are
available only within Add/Edit Item. Existing supplier and item identities are
preserved. The original 0291 Item schema did not contain a UOM field: missing
historical units stay unassigned and marked for authorized correction. Where
legacy text exists, verified aliases are mapped; ambiguous information remains
stored for correction. No quantities, prices or valuations are converted.

Healthcare adds `20261208_0293_arrival_routing` after
`20261208_0289_celiac_response` in its existing local/cloud history. Sierra Life
adds `life_0017_shipment_arrival` after `life_0016_item_units`. Apply both pending
migrations before the updated app starts. The earlier bundled official UOM
catalog remains installed by its versioned Life migration, not by normal
startup or page requests. Never reset, recreate or stamp a database to match the
application number. No new database, dependency or runtime setting is needed.

Personal Quick Modules preferences remain independent per user and workspace in
PostgreSQL, including shortcut order and the saved border position.

Click the tab on the middle of the right ERP border, then use Settings to select
and arrange permitted submodules. Choose Save My Shortcuts to keep the selection;
Cancel discards it. Drag the tab to change sides or height; its location saves
automatically. There are no automatic shortcuts. The existing Modules launcher
and Home shortcut settings remain available as before.

## Configuration

Use your existing local `.env` configuration. Safe configuration templates are included; credentials and signing keys are not.

- Healthcare: `DATABASE_URL` → local PostgreSQL database `defaultdb`.
- Sierra Life: `SIERRA_LIFE_DATABASE_URL` → separate local PostgreSQL database `apex_sierra_life`.
- Keep the existing `SECRET_KEY`, intercompany signing configuration and migration profile appropriate for your database's existing history.
- Do not merge databases, recreate them or change an applied migration history.

Use your existing Python environment or `SETUP_APEX.bat` / `requirements.txt` to prepare one.

## Apply the independent local migrations

Stop the local APEX process. From the extracted `APEX_GEN2` folder in Windows Command Prompt:

```bat
.venv\Scripts\python.exe -m apex_runtime.migration_integrity
.venv\Scripts\python.exe tools\database.py healthcare status
.venv\Scripts\python.exe tools\database.py life status
.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0296-preview.json
.venv\Scripts\python.exe tools\database.py life preview --file life-0018-preview.json
```

Review each local database identity, pending revisions and its returned `sha256`.
Build 0273 adds Healthcare revisions `20261206_0273_dn_workflow` and
`20261206_0273_dn_po_corrections`, following `20261205_0270_booked_staging`.
They add optional Delivery Note descriptions, explicit planned PO assignments,
and nullable revision references using the existing connection and correction
tables. Existing
confirmed physical records, invoice values, identities and audit history remain
unchanged. Planned assignments do not count as delivered quantities. Rehearse
pending revisions on restored copies before applying them to important databases.
Life head is `life_0018_user_access`; Healthcare head is
`20261210_0301_approval_area`. Keep the existing Healthcare
local/cloud migration profile; never switch an applied lineage. No extra database,
container or background worker is required.

If preceding Healthcare revisions are pending, Build 0259 corrects only proven Direct Entry availability reservations while retaining their audited history; the ASN revision adds its optional parent Proforma Number column, while the Celiac revision adds configuration, denomination revision references and frozen request calculations. Existing business identities, quantities and historical snapshots are retained. The preceding Healthcare changes did not require a Life migration; apply the new 0279 Life preference migration as reported by the current preview.

Replace each confirmation placeholder with that workspace preview’s exact hash:

```bat
.venv\Scripts\python.exe tools\database.py healthcare apply --file healthcare-0296-preview.json --confirm HEALTHCARE_PREVIEW_SHA256 --expected-database defaultdb
.venv\Scripts\python.exe tools\database.py life apply --file life-0018-preview.json --confirm LIFE_PREVIEW_SHA256 --expected-database apex_sierra_life
.venv\Scripts\python.exe tools\database.py healthcare verify
.venv\Scripts\python.exe tools\database.py life verify
.venv\Scripts\python.exe tools\reconcile_notifications.py healthcare
.venv\Scripts\python.exe tools\reconcile_notifications.py life
RUN_APEX.bat
```


Start locally with RUN_APEX.bat or python launch_apex.py. Only apply migrations reported as pending by the reviewed workflow above. Reconciliation commits at most 100 source records for one recipient in each batch, resumes from saved account checkpoints if interrupted, and sends no historical email. Rerunning it after completion is safe. Normal startup, page loads and notification-count requests never run this reconciliation. The existing maintenance loop handles newly authorized users and date-based pending changes in bounded batches.

Direct Entry Allocation now saves proposed quantities only. Review eligible stock, change proposed batch selections or cancel a proposal without creating or releasing actual stock reservations. Availability can change after a proposal is saved; subsequent authorized bookings continue to perform their own checks. Historical reservations whose origin could not be proven are explicitly identified for authorized reconciliation.

Inventory → Entry List reads existing Direct Stock Entry parents and identifiable legacy receipts automatically. It displays original received quantities and original placements independently of current inventory balances. Assign its standard Entry List permission to the applicable roles. Card Customization, Table Customization, the Modules launcher and Home Page Widgets use the same registered submodule.

PO-linked Manual Invoice Creation asks for Invoice Number and Invoice Date, then Sales PO selection and Invoice Qty against eligible lines. Blank and zero quantities are omitted. Source PO prices and VAT determine the invoice snapshot. New invoices default missing or blank source currency to SAR; explicitly recorded non-SAR currency remains authoritative. The Check button beside Invoice Number performs an on-demand normalized duplicate lookup, and final creation still enforces transactional uniqueness. Missing prices or VAT must be corrected through the existing authorized source workflow. Compatible POs can share one parent invoice. Backdated manual invoices still use the canonical NEW workflow and do not create historical opening adjustments, physical bookings or delivery events.

Direct Customers is a separate invoice type within Invoicing. Enter Customer Name and City, an optional Customer Reference, and actual Item Master quantities, prices and per-item VAT. No Sales PO is required; a genuine optional PO retains its source pricing and quantity restrictions. SAR is automatic for Direct Customers. Search Item beside PO Number searches all eligible sources with server pagination. Review the complete invoice before confirming; only final confirmation creates its financial records, and physical stock moves through the existing Transfer Out workflow. Its status fields are No/POD and Paid No/Yes. Existing card and table preferences remain in place.

Status editing stays within the selected invoice. Marketplace final NUPCO processing depends on that invoice's own submission and GR evidence, without requiring whole-PO or sibling-invoice completion.

Amend Invoice permits eligible PO, line, item, quantity and authorized pricing corrections after review and a required reason. Transfer Out History provides Update Connected Invoice, and Delivery Notes provides Connect Invoice and Manage Connections. Original connections retain actual item and applicable PO/net quantity matching; Replacement physical quantities remain independent of financial coverage. All three actions share the same validation and preserve physical movements. Fully cancelled invoices are available in the separate Cancelled Invoices view; active lists and new connection selections exclude them. Saved card and table preferences remain in place.

Standard PO and Private/Cash Stock Response load the actual approved request into Select Items → Confirm Delivery Date → Select Stock → Review & Send. Replacement permission and request type cannot be changed by Warehouse. The page uses temporary memory only: refresh, any Back navigation, leaving or reopening restarts preparation. Explicit Edit in Selected History retains the current temporary item selection.

Replacement-enabled requests show Group by Group before Item by Item, with neither selected automatically. Choose an eligible method before continuing; an unavailable group option does not select Item by Item as a fallback. Original-only requests keep direct original-stock selection without these options or Qty to Cover. Remaining Qty immediately follows Requested Qty and shows the canonical Sales PO balance, independently of warehouse Available Qty. When the eligible preparation quantity differs, the screen identifies that limit separately. Private/Cash shows a dash because it has no Sales PO relationship.

Add to Response accumulates selected stock while keeping the current item or replacement group open. Use Add More Stock to add eligible products, batches or locations, and use Next Item or Continue to Review when ready. Selected quantities remain editable in memory. Summary PDF beside Send Warehouse Response downloads the complete unsubmitted preparation, including individual product batches, coverage, delivery timing and remarks, without saving or reserving anything. These actions do not start Transfer Out.

For the standard PO and Private/Cash preparation workflow, Send Warehouse Response is the commitment point. Failed submissions preserve editable selections on the current page and roll back all business writes. Applicable exact original responses retain automatic approval; other applicable responses retain original-requester review and the existing three-day hold. Accepted new Private/Cash responses appear in Delivery Schedule and retain exact stock until the existing Delivered or Cancelled action consumes or releases it. The response itself creates no physical Transfer Out.

Celiac Stock Response uses its separate three-step workflow from 0289. Requested-line selection, line-level replacement choices, delivery timing and explicitly added stock claims are saved against the actual request. Its held stock stays in the original rack during preparation and submission. All new Celiac responses require the existing authorized acceptance process before their accepted quantities move into physical Holding Area staging. Removing, rejecting or expiring a response allocation restores availability inside Celiac Holding; it does not release the general pool to ordinary stock.

Before submitting new Celiac requests, an authorized user must assign Bread or Meals to each applicable item in the consolidated Celiac Denomination table and save both box quantities. Existing quantities remain available after migration; categories remain unassigned until selected. New requests require at least one positive Bread or Meals count. The selected eligible PO determines the applicable Items, and the saved configuration supplies their box denomination and category multiplier. Pending requests can continue with their existing identities and snapshots; finalized request lines retain their committed quantities.

Celiac creation lists Small Box before Big Box without changing the existing default or saved denominations. In Warehouse preparation, select or deselect applicable items; exhausted lines remain visible and cannot receive positive coverage. Original Requested Qty remains the full saved denomination calculation even when PO remaining permits less. Replacement Qty to Cover starts at the smaller permitted quantity and can be reduced; original-only coverage follows actual selected original stock. Duplicate Item lines share one requirement through their real PO Line IDs. Partial responses retain uncovered quantities and requester review, including when every reduced preparation target is filled. Final submission revalidates current PO balances, active-request conflicts and stock within the existing transaction.

Download the current seven-column ASN Booking template before importing new submissions. Proforma Number follows ASN Number in manual entry, the template, details and exports. Each grouped ASN uses one parent Proforma Number across all its PO lines. Existing eligible references can be corrected through the authorized Update action or reviewed Excel import; unchanged reuploads do not create additional bookings.

The approved universal workbook is available from Operations → Invoicing → Upload Excel → Download Approved Template. Existing Sales POs with no recorded currency retain that unknown source value during upgrade. New invoice snapshots use SAR when authoritative source currency is missing or blank; explicit source currency is preserved. This default also applies to the existing new-invoice Excel flow. Appending to an existing invoice and reconciling historical records retain their recorded currencies and snapshots.
