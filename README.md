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

This complete application continues the delivered **APEX 0322** package. It preserves one shared login, the independent Healthcare and Sierra Life PostgreSQL databases, separate transactions and migration histories, signed intercompany synchronization and permanent BIGINT identities.

- **Factory → Finished Products** is information only. It displays production, order, batch and date references; produced, quarantined, released, pending allocation, ready, dispatched and received quantities; and the production-to-receipt lifecycle. Delivery, stock correction and Warehouse action buttons are removed from this tracker. The separate Master Data product/BOM configuration remains available under its existing permissions.
- **Warehouse eligibility** reads the original controlled receipt and actual physical locations. Already released stock remains eligible when a later production-line or BOM setup problem blocks future production. Identity conflicts, unissued order revisions, quarantine, expiry, holds, missing physical placement and insufficient authoritative order capacity still block dispatch.
- **Healthcare factory requests** can express outstanding approved demand before stock is available. Sierra Life retains the signed source identities and displays the request even with zero eligible stock. Requests and Ready to Dispatch share the same stock projection; the request itself is not an extra reservation.
- **Existing records** use the original production, receipt, allocation and signed event identities. Bounded recovery checks original authenticated request evidence before repairing supported historical failures. Ambiguous or superseded requests remain for review; explicit cancellations and business rejections are preserved.
- **Warehouse operations** retain editable batch selection, partial and multiple-item confirmation, atomic stock posting and retry-safe dispatch. Dispatched remains a tracking view; signed Healthcare receipt acknowledgement updates arrival without another Life confirmation.
- **Refresh and cache** follow physical stock, holds, removals, preparation, request and receipt changes. Pagination and committed search remain server-side, and transactions always revalidate live PostgreSQL balances.

## Upgrade from 0322

Apply the additive Healthcare revision `20261214_0323_dispatch` in the selected local or cloud history and Sierra Life revision `life_0038_dispatch_repair`. Use the existing updater or `python -m deploy.predeploy_gate --migrate`. Preserve the current database URLs, instance identities, reviewed pairing, signing keys, users and uploads. No new runtime dependency, service or database is required.

Read [0323 changes and measured verification](docs/RELEASE_0323.md), [the operating sequence](docs/FactoryFlow-Operations.md) and [DigitalOcean deployment instructions](DIGITALOCEAN_DEPLOY.md). Administrator Quarantine access, Release to Inventory, password recovery, GL layout and previous approved functions are retained.

## Earlier releases — historical notes

The current operating sequence supersedes older Factory delivery buttons and duplicate Life Delivery Request navigation. The following descriptions retain their original release context.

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

# APEX GEN2 0319 — Sierra Life raw inventory and BOM correction

This complete application continues the exact delivered 0318 build. It keeps one login, the independent Healthcare and Sierra Life PostgreSQL workspaces, signed intercompany communication and the approved factory, dispatch and receiving workflows.

- **Normal raw Inventory:** receive through Direct Entry, Inventory Excel or the existing supplier receipt. Exact fractional quantities and compatible UOM conversions are retained. Eligible stock becomes usable after required physical placement. The separate Raw Lots receipt screen, routine raw inspection/release step and Customer Supplies BOM option are removed. Historical trace identities and genuine restrictions remain intact.
- **Correct BOM demand:** the latest approved BOM applies to uncommitted quantities. Pending, Started and Completed production keep their original BOM, reservations and consumption. Material requirements, shortages, Add to Production, FEFO booking and actual issue use the same canonical stock positions. No duplicate receipt or stock balance is created.
- **Flag and Remove:** authorized users act directly from Inventory on exact receipt/position identities. Flag/Unflag requires a reason. Full or partial Remove validates live stock and commitments, records one immutable movement and preserves original history. Finished-product line/customer restrictions and manual Quality controls remain enforced.
- **Live updates and performance:** affected material signals are recorded in the source transaction. Authorized views and existing maintenance reconcile only dirty pools, with lightweight unchanged checks and scoped cache invalidation. Bounded stock actions and SQL eligibility filtering avoid loading whole stock registers. Default pagination remains 10 with the numeric Enter control.

## Upgrade from 0318

This release requires **four additive Sierra Life migrations**, ending at `life_0033_material_refresh`. Healthcare remains at `20261213_0318_inventory`; its application files and previously applied migration files are unchanged.

Use the existing paired-database updater or DigitalOcean PRE_DEPLOY command `python -m deploy.predeploy_gate --migrate`. Keep `DATABASE_URL` for Healthcare `defaultdb` and `SIERRA_LIFE_DATABASE_URL` for `apex_sierra_life`, together with existing signing keys, permanent instance identities, peer records and uploads. No new mandatory environment variable, runtime dependency, extra database, worker, account recreation or Factory history transition is required.

Migration verifies existing raw receipt/position evidence before removing an obsolete routine inspection block. Real flags, holds, rejection, expiry, missing evidence and external/customer ownership remain restricted for review. Do not recreate valid stock. The authorized `tools.raw_inventory_reconcile` status/apply tool supports exact, reasoned and idempotent follow-up review without altering quantities or ownership.

