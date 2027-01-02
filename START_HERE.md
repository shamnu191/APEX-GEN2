# APEX GEN2 0402 · Inventory Summary and navigation

See the [0402 inventory and deployment checks](docs/RELEASE_0402.md) and [browser results](docs/NAVIGATION_0402.md). Use the existing App Spec and paired PRE_DEPLOY job. Both database histories are unchanged from 0401.

# APEX GEN2 0401 · Stock across commercial codes and submodule loading

See the [0401 operating guide and verification results](docs/RELEASE_0401.md) and [browser measurements](docs/NAVIGATION_0401.md). Continue using the paired DigitalOcean PRE_DEPLOY job and the current App Spec. The job prepares a concurrent Healthcare lookup index. Both Alembic histories, databases and existing data stay in place.

## Earlier releases

# APEX GEN2 0400 · Pallet capacity, ASN workbooks, register navigation and delivery photos

See the [0400 operating guide and measured results](docs/RELEASE_0400.md). Use the existing DigitalOcean PRE_DEPLOY job before switching traffic. The only new schema change is an optional Healthcare item field. Leave both existing databases and the Sierra Life revision history in place.

## Earlier releases

# APEX GEN2 0399 · Attachment recovery and inventory navigation

Read the [0399 operating guide and verification results](docs/RELEASE_0399.md). The existing PRE_DEPLOY job adds the Sierra Life invoice file link. Recovery starts after database readiness in each workspace and does not delete files from OneDrive.

## Earlier releases

# APEX GEN2 0398 · Damage, samples and item flavours

Read the [0398 operating guide and verification notes](docs/RELEASE_0398.md). The existing paired PRE_DEPLOY job applies three Healthcare revisions. Keep the current DigitalOcean App Spec. Let older instances drain before using the new shelf and flavour actions. Check Damage Proof and Destruction Form in Document Storage Settings before marking or clearing damage.

## Earlier releases

# APEX GEN2 0397 · Full ASN request downloads and panel resizing

See the [0397 guide and verification results](docs/RELEASE_0397.md). Keep the existing DigitalOcean App Spec and paired PRE_DEPLOY job. Healthcare adds one compatible revision. Life retains its current schema.

## Earlier releases

# APEX GEN2 0396 · ASN Booking Request, panel resizing and Search

See the [0396 guide and verification notes](docs/RELEASE_0396.md). Use the existing DigitalOcean App Spec and paired PRE_DEPLOY job.

## Earlier releases

# APEX GEN2 0395 · Delivery proofs, Tasks, Transfer Out and Warehouse replies

See the [0395 changes, setup and verification results](docs/RELEASE_0395.md). Keep the existing DigitalOcean App Spec and paired PRE_DEPLOY job. In Sierra Healthcare, set the approved OneDrive destination in **Document Storage Settings → Delivery Notes → Delivery Note Proof** to enable optional uploads.

## Earlier releases

# APEX GEN2 0394 · Tasks and Modules

See the [0394 changes, setup and verification results](docs/RELEASE_0394.md). Use the existing DigitalOcean App Spec and paired PRE_DEPLOY job. Both databases receive additive task attachment support. Configure **Document Storage Settings → Tasks** independently in each workspace to enable optional file uploads.

## Earlier releases

# APEX GEN2 0393 · Healthcare ASN Booking

Bulk **Clear Allocation** requires an active Healthcare Administrator with ASN Booking and allocation access. Individual allocation permissions remain unchanged. See the [0393 access rules and verification results](docs/RELEASE_0393.md).

Keep the current App Spec and paired PRE_DEPLOY job. No schema change is needed from 0392.

## Earlier releases

# APEX GEN2 0392 · Healthcare Request for Delivery

Normal PO Delivery goes to approval. ASN Request now goes directly to ASN Booking Request after the requester reviews it. See the [0392 workflow, deployment instructions and local checks](docs/RELEASE_0392.md).

Keep the current DigitalOcean App Spec and paired PRE_DEPLOY job. One compatible Healthcare migration expands the audit history for reopened requests. No new settings or Sierra Life migration are needed.

## Earlier releases

# APEX GEN2 0391 · Healthcare ASN requests

See [0391 workflow, coordinator access and deployment checks](docs/RELEASE_0391.md).
Use the existing DigitalOcean App Spec. The paired PRE_DEPLOY job applies one additive Healthcare migration. Sierra Life retains its current schema. Assign coordinator access after cutover.

## Earlier releases

# APEX GEN2 0390 · Faster Healthcare Delivery Request lists

See the [0390 measurements and deployment notes](docs/RELEASE_0390.md). Continue with the existing DigitalOcean App Spec and paired PRE_DEPLOY checks. No migration or backfill is needed.

## Earlier releases

# APEX GEN2 0389 · Page Info and remaining shelf life

Read the [0389 release and verification notes](docs/RELEASE_0389.md). Use the existing DigitalOcean App Spec and paired PRE_DEPLOY job. No new schema revision is needed.

## Earlier releases

# APEX GEN2 0388 · Clear Allocation in ASN Booking

See the [0388 rollout and verification notes](docs/RELEASE_0388.md). Use the current DigitalOcean App Spec and paired PRE_DEPLOY job. This build uses the 0387 schemas in both workspaces.

## Earlier releases

# APEX GEN2 0387 · Hospital Return, stock expiry and delivery workflows

Read the [0387 deployment and verification notes](docs/RELEASE_0387.md) before rollout. Use the existing App Spec and paired PRE_DEPLOY job. This release adds a Healthcare schema revision. Start posting new expiry classifications and hospital returns after the previous web instances and workers have drained. Retain this release's stock eligibility checks in any subsequent rollback.

