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

## One changeover from the original 0343

Use the two complete source trees in order. Publish each as a separate commit to the existing auto-deploy branch with the Dockerfile at the existing repository root. Include hidden Git and Docker files. Keep local secrets and the private App Spec outside the source. Avoid overlapping pushes. The compatibility commit has to serve requests before the second commit is published.

1. Record the live deployment ID, Git commit and current database recovery points. Preserve a coordinated backup of both databases. Check direct PostgreSQL connectivity, credentials and capacity during overlap. Test against a private restore at production scale before relying on the timing figures in this package.
2. **Push the 0343 compatibility application.** Keep the installed Stage 2 App Spec, its job, the two current workers and all existing runtime bindings. The job checks both databases without applying a revision or running notification reconciliation. The currently serving strict release continues to use its existing schemas.
3. Wait until the compatibility deployment is **Active**, the original instances have terminated and both workspaces open with the existing session. Save this deployment ID and Git commit for rollback. Verify the public readiness response below. The old strict release reports `0343-release`. The compatibility application reports `0343-compat`.
4. **Push 0346 with all 0344 and 0345 features.** The same job applies the reviewed migrations directly. There is no intermediate 0344 or 0345 application deployment, YAML upload, change of stage or approval variable. A legacy drained value carried by an earlier App Spec is inert. The old application can serve at each verified intermediate state. The new web service requires both completed histories.
5. Check successful job and web startup logs. Verify HTTP 200 from both probes, `X-APEX-Rollout: 0346` and `X-APEX-Schema-Protocol: expand-v1` from readiness. Wait for all earlier workers to drain before using the new workflows. Verify login continuity, workspace switching, an existing invoice, stock position, receipt and the pending signed message queues. Review the new submodule grants with the appropriate administrator.

```sh
curl -fsS -D - "$ORIGIN/readyz"
curl -fsS "$ORIGIN/healthz"
```

Set `ORIGIN` to the unchanged HTTPS origin. Use normal authentication for private business checks. Do not put secrets or production data into logs.

| Database | Original 0343 | First expansion | Required by 0346 |
| --- | --- | --- | --- |
| Healthcare cloud | `20261217_0337_adjust` | `20261217_0344_inventory` | `20261217_0345_notes` |
| Sierra Life | `life_0049_adjust` | `life_0050_remarks` | `life_0050_remarks` |

The application release and migration identifiers have different numbering. No extra schema revision is required for the deployment changes. Production must already have the correct identities, peer rows, verified Life cutover and independent Alembic histories. The job refuses to initialize an empty or mispaired production database.

## Future releases

A normal push of the next complete release is sufficient for supported backward-compatible changes. Keep the same Stage 2 configuration. The package validates the actual parent edges and content of both migration histories. The job evaluates all pending steps before changes, checks both live targets and serializes competing jobs. Independent transactions never span the databases. A prepared preview is bound to its database identity, schema fingerprint and source digest. The coordinator's PostgreSQL session locks must still be present when a production step starts and commits.

New migrations use the existing versioned source trees and SHA-256 inventories. For Healthcare, append identical new revision modules on both retained paths. Use the Life lineage only for Life changes. Generate the new integrity entries as part of development. No operator approval string is involved.

For the standard automatic path use a single literal parent, ordinary literal Alembic operations and stable names. Existing relations can receive nullable columns with no default. New tables can use BIGINT identity primary keys, matching references, uniqueness constraints and indexes on those new tables. A simple literal SQL ADD COLUMN for a nullable type is supported too. Keep new model reads behind the new build's readiness contract. Verify old readers, writers, signed events and any new record semantics as part of release review.

```python
from alembic import op
import sqlalchemy as sa

def upgrade():
    op.add_column("invoices", sa.Column("external_label", sa.String(100), nullable=True))
```

The example illustrates an operation only. It does not run in this build. The program derives the allowed forward path from actual migration modules. There is no revision-number comparison or wildcard acceptance. The initial 0344 and 0345 SQL is pinned by content. Later supported steps atomically append authenticated ancestry information to the PostgreSQL comment on the correct Alembic version table, preserving prior operator text. It is bound to the exact revision, source hashes, profile, database, workspace and reciprocal identities using a purpose-specific key derived from the existing secret. Keep comments in backups. Never copy a receipt between databases, edit it manually or rotate keys during overlap. Web processes only verify. Damaged or unrecognized evidence fails closed.