Read [0319 changes, measured verification and limits](docs/RELEASE_0319.md), [factory operating sequence](docs/FactoryFlow-Operations.md) and [DigitalOcean configuration](DIGITALOCEAN_DEPLOY.md). Verification uses isolated PostgreSQL with the actual migration chains and application services. This package has not been deployed to or tested against the live ERP.

## Historical build notes

The following sections describe their original builds. The 0319 requirements above supersede older raw inspection, Raw Lots and Customer Supplies instructions. Finished-product quarantine and manual release remain required.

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

# APEX GEN2 0316

## Fix Sierra Life Pending Allocation page loading

- Fixed an ORM query error introduced in build 0315: a SQL comparison used the `Batch.dispatched_qty` Python property as a bind value. PostgreSQL cannot adapt a Python `property` object; this could cause the page to fail with “Unable to load Pending Allocation data.”
- Pending Allocation now uses a real mapped-column `released_qty > 0` to verify Factory QA release lineage; the separate authoritative live Unallocated inventory balance still decides whether released stock belongs in the pending placement queue.
- Keep the 0315 independent Warehouse permission: authorized Pending Allocation staff can place QA-released stock even without being assigned to the production line.
- No migration, data rewrite, duplicate receipt, stock movement, permission expansion, or change to Healthcare. Existing pending Factory batches and warehouse allocations are preserved.

Deploy the complete ZIP using your normal paired-database updater / DigitalOcean process. After deployment, sign in to Sierra Life → Warehouse → Pending Allocation, select Factory Quality Release and search your batch. Confirm the queue loads, a pending batch can open the Place screen, and physical placement remains transactionally constrained.

Source and syntax checks were performed without a live deployed PostgreSQL database. Verify in staging before production; this is a code fix, not a repair of inconsistent historical records.

# APEX GEN2 0315

## Build 0315 • Factory Quarantine release visibility correction

Fix the Sierra Life Warehouse → Pending Allocation view for Quality-released production output. Authorized Pending Allocation staff can see the FGR factory receipt even without Production-line assignments or customer-order scope; the stock/receipt identity remains validated again before physical placement. The protected interim stock position displays as **Pending Allocation (Quality Released)** instead of suggesting an actual `SL-QUARANTINE – Unallocated` warehouse location, and Inventory links to the pending queue. No additional stock receipt, physical movement or new warehouse location is created by this correction.

Existing successful releases and FG receipt identifiers are preserved; refresh Warehouse → Pending Allocation, select **All Sources** (or **Factory Quality Release**) and search the FG batch or FGR reference. Verify the Warehouse employee has `pending_allocation` view/edit permission. A missing inbound receipt (if historical data is inconsistent) requires reviewed repair; this build deliberately does not fabricate missing inventory history.

No database migration is required on top of 0314; production and intercompany data remain unchanged. Live PostgreSQL and web-browser end-to-end verification are still required in your deployed ERP.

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

## Build 0308 — reviewed Administrator identity confirmation

The remaining Save Access error can originate from the reviewing Administrator’s older Life actor. Confirm an existing unanchored same-person Administrator binding only through the new signed, explicitly approved review; no identities, historical grants, or business records are reassigned. See [the 0308 guide](docs/ADMIN_IDENTITY_REPAIR_0308.md). No new migration or dependency from 0307; verify on staging before production.

## Build 0307 — global Life identity review and retained historical actors

Continue the normal reviewed upgrade with Life revision `life_0022_retired_actors`; Healthcare remains at `20261211_0305_pairing_repair`. The new archive preserves the original local actor IDs and historical references, including the reported mirrored order/master references. Global discovery detects stale account incarnations even with unchanged email. All retirement remains administrator-reviewed; protected or unresolved writable intercompany references stop the plan. No existing user is automatically repaired on deployment. See [the 0307 identity repair guide](docs/IDENTITY_REPAIR_0307.md) for the exact commands and limitations. Verify against restored staging PostgreSQL databases before using in production.

## Build 0306 — reviewed Life user identity retirement

This targeted update continues 0305. Existing reciprocal database pairing is preserved. A signed, explicit retirement plan can disable stale Life login projections while preserving their local actor IDs, original grant rows and historical business references. Current Healthcare users must receive fresh reviewed permissions; no historical permissions are transferred automatically. The account-incarnation checks also reject stale identity commands and incompatible legacy login bindings.

Apply Life revision `life_0021_identity_repair`; Healthcare remains at `20261211_0305_pairing_repair`. See [the identity review and recovery procedure](docs/IDENTITY_REPAIR_0306.md) for safeguards, commands and verification limits. Deployment does not automatically repair any user identity. Verify the update on independent restored databases before production use.

## Build 0305 — reviewed database pairing and Sierra Life access

This release continues the complete DigitalOcean-ready 0304 application. It replaces generic pairing failures with direction-specific identity diagnostics and adds an authenticated, administrator-reviewed pairing-only repair. No database UUID, Factory history, mapping, pending business event or existing permission is reset. The approved User Access interface remains unchanged.