## Earlier releases

# APEX GEN2 0386 · ASN Excel, stock adjustments, invoice items and delivery search

See the [0386 release notes](docs/RELEASE_0386.md). Use the existing paired databases and the current DigitalOcean PRE_DEPLOY and readiness sequence. There is no schema change. Reopen the ASN upload screen after deployment to use the new template and preview.

# APEX GEN2 0385 · Mobile invoice tabs, stock adjustments and module grid

Read the [0385 release notes](docs/RELEASE_0385.md). Keep the existing DigitalOcean App Spec, PRE_DEPLOY sequence and database pair. This release has no database revision.

# APEX GEN2 0384 · Mobile invoices and Sales PO scrolling

Start with the [0384 release notes](docs/RELEASE_0384.md). Keep the existing DigitalOcean App Spec, deployment checks and both database histories. This update has no schema changes.

# APEX GEN2 0383 · Sales and inventory on mobile

Keep the existing Stage 2 deployment and paired PRE_DEPLOY checks. Both database revisions are unchanged from 0382. See [mobile controls, validation and rollback](docs/RELEASE_0383.md).

## Previous release · APEX GEN2 0382 · Stock Adjustment and Delivery Request facilities

Keep the current Stage 2 configuration. The paired PRE_DEPLOY job expands the Stock Adjustment starting quantity check in each database. Read [the deployment, rollback and validation notes](docs/RELEASE_0382.md) before rolling out.

## Previous release · APEX GEN2 0381 · Mobile and tablet layouts, My Profile and 3D Warehouse

Deploy with the existing Stage 2 App Spec and paired PRE_DEPLOY job. Both schema heads are unchanged from 0380. Read [the rollout and rollback instructions](docs/RELEASE_0381.md) and [the coverage and measurements](docs/QA_0381.md) before deployment.

## Previous release · APEX GEN2 0380 · Warehouse Receipt batch corrections

Use the existing Stage 2 App Spec and paired PRE_DEPLOY job. This release adds one local batch history table in each database. Keep the job as the only migration writer. Finish draining 0379 before using split corrections. See [the 0380 release notes](docs/RELEASE_0380.md) for the operator checks and rollback guidance.

## Previous release · APEX GEN2 0379 · Mobile, tablet and installation

Keep the existing Stage 2 App Spec, credentials and paired PRE_DEPLOY job. This release adds no migration beyond 0378. Review [0379 installation, verification limits and rollout](docs/RELEASE_0379.md) before promoting. The following historical deployment notes apply to their respective releases.

## Previous release · APEX GEN2 0378 · Invoice remarks, document requirements and signed Transfer Out verification

Keep the current Stage 2 App Spec and use the paired PRE_DEPLOY job. Healthcare has one additive migration. The Life schema is unchanged. Review the document settings and the new optional signed copy destination before use. See the [0378 release notes, rollout and local verification](docs/RELEASE_0378.md).

## Previous release · APEX GEN2 0377 · Modules and Expired Stock actions

Both workspaces use the new top bar and module launcher. Healthcare groups the Expired Stock import and export actions together.

Keep the deployed Stage 2 App Spec, paired PRE_DEPLOY job and current environment. Both database revisions are unchanged from 0376. See the [0377 release and local verification notes](docs/RELEASE_0377.md).

## Previous release · 0376 · Invoice ASN details and Warehouse replies

Use the existing Stage 2 DigitalOcean App Spec and paired PRE_DEPLOY job. This release adds a compatible Healthcare revision. Sierra Life retains its own unchanged schema. Keep the current environment settings and signing keys.

See the [0376 release and verification notes](docs/RELEASE_0376.md) for the rollout, automatic invoice updates and the two Warehouse reply options.

## Previous release · 0375 · Attachments and Stock Adjustment

Deploy with the existing Stage 2 App Spec, paired PRE_DEPLOY job and existing OneDrive settings. Both databases keep their 0374 schema revisions. No new credentials or environment settings are required.

See the [0375 release and verification notes](docs/RELEASE_0375.md) for permissions, export behavior and release checks.

## Previous release · 0374 · Inventory and Warehouse

Use the existing Stage 2 App Spec and paired PRE_DEPLOY job. The Healthcare migration adds import replay protection and personal Warehouse read history. Life keeps its current schema. Preserve both database bindings, signed integration keys, session settings and OneDrive configuration.

See the [0374 release and verification notes](docs/RELEASE_0374.md) for deployment, rollback and operational checks.

## Previous release · 0373 · Healthcare receipts, damage evidence and Item Master

Deploy through the existing Stage 2 PRE_DEPLOY job. Retain both database bindings and OneDrive approval. Before the first new physical receipt or damage posting, assign both OneDrive destinations under **Document Storage Settings → Receipt and Damage Evidence**. Existing shipment attachments retain their original links. Item Master documents have separate optional destinations.

Read the [0373 setup, workflow and verification notes](docs/RELEASE_0373.md) for the evidence requirements.

## Previous release · 0372 · Invoice status and OneDrive documents

See the [0372 release notes](docs/RELEASE_0372.md) for the revised invoice controls, administrator recovery steps and test coverage. Deploy with the existing Stage 2 App Spec and PRE_DEPLOY job. Keep the current OneDrive approval, environment bindings and folder mappings. No database migration or new setting is required.

## Previous release · 0371 · Sierra Healthcare invoice documents

See [invoice uploads and verification results](docs/RELEASE_0371.md). Deploy with the existing Stage 2 App Spec and PRE_DEPLOY job. Retain the current OneDrive settings, permissions, database bindings and destination mappings. No migration or new environment variable is needed.