The source checker is intentionally conservative. It does not infer compatibility for arbitrary Python or SQL. Express ordinary additions using the supported operations. Extend the policy with a reviewed, tested rule when a new safe operation is needed. Do not whitelist a build, turn off validation or label a change safe through an environment variable. Destructive changes, tighter constraints on existing rows, incompatible message or data semantics, and operations requiring nontransactional DDL need separate planning. Expand first, maintain old reads and writes, perform resumable backfills outside the web process, then retire old users of the schema only after the rollback window has closed.

## Failure and recovery

- If the first build or its checks fail, leave the original 0343 deployment serving on the unchanged pair. Resolve the job or service error before the second push.
- If strict connections remain or the compatibility listeners are missing on the original databases, the job stops before migration. Confirm that the compatibility deployment is active and drained of earlier workers. Check the application names in PostgreSQL and direct session connectivity. Re-deploy the same full commit once the obstruction clears.
- On lock conflict the migration yields to current users, rolls back the attempt and retries for a bounded window. If the database remains busy, the job stops. Identify the long-running transaction and allow it to finish. Do not terminate legitimate transactions to force a deployment.
- If one revision or one database committed, keep the compatible application serving. Re-run the same commit. Each successful revision is checked and skipped. A failed readiness, worker startup or reconciliation check cannot make the new application eligible for service. Resolve the failure and retry. If a capability or identity check fails, investigate the real database state. Never stamp, reset, downgrade or copy migration history.
- **After any expansion, never restore the original strict 0343 code.** Use the saved compatible commit with the unchanged Stage 2 configuration. A new commit restoring that exact source through Git is sufficient. The compatibility job checks the advanced pair and leaves it in place. Use the earlier workflows until the forward fix is live. Newer pages are unavailable on 0343. Do not use old tools to alter newer note-backed requests or adjustments. Confirm the expected readiness header and signed-in pages after rollback. Keep queued work and historical records intact.
- For a later release, use the most recent known compatible deployment. If application semantics have changed beyond its capabilities, keep the current schema and forward-fix the code. Never roll back a database to solve a code-only problem. Retain recovery points for an actual disaster-recovery event.

## Installed policy and capacity

Both components must use the same GitHub source, ref and Dockerfile. Keep deploy-on-push enabled as in the installed spec. Preserve all binding scopes, encrypted values, region, hostname, ingress, storage, upgraded capacity, workers and database attachments. Keep stable session, CSRF, OAuth, federation, encryption and intercompany keys.

| Component | Required configuration |
| --- | --- |
| Service | `gunicorn --config gunicorn.conf.py run:asgi` on 8080 with `APEX_AUTO_MIGRATE=false` |
| PRE_DEPLOY | `python -m deploy.predeploy_gate --migrate --require-pairing` with job-only `APEX_AUTO_MIGRATE=true` |
| Both | Production environment, Healthcare cloud profile, two distinct database URLs and independently verified expected database names |
| Traffic | Readiness on `/readyz`, process liveness on `/healthz`, drain 60 seconds, grace 180 seconds, Gunicorn graceful timeout 135 seconds |

Budget direct, session-affine PostgreSQL connections for LISTEN and advisory locks. The job needs visibility of APEX connection names, ownership of the migration objects and privileges for the reviewed DDL. Transaction pooling is unsuitable. The existing action listeners identify the serving protocol without any new persistent connections or recurring checks. The five-minute intercompany recovery interval is unchanged.

Per database, reserve at least the sum of old and replacement instances multiplied by workers per instance multiplied by pool size plus overflow plus two listener sessions per worker. For one old and one new instance at two workers each, pool size two and overflow one, this is 20 web and listener connections per database. Include coordinator, review, migration, maintenance and other clients plus headroom. Confirm actual pool settings and the aggregate managed-cluster limit. Check long requests, uploads, stream reconnections and real lock durations against the termination budget.

## Packaging and configuration recovery

The maintained `deploy/app.yaml` policy and its schema are validated during packaging. The policy omits private bindings and is never a replacement for the live configuration. No App Spec operation is required for the existing Stage 2 setup. If reconstructing a damaged configuration, export the complete existing spec privately. The optional merge tool preserves deployment triggers and unrelated settings. It writes a new file outside this repository and cannot deploy.

```sh
python -m deploy.app_spec check
python -m deploy.app_spec merge --live "$PRIVATE/live.yaml" --service "$WEB" --job "$JOB" --output "$PRIVATE/checked.yaml"
```

Use the actual private directory and component names. Review any differences privately. Do not commit a live or merged App Spec. The packaging command in the release notes reopens the finished ZIP, checks both source profiles and validates the policy with doctl.

See the [DigitalOcean App Spec reference](https://docs.digitalocean.com/products/app-platform/reference/app-spec/) and [deployment jobs](https://docs.digitalocean.com/products/app-platform/how-to/manage-jobs/).