Apply the new Healthcare `20261211_0305_pairing_repair` and Life `life_0020_pairing_repair` forward revisions. Then run `python -m tools.pairing status` to inspect the deployed state. Missing/incorrect peer records require the explicit signed plan/apply process; deployment never overwrites a conflicting pairing automatically. `python -m deploy.predeploy_gate --check --require-pairing` provides a strict, read-only reciprocal check.

Access synchronization reuses the original outbox/inbox operation, bounds the Save Access acknowledgement wait, and retains precise pending/rejected results. Repeated local pair checks use one indexed query per transaction. Existing business cache, allocation rules, invoice calculations and all earlier performance improvements are preserved.

See [0305 release details](docs/RELEASE_0305.md), [reviewed pairing repair](docs/PAIRING_REPAIR_0305.md), [0305 performance and verification](docs/PERFORMANCE_0305.md), and [DigitalOcean deployment](DIGITALOCEAN_DEPLOY.md). The application was verified against isolated PostgreSQL fixtures; this ZIP does not claim that production peer records have already been repaired.

## Build 0304 — business cache, smart filters, allocation and invoice remarks

Build 0304 continues the complete 0303 application. Both independent PostgreSQL workspaces now share one approved browser business-data cache engine. Trusted devices progressively retain requested records in IndexedDB, default 50 MB with 10/25/50/100/250/500 MB maxima. Current authorization, signed query receipts, database-local revisions and bounded changes protect reuse. PostgreSQL remains the authority for every transaction.

Auto Allocation starts with lightweight controls only. Search/Enter commits Schedule Date, overdue, Area, Facility, Tender Type, multiple Item Types, Item and PO text filters. Saved Allocations load only when selected. Existing FEFO, positive-only saving, PO Coverage Target and reporting remain intact.

Invoice main filters group the requested pending stages while detailed statuses remain visible. Invoice Update Excel accepts optional independent Remarks, including remarks-only workbooks, with permanent per-invoice normalized deduplication that survives edits/deletion. Authorized authors can edit and delete remarks in Invoice View; only the Remarks section refreshes.

Apply Healthcare `20261210_0304_invoice_remarks` then `20261210_0304_business_cache`, and Life `life_0019_business_cache`, through the existing reviewed local/DigitalOcean migration process. Do not reset, merge or stamp database histories. No new runtime dependency, database, service or background worker is required.

See [release details](docs/RELEASE_0304.md), [cache architecture and complete submodule coverage](docs/BUSINESS_DATA_CACHE_0304.md), [measured performance](docs/PERFORMANCE_0304.md), [local update instructions](START_HERE.md) and [DigitalOcean deployment](DIGITALOCEAN_DEPLOY.md).

Build 0303's independent User Access synchronization/error handling, Build 0302's positive-allocation protection, Build 0301's dynamic Sales PO editor and Build 0300's single Schedule Date range control remain included.

## Build 0301 — Sales PO entry and dynamic line columns

Load or check the PO number first. Step 1 uses common or independent Multiple
values for Area, PO Type, Facility Name, Facility Type and Delivery Mode. Step 2
shows only applicable classification columns and authorized inline unit price
and VAT controls. Existing product lines derive their own classification modes;
review common-value changes before saving. Historic PO date, delivery type and
location remain available to existing secondary-data paths. PO Currency stays
in Additional Information. Sales requests retain Staff approval and capture
per-line Area. Apply the new Healthcare revision `20261210_0301_approval_area`
through the existing migration gate. Sierra Life migration history is unchanged.

## Build 0300 — single Schedule Date range calendar

Choose POs again supports an inclusive start and end date using one Schedule
Date range calendar. Selecting one day sets both bounds to that day; clearing
the calendar removes both. Existing overdue filtering, including the end-date
limit, remains unchanged. Both bounds are applied during demand filtering,
PO detail, stock summary and calculation, and are retained in saved plans and
Excel settings. Older lower-bound-only plans retain their original scope. The
0299 displayed PO Coverage correction and all allocation/booking logic are
unchanged. No schema migration or dependency is required.

## Build 0299 — Auto Allocation schedule filter and reported PO coverage

New Choose POs allocations use one Schedule Date (the existing inclusive
lower bound) with Include Overdue Schedules. The removed upper-bound field
is not sent by the new workspace. Previously saved ranges remain effective
only for those plans' server-side recalculation and confirmation; their
original filter evidence is retained. New plan requests ignore the old upper
bound. PO Coverage displays current allocated quantity divided by the
operational open quantity shown on the row, multiplied by 100, or 0% when
allocation or open quantity is zero. Saved pending rows use live open qty;
confirmed history uses its recorded open qty. Review, saved details and full
Excel use the same reporting calculation; Excel coverage is numeric percentage
points. The PO Coverage Target rule, FEFO, item limits, area priorities and
booking/accounting logic are unchanged. No new migration is required.

## Build 0298 — Auto Allocation workspace and exact delivery document lookup

Healthcare Auto Allocation now follows the supplied Aurora workflow. Choose
POs starts with authorized line-level filters and item selection, then the
matching POs, allocation rules, item limits and area priority. Excel Upload is
an independent exact-quantity workflow using the five-column template. It
validates the complete upload against permanent PO Line and Item identities
before allocation. Both methods use actual eligible stock, shelf life and FEFO.