## Previous release · 0370 · OneDrive production verification

See [production verification and local test results](docs/RELEASE_0370.md). Use the existing Stage 2 App Spec and PRE_DEPLOY job. This release keeps the current database schemas, application permissions and OneDrive configuration. Reopen Document Storage Settings to use the new folder confirmation.

## Previous release · 0369 · Healthcare register filters

See the [0369 release and verification notes](docs/RELEASE_0369.md). Deploy with the existing Stage 2 App Spec and normal PRE_DEPLOY job. This release adds no migration or environment setting. Keep the current OneDrive configuration.

## Previous release · 0368

# APEX GEN2 0368 · OneDrive document storage

Read [the deployment, activation and verification guide](docs/RELEASE_0368.md) before enabling document transfers. Retain the current Stage 2 deployment and the existing encrypted runtime bindings. Run the normal PRE_DEPLOY job and keep OneDrive disabled through the connection checks.

## Earlier release instructions

# APEX GEN2 0367 · Dates, delivery requests, GL deletion and invoice routing

Read the [0367 release, deployment and verification notes](docs/RELEASE_0367.md) before deployment. Keep the existing DigitalOcean App Spec and PRE_DEPLOY job. This release adds one backward-compatible Healthcare revision for audited GL deletion. Sierra Life retains its existing schema.

## Previous release · 0366

# APEX GEN2 0366 · ASN reporting, Sales PO history, DOE and BOM Excel

[0366 instructions and verification](docs/RELEASE_0366.md) cover the 13-column ASN report, four Sales PO tabs, manual DOE on cancelled lines and the seven-column Sierra Life BOM workbook. Keep the existing Stage 2 deployment configuration. This release introduces no new database revision.

## Previous release · 0365

# APEX GEN2 0365 · Minimum ASN Qty in the Healthcare Excel planner

[0365 instructions and verification](docs/RELEASE_0365.md) cover the two Excel templates and the optional full-line rule in **Operations → Auto Allocation → Allocation method → Excel**. Existing deployments keep the Stage 2 DigitalOcean configuration, PRE_DEPLOY job, separate databases and current keys. There is no schema change from 0364.

## Previous release · 0364

# APEX GEN2 0364 · Healthcare ASN allocation in Excel

[0364 release and verification](docs/RELEASE_0364.md) covers the two-workbook planner in **Operations → Auto Allocation → Allocation method → Excel**. It produces a planning report without changing live demand, bookings or inventory. Continue with the current Stage 2 DigitalOcean App Spec, database pair, signing keys and PRE_DEPLOY job. Both schemas are unchanged from 0363.

## Previous release · 0363

# APEX GEN2 0363 · Healthcare Stock UOM corrections

[0363 release and verification](docs/RELEASE_0363.md) explains one-step confirmation in Item Master and Excel, limits on conversions and the evidence kept for each correction. Retain the existing Stage 2 DigitalOcean App Spec, database bindings, keys and PRE_DEPLOY job. The Healthcare and Life schemas are unchanged from 0362.

## Previous release · 0362

# APEX GEN2 0362 · Healthcare Item Master Excel updates

[0362 release and local verification](docs/RELEASE_0362.md) covers item matching, review, stock unit corrections and rollout. Keep the existing Stage 2 App Spec, database bindings and secrets. The normal PRE_DEPLOY job applies one Healthcare migration. Sierra Life stays on its existing schema.

## Previous release · 0361

# APEX GEN2 0361 · Sierra Life BOM Excel entry

[0361 release and local verification](docs/RELEASE_0361.md) covers the Finished Products template, review and activation workflow. Keep the existing Stage 2 App Spec, secrets, database bindings and normal PRE_DEPLOY job. Both migration histories are unchanged.

## Previous release · 0360

# APEX GEN2 0360 · Sales PO line details

[0360 release and local verification](docs/RELEASE_0360.md) covers the Sierra Healthcare Sales PO line popup. Keep the existing Stage 2 App Spec, environment bindings and PRE_DEPLOY job. This release requires no schema change or data backfill.

## Previous release · 0359

# APEX GEN2 0359 · Compact Tasks tabs

[0359 release and local verification](docs/RELEASE_0359.md) covers the layout adjustment in Sierra Healthcare and Sierra Life. Use the current Stage 2 deployment and PRE_DEPLOY job unchanged. No new migration, backfill or App Spec upload is required. Check for build 0359 on `/readyz`.

## Previous release · 0358

# APEX GEN2 0358 · ASN Booking filters and Tasks

See the [0358 release and verification notes](docs/RELEASE_0358.md) for the Healthcare ASN filters and the three Tasks views in both workspaces.

Deploy through the existing 0357 Stage 2 GitHub workflow. Keep the live App Spec bindings, keys, database pair and PRE_DEPLOY job. No schema change, data backfill or App Spec upload is required for this update. Verify the 0358 response from `/readyz` before completing the rollout.

## Previous release · 0357

# APEX GEN2 0357 · ASN Booking, search and Tasks

See the [0357 release and verification notes](docs/RELEASE_0357.md) for the reservation changes, Enter-only searches and compact task cards.

Use the existing 0356 Stage 2 deployment and normal GitHub workflow. Keep the deployed App Spec, database pair, PRE_DEPLOY job and key bindings. This build adds no database revision or backfill. After the rollout, finish or save any open work and reopen existing module tabs to load the updated controls. Review earlier release instructions only if upgrading from an older installation.

## Previous release · 0356

# APEX GEN2 0356 · Healthcare ASN Booking

This release corrects Search & Filters and displays booking remarks and closure reasons on screen and in Excel. See the [0356 release and verification notes](docs/RELEASE_0356.md).