Choose POs uses two passes. The first takes the maximum of the coverage target,
distribution target and applicable small-line target, capped by open demand,
then follows area priority and due date. The second follows the earliest due
date across all areas. Excel uses only its validated quantities, shelf life
and FEFO, with earlier-due lines competing for limited stock. It does not apply
the Choose POs coverage, distribution, small-line or area rules.

Review keeps each PO Line together with expandable batches, page controls and
the stock summary below. Removal and restoration retain audit evidence.
Allocation reports cover the complete plan, including confirmed history,
independently of the visible page and filters. Guarantee Letters use the
existing approved wording and artwork; planned letters are explicitly marked
as drafts until a canonical booking exists.

Saving a named allocation stores a pending plan and its input snapshots. It
does not reserve stock or create a booking. Saved Allocations lets authorized
users choose a future delivery date and, where applicable, an actual New or
Approved ASN. Confirm revalidates the current PO, stock, shelf life, access and
ASN before using the canonical booking and reservation services. A confirmed
line leaves the pending table and remains available in history and exports.
Pending deletion preserves confirmed records and legitimate legacy stock
reservations. Existing saved and legacy allocations remain accessible.

Invoice and Delivery Note connection dialogs now check an exact document
number only after Check or Enter. Opening or typing does not load a document
register. The result contains the authorized header; Connect loads only the
selected document's details. Lookup does not compare the document's PO with
the originating booking's PO. Stock preparation and final confirmation retain
their existing physical, item, quantity, coverage, return and access checks.
Bounded reads, cancellation and retry handling protect the lookup workflow.

This build retains the single login and separate Healthcare and Life
PostgreSQL databases, sessions and migration histories. No new schema
migration or dependency is required. Healthcare remains at
`20261209_0296_e_inv_number`; Life remains at `life_0018_user_access`. Use the
existing reviewed local update or DigitalOcean PRE_DEPLOY process. Application
startup does not apply migrations. All Build 0297 invoice corrections and
Build 0296 bilingual PDF resources remain included.

## Build 0297 — consistent historical and current invoice follow-up

Celiac, Low Protein and Gluten Free tenders share the existing RGR reference
workflow while retaining their commercial PO Type. Proforma ASN updates no
longer validate unrelated legacy ASN dates. Regular ASN Number and Delivery
Date requirements remain applicable to the actual ASN workflow, including
Marketplace ASN routing and the ASN portion of mixed invoices.

Historical and new invoices use the same rules for current reference, status,
receipt and payment actions. Existing imported references, recorded payments
and unknown historical dates remain preserved. Historical Exempt continues to
describe physical delivery accounting. Later quantity increases retain their
applicable delivery obligations without erasing earlier document evidence.

The correction applies through the existing projections and services. No data
rewrite, manual resave or new migration is required. Healthcare remains at
`20261209_0296_e_inv_number`; Life remains at `life_0018_user_access`. Retain
the existing local/PRE_DEPLOY process and all bundled PDF and deployment assets.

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

## Build 0295 — unified workspace User Access

The existing User Access screen now presents installed submodules in one compact
matrix, with independent View and Edit columns for Healthcare and Life. Main
modules are headings; unavailable workspace cells stay blank. Edit includes the
submodule's ordinary activities while existing record scopes, business rules and
cross-module checks remain enforced. Search, workspace filters, counts and
confirmed workspace bulk actions preserve unsaved selections. New ordinary
accounts receive no business grants unless explicitly selected.

Workspace access follows actual submodule grants. The old Factory Account flag
is derived compatibility metadata only. Existing mixed activity rights retain
their exact legacy snapshot and a review indicator until an administrator
explicitly chooses a new level. Protected Administrator and existing Sales,
staff-record and Factory supplier scopes remain separate.

Healthcare changes commit locally; Life changes use the existing signed,
versioned outbox/inbox and show Pending until acknowledged. Pending revocations
deny stale Life access on the next protected request. Retry reuses the same
operation. User identities, credentials and historical business data remain
unchanged. Apply Healthcare `20261209_0295_user_access` and Life
`life_0018_user_access` through the existing local/PRE_DEPLOY process before
starting the updated application. No new database, dependency or setting is
required.

## Build 0294 — explicit Celiac shortage decisions

Celiac Stock Preparation now provides a compact Unable to Supply action beside
Allocate Qty for each requested line with outstanding coverage. A single reason
popup handles confirmation, editing and undo. Unprepared lines remain Awaiting
Allocation; partial shortages preserve all prepared stock. Allocation changes
invalidate obsolete shortage confirmations, and final submission identifies any
selected lines that still need stock or an explicit shortage decision.

The existing preparation JSON, revision checks and audit history retain each
line-specific decision. No database migration is required for this build. The
approved Summary PDF includes actual allocations and confirmed shortage reasons;
a submitted response keeps its decision snapshot while a later draft is edited.
Both workspace migration histories, Celiac Holding, acceptance and deployment
configuration remain in place.

## Build 0293 — shipment destinations and verified intercompany receiving

Sierra Life port clearance now requires an explicit Arrival Location in the
existing confirmation dialog. Life-bound shipments retain the Life receiving
process. Healthcare-bound shipments use the existing signed outbox/inbox to
verify distinct items, retain permanent mappings and create an incoming entry
in Healthcare Warehouse Receipt. Missing items or a communication outage do
not prevent recording actual port clearance. Mapping readiness is separate from
the physical shipment status.

Authorized users can resolve items from the same Shipment page or change the
destination with a reason before warehouse arrival. Healthcare mapping and
creation enforce Healthcare Item Master and Supplier permissions. Healthcare
receiving-unit evidence explicitly confirms the same physical unit; quantities
are never automatically converted. A pending item blocks the entire arrival
confirmation, while partial good/damaged/missing receiving remains available
after all items are verified and arrival is confirmed.

The Life source transaction grants exclusive, versioned arrival authority.
Stale or withdrawn receiving entries cannot obtain that grant. Once granted,
the destination is locked while its acknowledgment completes; retries reuse the
same operation. Physical receipts and inventory belong only to the selected
workspace. Healthcare progress updates the original Life procurement records
through signed events without creating Life physical stock or fake Healthcare
Purchase Orders. Source and destination identities remain independently qualified.

Apply Healthcare `20261208_0293_arrival_routing` and Life
`life_0017_shipment_arrival` through the existing PRE_DEPLOY process before
starting this build. Existing histories, quantities and completed receiving
destinations are retained. An older unarrived shipment with no reliable
destination requires authorized destination selection. No new database,
dependency, worker or environment setting is introduced.

## Build 0292 — compact Delivery Requests and Sierra Life Item units

Healthcare Sales submission confirmation fits the dialog width with wrapped
Item Names and compact quantity columns. Standard PO replacement places the
searchable Item selector, Required Qty, FEFO stock rows, live counter and Add to
Response in one container. Adding validates current eligible stock on the
server, retains exact batch/location identities, then clears only the current
item. Continue to Review validates the prepared response and protects unadded
selections. Existing final Review, Summary PDF, partial supply and submission
remain in place; preparation performs no physical movement.

Sierra Life Item Master displays Item Code, Item Name, Unit of Measurement and
Supplier Name. Add/Edit Item uses canonical Supplier and UOM identities with a
bounded searchable dropdown and inline Custom Unit option. Custom creation and
item save share one transaction; recognized aliases reuse existing units.
There is no separate UOM submodule. Units used by established transaction history
cannot be changed through ordinary Item Master editing.

The packaged catalog contains 1,756 active Recommendation 20 units and 388
applicable Recommendation 21 package count units from UN/CEFACT's official
2021 workbooks. Source revisions and file hashes are retained. Withdrawn,
deprecated and nonmeasurement cargo/material classifications are excluded.
Symbols such as mg/Mg and ml/Ml retain their distinct meanings. Excel uses
qualified official names and codes so scientific units round-trip exactly.

Apply the new Life-only revision `life_0016_item_units` through the existing
reviewed migration/PRE_DEPLOY process before starting the updated app. It adds
BIGINT UOM relationships, seeds the bundled catalog once, preserves legacy unit
text and flags missing/ambiguous values without invented defaults. Older hidden
Item metadata remains stored; new Life items do not require Healthcare-specific
NUPCO or Item Type fields. Stock and financial quantities are never converted.
Healthcare remains at `20261208_0289_celiac_response`. The Healthcare Item Master,
Celiac workflows, Quick Modules and independent database architecture are retained.

## Build 0291 — item-first standard Sales PO replacement selection

For ordinary Healthcare PO Delivery Request replacement, search and select one
eligible item before entering its actual required quantity. Show Stock loads
only that item's eligible FEFO positions. Checking rows fills up to the remaining
required quantity; deselection and target corrections recalculate locally.
Add to Response & Select Next Item preserves added stock and clears the current
item. View Selected Stock, edit, review, Summary PDF and final Send continue
using the existing preparation and coverage services. Per-item targets are
validated in the existing canonical compiler. Original coverage remains distinct
from physical replacement quantities. There is no new reservation or movement
at preparation time. Celiac Holding and Celiac responses are unchanged.
No new migration, dependency, or deployment setting is required from 0290.

## Build 0290 — approval preview and Celiac Holding quantity management

This complete application continues build 0289. First Delivery Request approval
now replaces its temporary preview with the selected request's authoritative
information and authorized actions. Failed loads provide Retry; selecting another
record ignores an older response. Approval decisions retain existing permissions,
version checks, rejection reasons, notifications and audit history.

Celiac Holding separates original Held Qty, accepted Qty Used, Released Qty,
Cancelled Qty, Qty Remaining, pending commitments and Available for Allocation.
The register, item/batch/location details, customization and exports use the same
existing action and position records. Cancel Holding offers full cancellation or
partial release with mandatory reasons and protection of pending allocations.
Creation starts with Item search, Quantity to Hold and explicit Show Stock. Each
selected FEFO row fills only its eligible quantity and the remaining target.
Multiple items, edits and batch choices stay in one prepared Holding until final
atomic Save. Creation and logical release retain original physical locations.