For an existing 0355 Stage 2 installation, deploy the complete source through the current GitHub workflow. Keep the deployed App Spec, database pair, PRE_DEPLOY job and key bindings. This update needs no new schema revision or data backfill. Once the old instances drain, reopen ASN Booking to refresh a tab that was already open.

## Previous release · 0355

On an existing 0354 Stage 2 installation, deploy this complete tree through the current GitHub release process. Keep the installed App Spec, PRE_DEPLOY job, service settings, database pair and stable keys. The job creates the new reference and join indexes online in each database. No Alembic revision or data rewrite is required. Web migration stays disabled.

Read the [0355 release and verification notes](docs/RELEASE_0355.md) before rollout. Wait for the previous service instances to drain before using the new navigation. Keep the indexes on application rollback.

## Earlier release guidance

Start with the [0345 setup and verification notes](docs/RELEASE_0345.md). In Healthcare, configure access to Operations → Celiac Delivery Notes. Choose a hospital and one or more Celiac invoices sharing the same Sales PO and Internal PO Number. Record past deliveries only if they have not already been posted through APEX.

Read the [0344 changes, setup and verification limits](docs/RELEASE_0344.md). Configure Healthcare Celiac Hospital mappings before creating new requests. The Pending Celiac workbook now includes only verified items from the selected Sales PO. Existing requests without a PO remain in the Warehouse queue.

The eight Excel columns introduced in 0343 remain unchanged. Read the [0343 export guide and verification results](docs/RELEASE_0343.md).

Use **+** for a separate Home tab. Ordinary navigation stays in the current tab. **Alt + Q** switches tabs, including when the row is hidden. Reload starts a fresh visit. See [0342 changes, checks and limits](docs/RELEASE_0342.md) for the Healthcare holding and Delivery Request controls.

**Notifications → View all** uses a shared paginated list in both workspaces. If a page component cannot load, the basic list provides access to pending actions and a link to retry the full view. See [0341 verification and update instructions](docs/RELEASE_0341.md).

**Clear All** is available in the bell and the full Notifications page in Sierra Healthcare and Sierra Life. Use **View all** to see every outstanding action, including those you have acknowledged. See [0340 changes and validation](docs/RELEASE_0340.md).

Sierra Healthcare and Sierra Life use the original data loading animation during navigation, register preparation and foreground data reads. The browser document now declares the APEX icon at both workspace paths. Already open tabs still switch instantly. See [0339 changes and verification limits](docs/RELEASE_0339.md).

For a local upgrade, keep the existing root environment, migration profile, data and signing keys. Back up both databases. Stop existing local processes before using the existing reviewed local upgrade from a clean extraction. A local process must never migrate a live DigitalOcean database.

[Release notes, acceptance results and limits](docs/RELEASE_0337.md) cover Life visibility, action notifications, RGR proformas, deployment checks, Healthcare receipts, approved adjustments and removal protection. The standard local application launcher is unchanged. Keep your original root .env and correct migration profile. Update the requirements and back up both databases before a local offline upgrade.

## Earlier version notes

The following entries refer to their original versions. Use only the current deployment and recovery instructions at the top of this file.

# APEX GEN2 0334

This complete release continues build 0333. Read the [release and validation notes](docs/RELEASE_0334.md) and [deployment instructions](DIGITALOCEAN_DEPLOY.md) before upgrading. Sierra Life adds one forward migration. Healthcare retains its existing head.

Use the gear beside **Hide Tabs** to choose modules, order pins and select density or wrapping. Drag within the pinned or temporary group to reorder the strip. **Alt + Q** cycles through loaded modules even while the strip is hidden. Closing a module ends its visit. The next opening starts with fresh search criteria. The Home cards and top bar retain their existing design.

## Earlier releases

# APEX GEN2 0331 — DigitalOcean package

Read [DigitalOcean deployment and independent package checks](DIGITALOCEAN_DEPLOY.md) first. No application or schema changes were made in packaging; 0331 retains all 0330 and 0329 performance changes.

# APEX GEN2 0331 — Original top bar and compact Home

Healthcare and Life Home use the shared application top bar again. The compact module cards retain the expansion, pinning and direct links introduced in 0330. Analytics remains on demand.

No new schema revision is needed over 0330. Keep the existing deployment checks. For upgrades from 0329 or earlier follow the migration instructions below.

# APEX GEN2 0330 — Aurora Home and on-demand Analytics

This release continues the complete 0329 app. Home now opens the authorized module launcher. Select **Analytics** to open the saved dashboard. The stars on Home pin main modules within their groups. Quick Modules and saved dashboard shortcuts retain their own configuration.

Upgrade **both** databases before starting the new service. Keep the existing database identities, profiles, signing keys, storage and login configuration. Use the local updater or run `python -m deploy.predeploy_gate --migrate` in the existing DigitalOcean PRE_DEPLOY job. The current Healthcare head for either history is `20261215_0330_sync`. The Life head is `life_0047_sync`.

Read [0330 changes and verification](docs/RELEASE_0330.md) and [deployment instructions](DIGITALOCEAN_DEPLOY.md). Older notes below document their respective versions.

## Retained 0329 changes

0329 continues the complete 0328 DigitalOcean package. No new database revision is required when both 0328 heads are already installed. Browser persistence is limited to approved master and historical display windows; operational records are fetched live. Existing saved preferences and stock/financial workflows are retained. See [0329 release notes](docs/RELEASE_0329.md) for the workload controls, deployment instructions and verification limitations.

## Retained 0328 changes