The 0289 Celiac response workflow, acceptance-only staging, exact document lookup,
ordinary PO replacement workflow and independent workspace databases remain.
No database schema, dependency or environment change is introduced by 0290.
Healthcare remains at `20261208_0289_celiac_response`; Sierra Life remains at
`life_0015_stock_indexes`. Existing PRE_DEPLOY checks remain required.

## Build 0289 — exact document lookup and Celiac Holding responses

This complete application continues build 0288. Healthcare Transfer Out document
selection opens immediately with an empty number field. Check Invoice or Check
Delivery Note validates only the entered identity through the existing connection
and delivery-coverage rules. No candidate search runs on opening or typing.

Celiac Holding uses the existing IN_PLACE reservation architecture. Eligible
stock can be reserved without an ASN, request, invoice, Sales PO or booking,
retaining the original batch, rack and inventory allocation. Ordinary booked
physical staging remains available separately. Releasing unused pool stock
removes its logical reservation without a reverse physical movement.

New Celiac responses retain requested-item selection and the approved delivery
calendar, with an independent Replace choice per selected line. An item-level
Allocate Qty popup uses Celiac Holding balances, automatic FEFO and optional
manual batches for Original Only lines. Explicit Add actions save exact claims;
Done closes the popup. The prepared summary, stock details, edits, removals and
existing Summary PDF remain available before final Submit. Actual replacement
units and declared original coverage remain distinct under the existing rules.
Submit does not move stock. Authorized acceptance stages only accepted quantities
through the existing booking and internal movement services. Rejection, expiry
or cancellation releases response claims back into the general Celiac pool.

Ordinary PO response workflows retain their existing screens and coverage rules.
Only replacement stock selection adds a required actual-quantity target, the
existing FEFO table and a local selected/remaining counter. Private/Cash and
historical completed responses retain their established workflows.

Healthcare adds the additive revision `20261208_0289_celiac_response` after
`20261208_0288_po_routing` in both existing local and cloud histories. Historical
holdings stay GENERAL; historical offers retain their original behavior. New
BIGINT preparation and claim identities link existing records, without another
stock ledger or database. Sierra Life remains at `life_0015_stock_indexes`.
The one-login/two-database architecture, Quick Modules, invoice optimizations,
3D Warehouse and production deployment settings remain included.

## Build 0288 — Marketplace ASN PO and individual PO line types

This complete application continues the delivered 0287 build. In Healthcare,
Add/Edit Sales PO supports Multiple entry mode with an actual PO Type Master
selection for each product line. A saved PO summary is derived from its real
line assignments. The compact ASN PO control routes applicable Marketplace
lines through the existing ASN workflow while retaining their commercial type.
Sales requests continue through the existing approval process.

Existing classifications require an authorized reason and an actual-record
confirmation. Eligible invoices can adopt the new workflow; processed invoices
retain their established route, references, approvals and financial evidence.
Invoice line snapshots keep commercial PO identity separate from processing
family. The same safeguards apply to confirmed Excel type corrections.

Healthcare adds `20261208_0288_po_routing` after
`20261208_0286_reference_empty` in the existing local or cloud lineage. It starts
existing PO flags as false and records established invoice routing once.
Sierra Life remains at `life_0015_stock_indexes`, with no functional or schema
change. Existing 3D Warehouse, Quick Modules, invoice status rules, paging,
quantity calculations, source identities and independent database connections
remain included. Deployment instructions are in START_HERE.md and
DIGITALOCEAN_DEPLOY.md. No live deployment is part of this package.

## Build 0287 — direct 3D Warehouse access and immersive Full View

This complete application continues build 0286. The 3D Warehouse module opens
its existing authorized live viewer directly from the launcher and applicable
module links. Saved Quick Modules keep their stable viewer identities.

The existing viewer control toggles Full View and Exit Full View. Full View
shows the interactive warehouse and its existing location/inventory details
panel across the viewport, hiding external ERP headings and navigation. The
same control or Escape restores the normal layout. The renderer, camera,
selected warehouse/location/item, display options and loaded inventory remain
in place; switching does not reload the page or request inventory again.

Warehouse geometry, rack names, stock appearance, quantities and permissions
are preserved. The invoice and compact-navigation improvements from 0286 remain.
No database migration, dependency, worker, service or environment change is
introduced. Healthcare stays at `20261208_0286_reference_empty` and Sierra Life
at `life_0015_stock_indexes` in their existing independent histories.

## Build 0286 — consistent invoice actions and compact module navigation

This complete application continues build 0285. All invoice views use the same
authoritative Next Action. Saved GR Status fields remain independent and retain
their selected positions and widths; a compact Next Action indicator stays
visible when those saved fields omit it. Updates retain the current page,
selection, filters and scroll position.

Empty references have no active approval status or Added Date. Existing valid
references initialize as Submitted unless independent decisions or downstream
evidence establish another status. Independent approvals and rejections remain
separate from reversible downstream approvals. Unknown historical reference
dates remain unknown. Healthcare revision `20261208_0286_reference_empty`
normalizes these existing values once, archives genuine orphan approval/date
evidence before clearing its active fields, and preserves original invoices,
financial records, cancellations, deletions, connections and inventory records.
It follows `20261208_0285_invoice_delete` in the selected local/cloud history.