This application upgrades the full 0327 build (including its performance and Sierra Life catalog recovery changes). Keep both existing PostgreSQL databases, their original instance identities, uploads and signing keys. Back up both workspaces. Use the existing local updater or run `python -m deploy.predeploy_gate --migrate` in the DigitalOcean PRE_DEPLOY job. Healthcare local and cloud histories end at `20261215_0328_stock`. The separate Life history ends at `life_0046_stock`. The new numeric receipt column migrations may require exclusive table locks; take backups and drain old workers before applying them.

Healthcare Item Master now includes Stock UOM independent of Factory Order UOM. Existing raw materials initially have no stock unit; other item types default to PCS. Authorized users assign raw-material stock units without rescaling historical quantities. Signed raw-material and supplier synchronization preserves existing links and established units; metric receipt quantities support exact decimals. See [0328 release notes](docs/RELEASE_0328.md).

Keep automatic signed intercompany delivery enabled. The Healthcare worker rechecks items whose supplier name contains Sierra Life and prior publications in batches. Reopen **Sierra Life → Master Data → Finished Products** to see the result. Allow the signed update to arrive. An open editor protects unsaved changes. Close and reopen the existing item after saving your draft. Do not recreate products, recipes or receipts.

Use **Warehouse → Ready to Dispatch** to confirm eligible quantities. **Factory → Finished Products** remains the production tracking screen. The 0326 pause on new Healthcare Procurement factory delivery submissions remains in effect.

See [0327 results and limitations](docs/RELEASE_0327.md) and [deployment](DIGITALOCEAN_DEPLOY.md).

## Changes in 0326

In either workspace, open Inventory → Pending Allocation, select a received item and use **Select Location & Allocate**. The queue includes the linked receipt, order and shipment details. Place only the remaining physical quantity. Existing stock needs no new receipt.

Healthcare publishes items whose supplier name contains “Sierra Life” in any letter case. Item Code, Item Name, Order UOM and the item’s active status follow Healthcare. Net Weight, Content UOM, Production Line, conversions and BOMs stay in Life. Background recovery uses the saved identities. Keep both databases and their signing configuration intact.

See the [0326 release notes and verification scope](docs/RELEASE_0326.md).

## Operating changes retained from 0325

1. Healthcare procurement assigns the PO number at save. The Life parent and Customer PO Reference remain separate. The permanent Life item suffix follows its original line through schedule splits and partial deliveries.
2. For Sierra Life orders, Healthcare Open Orders shows Ordered → Under Production → Under Quarantine → Produced → Received. Confirmed receipts include damaged stock and exclude shortages. Received overlaps Produced. The total is separate from the stage balances. Only physical release counts as Produced. A QA approval leaves the goods in quarantine.
3. New factory Request Delivery submissions are paused in Healthcare Procurement. Existing signed requests, Warehouse dispatch, customer delivery workflows and historical evidence stay in place.
4. Assigned staff with order confirmation rights can book approved schedules for their own production lines. In Life Quarantine, use **QA Approved** for the QA approval and **Release to Inventory** for physical release. Pending Allocation is the next step. Warehouse selects a usable location before dispatch. Historical approvals are never inferred from old labels.
5. For a Healthcare receipt previously followed by a 404, open receipt history or the original completed link and check the saved reference. Do not confirm a saved receipt again. A partial receipt shows the balance for the next delivery. Only unplaced good stock remains in Pending Allocation.
6. Use **Download CSV** on Healthcare Sales Orders and active or cancelled invoices. Invoice detail files are available separately with the selected scope.

7. For materials from Healthcare, use Life Inventory → Raw Material Delivery Request. Verify each Life item and matching stock unit before dispatch. Healthcare Warehouse → Raw Material Request posts the physical issue. In Life Warehouse Receipt, confirm actual goods and place them immediately or later in Pending Allocation.
8. Open Life Master Data → Finished Products for the recovery counts and unresolved identity conflicts. Workspace entry runs independently of the reconciliation worker.

Read the [0325 release notes](docs/RELEASE_0325.md), [factory operating sequence](docs/FactoryFlow-Operations.md) and [DigitalOcean instructions](DIGITALOCEAN_DEPLOY.md).

## Earlier release notes

The 0325 workflow above supersedes earlier directions for creating factory requests, direct QA release and report downloads.

# APEX GEN2 0323 — Finished Products and Warehouse dispatch repair

Continue using the existing application, shared login and two PostgreSQL databases. This complete package includes the preceding 0322 changes and the current repair of Factory tracking, Warehouse eligibility and signed Healthcare factory requests.

1. Apply the normal paired-database updater or the existing DigitalOcean PRE_DEPLOY command `python -m deploy.predeploy_gate --migrate`. Healthcare local/cloud advances to `20261214_0323_dispatch`; Life advances to `life_0038_dispatch_repair`. Do not replace database URLs, identities, signing keys, uploads or account configuration.
2. Use **Factory → Finished Products** for information and lifecycle tracking. All stock and dispatch operations are in their existing authorized Quarantine and Warehouse modules. Master Data product/BOM setup remains separate.
3. Complete production, release through **Quarantine → Release to Inventory**, then place the released stock through **Warehouse → Pending Allocation**. Eligible physical stock appears in **Ready to Dispatch** without a Factory Delivery action.
4. Healthcare's eligible factory **Request Delivery** creates the corresponding **Sierra Life → Warehouse → Dispatch Request**, including when stock is not yet ready. The list shows requested, eligible available, dispatched and outstanding quantities. Opening a request uses the same batch and quantity confirmation as Ready to Dispatch.
5. Select individual, multiple or partial quantities and confirm dispatch once. Track the signed shipment in **Dispatched**. Healthcare confirms its own warehouse receipt; Life receives the signed arrival update automatically.

Existing production and stock do not need to be recreated, released again or allocated again. The package includes bounded signed request recovery for supported historical failures. Review an unresolved identity or superseded-request exception through the existing source history rather than duplicating its business action.

Read [0323 changes and measured verification](docs/RELEASE_0323.md), [the full operating sequence](docs/FactoryFlow-Operations.md) and [DigitalOcean configuration](DIGITALOCEAN_DEPLOY.md). The release notes distinguish isolated verification from live production deployment.

## Earlier releases — historical notes

# APEX GEN2 0322 — Quarantine access, compact dispatch and password recovery

This complete production application continues the exact **APEX 0321** package. It retains one shared login, Healthcare `defaultdb`, Life `apex_sierra_life`, independent transactions and migration histories, signed intercompany events and permanent record identities.

- **Administrator Quarantine:** the full account-save payload now accepts the independently assigned Quarantine View/Edit exception for existing Administrators. Other protected-role changes retain their existing restrictions. Quarantine and authorized warehouse operations do not require manufacturing-line staffing; production still does.
- **Life Dispatch Request:** one canonical signed request list replaces the redundant Life Delivery Request entry points. Historical rows and references remain stored. Healthcare Delivery Request keeps its existing workflow.
- **Ready to Dispatch:** eligible placed stock and approved prepared quantities use the same live selection as Dispatch Request. Select items across ready records, adjust quantities, review editable FEFO batches and choose **Confirm Dispatch** once. The source orders, requests, batches and stock positions retain their individual identities. Partial quantities remain available, and the original operation identity makes a repeated confirmation safe.
- **Dispatched:** monitoring shows dispatched, received and outstanding quantities, synchronization state, and the signed Healthcare receipt reference. Life dispatch does not post Healthcare stock. Healthcare chooses its destination warehouse and completes the existing receipt process.
- **Release to Inventory:** this Quarantine action still enters Pending Allocation. Actual location allocation remains required before dispatch.
- **Password recovery:** login and reset screens share the existing APEX visual shell. Submitted credentials are verified before a reset decision; consumed one-time passwords stay on the normal login with the standard error. Password changes atomically invalidate earlier credentials and completed reset authorization. **Back to Login** closes the current browser recovery context and preserves any legitimate pending reset requirement.
- **GL:** the installed Warehouse **Guarantee Letter** register has a compact, wrapping split pane. This build contains no separate General Ledger module; accounting, document and ASN calculations are unchanged.

## Upgrade from 0321

Apply the additive Life revision `life_0037_dispatch_confirmation` through the existing updater or DigitalOcean PRE_DEPLOY job. Healthcare local/cloud remains at `20261214_0321_gl_asn`; Life advances to `life_0037_dispatch_confirmation`. Keep the existing URLs, permanent database identities, reviewed pairing, signing keys, accounts and uploads. No new mandatory environment variable, runtime dependency or service is required.

Read [0322 changes and measured verification](docs/RELEASE_0322.md), [the current operating sequence](docs/FactoryFlow-Operations.md) and [DigitalOcean deployment instructions](DIGITALOCEAN_DEPLOY.md). This package is prepared and verified against isolated databases; it has not been deployed to the live ERP.

## Earlier releases — historical notes

The 0322 instructions above supersede older dispatch forms and Life Delivery Request navigation. Earlier release descriptions below retain their historical context.

# APEX GEN2 0321 — Inventory, schedule lines, Quarantine, dispatch and GL

This complete production application continues **APEX 0320**. It preserves the unified Healthcare Create Invoice workflow, the DOE action on eligible cancelled Sales PO lines, the existing two PostgreSQL workspaces and shared login.

- **Life Inventory:** normal eligible raw/local receipts use a genuine Not applicable regulatory status, without inventing clearance. Evidence-based historical corrections are audited; real and ambiguous holds remain protected. Creator names use verified human-readable display snapshots. Both workspaces retain consolidated batches and show Location with the relevant quantities in expanded stock details.
- **Approved delivery schedules:** ordinary Life response remarks are optional. Approved multiple dates create actual, independently addressable Healthcare Procurement and matching Life Sales PO lines under the original parent orders. Signed retries preserve permanent line mappings and historical progress.
- **Quarantine and warehouse:** explicit Quarantine View/Edit controls apply independently, including to administrators. Completion creates quarantined batches; release requires no warehouse and enters the existing Pending Allocation flow. Physical placement precedes picking. Ready to Dispatch supports partial and multi-item exact-source selections, and Dispatched shows signed Healthcare receiving progress.
- **Actual material usage:** excess consumption requires exact additional eligible raw stock and a variance reason. For a 30 KG booking with 34 KG actually used, the additional 4 KG is issued once through the existing inventory service. Shortages roll the whole completion back.
- **Healthcare Warehouse GL:** opens as the saved-letter register. Create GL ends with Completed and an optional ASN/Proforma popup. A blank ASN saves an immutable printable letter without reserving stock. Supplying an ASN uses the existing canonical booking/allocation service atomically. Add ASN later revalidates the same saved batches and quantities. The PDF follows the supplied reference and existing authorized company assets.

## Upgrade from 0320

Apply the five new forward revisions through the existing paired-database updater or DigitalOcean PRE_DEPLOY job. Healthcare local/cloud heads become `20261214_0321_gl_asn`; Sierra Life becomes `life_0036_factory_controls`. Historical migration files are unchanged. Keep the existing database URLs, permanent instance identities, reviewed pairing, signing keys and uploads. No extra service, database or runtime dependency is required.