Both workspaces render the compact Back to parent module action first in the
existing applicable toolbar. Parent names and routes come from the authorized
module registry. The old standalone navigation section is removed; existing
solid disclosure triangles, Page Info, personalization and Quick Modules remain.
Sierra Life has no new business migration and stays at `life_0015_stock_indexes`.
No dependency, database, background request, worker or service is added.

## Build 0285 — bulk dates, Review corrections and retained invoice deletion

This complete application continues the delivered 0284 build. Bulk Invoice Entry
includes an actual Invoice Date for each invoice group and a common date control.
New current rows default to the Saudi business date; historical rows require
their original date. Grouped dates are validated before the existing atomic save.
Review accepts validated page-refresh context separately from its strict business
fields, so a missing date can be corrected without re-entering established data.

Partial and Full Cancellation retain their existing behavior and reserve the
invoice number. Cancel & Delete performs the existing full cancellation and
marks the original invoice Deleted. An eligible previously cancelled invoice can
also be marked Deleted without another quantity reversal. Deleted records remain
read-only in Cancelled Invoices, with their original number, permanent ID, audit
and connections. A reused number creates a separate new invoice ID. Payment,
external-processing, delivery-coverage and reconciliation safeguards remain.

Apply Healthcare revision `20261208_0285_invoice_delete` through the existing
selected local/cloud history after `20261208_0284_reference_status`. It adds
retained deletion metadata and replaces unconditional number uniqueness with a
unique index for non-deleted invoices. Existing business values are preserved;
no historical invoice dates are backfilled. Sierra Life remains at
`life_0015_stock_indexes`. No dependency, database, worker or service is added.
All 0284 workflow, warehouse and bounded-loading changes remain in place.

## Build 0284 — invoice Next Action and reference corrections

This complete application continues the supplied 0283 Stock Update build.
Healthcare invoices share one reference-derived Next Action across cards,
previews, full detail, register filters, summaries, Action Required and exports.
Reference rows separate Reference, Status, Added Date and Action; ASN retains
its Delivery Date beside its number. GR/POD stays in the existing top control.
Submitted, Approved and Rejected decisions remain distinct from approvals
derived automatically from subsequent references. Authorized corrections and
removals follow downstream dependencies and retain the existing audit trail,
historical import evidence, payment protections and physical connections.

Next Action is included in new invoice card layouts. Existing saved field
choices and order remain authoritative. Marketplace continues to use shared
submission identities and individual invoice NUPCO GR references. Direct
Customers retain POD-based Next Action with independent payment tracking.

The realistic 3D rack tickets display actual saved rack location names without
technical location references. Published geometry, stable identities, picking,
stock calculations, brown/white/mixed cartons and the compact batch table remain.

Apply the additive Healthcare revision `20261208_0284_reference_status` through
the existing selected local/cloud history. It follows
`20261207_0281_stock_indexes` and adds reference-decision provenance to existing
invoice and Marketplace records. Sierra Life stays at `life_0015_stock_indexes`.
Both business databases, independent sessions and signed communication remain.
No dependency, database, worker or service is added. Follow START_HERE.md or
DIGITALOCEAN_DEPLOY.md for the existing reviewed migration procedure.


## Build 0283 — live warehouse and stationary Quick Modules

Continue the complete 0282 application from this root. The existing 3D Warehouse
Map uses the selected warehouse's published layout and actual Location Master
identities, with local realistic rack, pallet, carton and industrial materials.
Shelf details, stock search, Holding Area, damage history, reports and relocation
use the existing authorized inventory services. Locations without saved geometry
are identified for Layout Designer configuration; they are never placed on
estimated shelves. Camera, walkthrough, minimap and visualization controls run in
the browser. Warehouse assets load only on the warehouse page.

Quick Modules docks inside the non-scrolling Aurora shell, immediately beside
the actual main scrollbar. Its saved side and height survive navigation and
resizing; only an intentional completed position change is persisted. Existing
user/workspace preferences, cache, routes and permissions are retained.

This release preserves the 0282 features below and the existing migration heads.
No new database, migration, dependency or server process is required.

## Build 0282 — compact, stable Aurora workspaces

Continue the complete 0281 application from this root. This release retains the
existing deployment configuration, database histories, business rules and
current-page loading. It does not require a new database migration.

- Invoicing retains its main Back to Operations Modules navigation. The selected
  invoice preview now offers Full View at a dedicated Invoice-ID route. It uses
  the same details and actions and returns to the current register state.
- Register presentation is prepared before its first visible render. Source
  backing tables stay hidden; a local Aurora placeholder covers initialization.
  Saved table widths, ordering and formatting are applied before that table is
  revealed. Selected Delivery Requests use the compact shared loading structure.
- Quick Modules retains its database-owned shortcuts, order and dock location.
  A small user/workspace-scoped cache restores the UI across module navigation;
  current authorized registry metadata and compact version checks keep it current.
- Page Info appears after Card Customization on applicable registers. Collapse
  the page heading, description and page actions to release working height while
  retaining navigation, filters, pagination and selected-record actions. Choices
  save in the existing PostgreSQL user preference owner per workspace and page.