Administrators who operate Quarantine need an explicit **Sierra Life → Quarantine → View/Edit** grant in the existing User Access screen. Production operations retain the existing assigned-line restrictions. Warehouse and GL/ASN permissions remain separate.

Read [the 0321 release, verification and limitations](docs/RELEASE_0321.md), [the current operating sequence](docs/FactoryFlow-Operations.md) and [DigitalOcean deployment instructions](DIGITALOCEAN_DEPLOY.md). The new migrations and workflows were verified on isolated PostgreSQL databases; this package has not been deployed to your live ERP.

## Earlier releases — historical notes

The sections below describe their original releases. The 0321 instructions above supersede older requirements for Quarantine warehouse selection, production-line membership for Quarantine, and ordinary response remarks.

## APEX 0320 — Unified Healthcare Create Invoice
The separate Create Against Active Booking button has been replaced by per-PO-line Select Booking inside Create Invoice; active booked and On Hold protect invoiceable quantities. Details-first and the existing APEX financial review are preserved. See [RELEASE_0320.md](RELEASE_0320.md).

# APEX GEN2 0318 — Factory access, dispatch and inventory correction

This complete application continues the exact 0317 package. The approved factory workflow and the two independent PostgreSQL workspaces are retained.

- **Factory access:** active production-line staff assignments now limit every operational user, including Administrators. Assign staff under **Master Data → Factory Teams**. Module permissions still apply independently; authorized master/access administration remains available before assignment. Verified Healthcare orders with missing materials remain visible to their assigned team without resending the order.
- **Production:** use the existing Sales PO **Add to Production** action; no separate Planning visit is required. Historical schedules remain accessible from Production. Finish Production records actual batches without a location and places output in controlled Quarantine. Manual Quality release selects an active Life warehouse/location, supports partial release, and retains existing Pending Allocation history.
- **Warehouse:** **Ready to Dispatch** includes eligible released goods with or without a request. **Dispatch Request** contains actual requests and is fulfilled only by matching committed dispatches. Permanent fulfillment links, exact PO/line and batch restrictions, deterministic request-date/ID ordering, and transactional stock validation prevent double counting.
- **Healthcare receipt:** direct Life dispatch requires no Healthcare destination warehouse. The signed event makes the incoming delivery available as Pending Receipt; Healthcare chooses its actual warehouse/location when receiving. No Healthcare stock is created before receipt.
- **Inventory:** both workspaces show **Item → Batch totals → Expand Locations** in the actual Aurora preview and existing detail view. Batch totals cover all matching positions regardless of page size. Life keeps Qty only, including fractional raw stock and approved storage aisles; Healthcare retains its authorized stock and commitment metrics. Location retrieval is lazy and bounded; rows default to 10 with a numeric Enter control.

## Upgrade from 0317

This release **requires additive migrations in both databases**. Use the existing paired-database updater or configured DigitalOcean PRE_DEPLOY migration job. Keep `DATABASE_URL` pointing to Healthcare `defaultdb` and `SIERRA_LIFE_DATABASE_URL` pointing to `apex_sierra_life`; retain signing keys, instance identities, peer records and existing uploads.

- Healthcare local and cloud histories advance to `20261213_0318_inventory` through `20261213_0318_dispatch`.
- Sierra Life advances to `life_0029_inventory_batches` through `life_0028_dispatch_requests`.
- Previously applied migration files are unchanged. No new Python dependency, database reset, user recreation or Factory history transition is needed.
- Existing staff and grants are preserved. An Administrator who needs operational factory access must be explicitly assigned to the relevant active lines.

Read [0318 release and measured verification](docs/RELEASE_0318.md) and [factory operating sequence](docs/FactoryFlow-Operations.md). Verification used isolated PostgreSQL and the actual application services, signed transport and JavaScript. This ZIP has not been deployed to your live ERP; browser visual rendering and full live SSO remain unverified.

## Historical release notes

The sections below describe earlier versions. Within these historical notes, the 0318 requirements superseded older instructions. For the current application, follow the 0321 instructions at the top: Quarantine release enters Pending Allocation without selecting a destination warehouse.

# APEX GEN2 0317 — Sierra Life single-quantity inventory

## User-visible behaviour

- Sierra Life Inventory Summary, Item Analysis, Active Inventory, raw material lots, expandable batch/location details, and Excel reports display **one Quantity** for both raw materials and finished products. Healthcare-style Booked, On Hold, Available, Held and coverage columns are no longer displayed in these stock views.
- **Raw materials:** Quantity = actual physical warehouse balance minus any assignment to a still-**Pending** production order. The assignment immediately reduces the displayed amount. When production starts, the source physical quantity is issued and the pending booking no longer deducts anything separately, avoiding a second deduction. Cancelling a pending production order releases its assignment and restores the displayed quantity. Returns from running production follow the existing stock-movement ledger.
- **Finished products:** Quantity = actual physical warehouse balance. Quarantine and Quality-released stock awaiting Warehouse Pending Allocation/placement remain separate and do not inflate the physical warehouse quantity. Releasing Quality stock and physically placing it uses the existing transactional flow.
- The status and MFG/EXP, batch, warehouse and location fields remain visible for safety and traceability. A raw lot on Quality Hold can still show physical Quantity, but the existing production eligibility gate still blocks use. This change is purely a stock **display** simplification and does not override stock eligibility, double-issue protection, permissions or audit.
- Existing internal production booking, material consumption, quality rejection, returns and warehouse movement records are untouched. No stock receipt is recreated and no quantity row is rewritten.
- The existing 0316 Pending Allocation query fix, factory/Quarantine workflow and Healthcare invoice PO-line export are preserved.

## Deployment and verification

This is a complete application package continuing 0316, with **no database migration** or new dependencies. Use APEX_UPDATE.bat or the established two-database DigitalOcean pre-deploy process. Keep the same `DATABASE_URL` for Healthcare and `SIERRA_LIFE_DATABASE_URL` for Sierra Life. Healthcare code is unchanged.

Checks: Python AST parse, Jinja parse, JavaScript syntax, PostgreSQL-dialect compilation of the new stock projection, and synthetic SQLite state-transition checks (100 → 70 on assigning 30, remains 70 after issue, returns to 100 on pending cancellation). Pending warehouse placement and nonphysical Quarantine were excluded from warehouse Quantity. Full live PostgreSQL/browser end-to-end verification was unavailable and should be performed after deployment.


## Build 0314 • Fixed factory panels and release to Pending Allocation

This complete application continues build 0313 with the requested Production, Quarantine, Review PO Request and invoice export corrections.

- Production and Quarantine keep their desktop left queue in place while the right detail panel scrolls. The wider stacked cards retain the approved HTML appearance. Full View expands the right panel; Exit Full View or Escape restores the list without changing the selected record.
- Native Factory screens use the Healthcare-style control rail with Back to Modules, Card Customization where cards exist, filters and Hide Top Details. Production/Quarantine field visibility, ordering, widths and top-detail settings save per user and screen.
- Cancel Production returns the unfinished quantity to the existing Sales PO. Pending bookings release raw-material reservations. Running orders require exact reconciliation of remaining issued material; completed output and Quality decisions are retained.
- Quality release requires no warehouse or location. Released units enter Inventory → Pending Allocation on their existing FG receipt, and become dispatchable after physical placement. Partial release and placement are supported. This supersedes the warehouse-destination step described in the historical0313 notes below.
- Operations → Review PO Request includes authorized current and earlier Healthcare requests. Eligible unanswered requests enter the current review flow through the normal Review action; existing responses remain available.
- Healthcare invoice Excel includes PO Number and PO Line before Invoice Number in the main and detailed sheets. The full filtered export is retained.

**Upgrade:** apply the new Sierra Life revision `life_0027_factory_pending` through `APEX_UPDATE.bat` / the existing updater, or the established DigitalOcean PRE_DEPLOY migration gate. An installation still on0312 also applies0313's `life_0026_quarantine_ui`. Healthcare remains at `20261213_0311_workflow`. Keep the existing paired databases, configuration, signing keys and uploads. No new runtime dependency is required.

Read [0314 changes and verification](docs/RELEASE_0314.md). Earlier sections describe their original versions.

## Build 0313 • Approved Production and Quarantine interface

This complete application continues build 0312 and implements the supplied Production Distinct States and Production/Quarantine HTML designs against the real Sierra Life records.

- Pending shows preparation and a stopped line; Started shows the running machinery illustration; Completed shows finished pallets and current Quality quantities. Animations are illustrations and never create output or quality results.
- Production completion records batch number, manufacturing/expiry dates, output, waste and actual material use. There is no location field: new output enters the protected Sierra Life Quarantine location automatically.
- Quarantine retains checks, results, holds, reasons, manual release verification and the existing permission gates. Uploading a file is not required to pass a check, clear a hold or release stock. Historical attachments remain available.
- The first release of a new managed batch selects an active warehouse destination. Partial releases move only released units, use the same inventory receipt and leave the remaining and rejected physical units in Quarantine. Later releases use the recorded destination. Historical lots retain their previous physical-location representation.
- Production Completed reads Quarantine, Released and Quality Rejected totals from its linked batches, including all batch pages. Full release removes the batch from the pending queue while retaining the selected detail and release history.

**Upgrade from 0312:** apply the new Sierra Life revision `life_0026_quarantine_ui` using `APEX_UPDATE.bat` / the existing reviewed updater, or the established DigitalOcean PRE_DEPLOY migration gate. Healthcare remains at `20261213_0311_workflow`. Use the existing configuration, paired databases, signing keys and uploads; apply the pending Life migration before starting this release. No new runtime Python package is required.

Read [0313 changes and verification](docs/RELEASE_0313.md). Earlier release notes below describe their original versions.

## Build 0312 • Factory workflow and stock entry

Use **Sierra Life → Operations → Sales Orders** to select a PO and expand an item for its delivery schedules. Use **Inventory → Direct Entry** for raw opening stock. Enter each receipt once. Stock awaiting Quality release stays out of production availability. Open the **Material Shortage Report** to review and manually submit consolidated procurement requests.

A fully migrated 0311 installation needs no new schema revision or data conversion. Keep the existing paired databases, signing keys, accounts, document storage and DigitalOcean job. Healthcare remains at `20261213_0311_workflow` and Life at `life_0025_workflow`. Keep `SIERRA_LIFE/app/data/uom_catalog_0292.json` in source control and the deployment image. The trusted-device cache remains configurable up to 10 GB subject to browser quota.

See [setup](docs/FactoryFlow.md), [factory operations](docs/FactoryFlow-Operations.md) and [verification results](docs/Verification-0312.md).

## Earlier releases • historical notes

### Build 0310

The previous release restored Life Home, synchronized eligible Healthcare finished products, simplified BOM units and production line staff, and corrected signed delivery ownership. Its heads were `20261213_0310_catalog` and `life_0024_factory`. Earlier installation requirements still apply when upgrading through that release.

### Build 0309

The original factory release introduced Healthcare revision `20261212_0309_factory` and Life revision `life_0023_factoryflow`. Installations upgrading from 0308 also apply these revisions, including the Life decimal quantity changes.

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