- Healthcare Sales and Warehouse Delivery Requests share the same compact summary
  with actual saved destination, replacement permission and complete date ranges.
- Warehouse Holding displays Move to Holding Area. Its IDs, routes, permissions,
  existing shortcuts and booked-stock relocation workflow are unchanged.

Registers still default to 10 records. Selecting 100 loads only the current
page's card/list information. Record details and detailed history load when
selected or opened. No automatic first-record selection is introduced.

No production deployment is performed by this package. Follow START_HERE.md or
the existing DigitalOcean procedure for your independently verified environment.

## Build 0281 — efficient ERP registers

Continue the complete 0280 DigitalOcean application from this root. Sales PO,
Inventory, Item Analysis and the remaining operational registers separate their
matching record identities from page detail. Existing Invoice improvements and
financial rules are retained. A normal register starts with ten records and an
empty preview; use the numeric page-size control and press Enter to change it.

Open a summary, filter section, selected record, history or stock breakdown to
load the information that section needs. Home loads the employee's configured
widgets independently. Page changes and card-field updates retain the Aurora
layout; changing only card widths does not fetch business records.

Elapsed temporary Sales response holds no longer reduce availability while
waiting for the existing bounded expiry scheduler. Audited expiry transitions
still use the original service. Indefinite physical holdings keep their existing
release and confirmation rules. Both workspaces retain their own authoritative
quantity rules, permissions and database transactions.

Build 0281 adds two partial covering indexes for internal stock movements in each
workspace. The Healthcare head is `20261207_0281_stock_indexes` in its selected
local/cloud history; Life uses `life_0015_stock_indexes`. The reviewed migration
path creates these non-unique indexes concurrently, reuses equivalent indexes
and preserves business rows, constraints and all earlier migration files.

### Permanent development rules — mandatory for current and future modules

**Rule One — independent business databases.** One application and one login
system serve two independent workspaces. Sierra Healthcare uses `defaultdb`
through `DATABASE_URL`; Sierra Life uses `apex_sierra_life` through
`SIERRA_LIFE_DATABASE_URL`. Keep separate SQLAlchemy sessions, transaction
boundaries and Alembic histories, with signed outbox/inbox communication. Never
add a module database, reporting database, cross-database business write or
fallback from one workspace to the other.

**Rule Two — permanent identities.** Every persistent entity has a PostgreSQL
BIGINT primary key and appropriate BIGINT foreign keys. Preserve existing
relationships and human-readable references. Cards, tables, columns and controls
use stable technical identities. Display text and row positions are never
substitutes for authoritative record relationships.

**Rule Three — efficient loading with accurate business results.** Apply all of
the following to every new or changed register and its related services:

- Apply authorization, complete-database search, filters and deterministic
  sorting before selecting parent IDs for the requested page. Use permanent IDs
  as sorting tie-breakers. Default to ten records and do not automatically select
  the first record.
- Prepare card quantities and display fields for those IDs. Fetch details only
  for the selected record, with bounded child pages or incremental loading.
  Parent totals and final transactions always use all applicable children.
- Evaluate calculated filters and sorts globally when explicitly requested.
  Keep exact counts and authoritative invoice, DOE, booking, hold, inventory and
  financial formulas. A display cache must never authorize a transaction.
- Load summaries, filter options, histories, stock batches and visualizations
  when opened. Load configured Home widgets independently. Opening Quick
  Modules, customization, a popup or a browser tab must not reload a register.
- Batch related lookups and use scoped aggregation, selected columns and indexed
  EXISTS conditions. Avoid unrestricted ORM graphs, hidden off-page HTML,
  repeated expensive queries and per-record queries for a page.
- Keep upload validation and confirmation complete and atomic, with batched
  lookups and bounded previews. Export the entire authorized filtered scope
  using streamed database rows and memory-conscious workbook generation.
- Refresh affected records or the current page after a real change. Preserve
  applicable filters, selection and scroll. Cancel obsolete browser requests,
  guard against out-of-order responses, and isolate a secondary error with a
  local retry while the main register remains usable.
- Return connections after each request and roll back failed transactions. Use
  the existing bounded scheduler; do not move bulk maintenance into normal list
  requests or increase workers, pools and timeouts to mask inefficient queries.
- Check actual PostgreSQL execution plans and representative large datasets.
  Verify before/after business results, permission scope and both workspace
  boundaries. Add indexes only for measured access paths, without duplicates,
  using additive migrations and the existing deployment gate.

The shared request observer logs slow list/detail/report requests and significant
database failures using workspace, endpoint, category and elapsed time. It omits
SQL parameters and business payloads. PostgreSQL query cancellation, lock waits,
connection exhaustion and application memory errors have distinct categories.
Gunicorn worker timeout or process termination remains visible in the existing
process/runtime logs. Keep the current deployment resource and pool settings.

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

The included Healthcare head is 20261207_0281_stock_indexes in both independent
local/cloud histories. Sierra Life's head is life_0015_stock_indexes. Existing deployment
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

Build 0311 isolated verification and measured limitations: [verification record](docs/Verification-0311.md).
