# APEX GEN2 0206 — Delivery Request and Delivery Schedule review screens

This complete application continues from **APEX_0205.zip**. It includes the
0205 Sales PO 36-column Download Template correction and all retained modules.
The current changes apply to Sierra Healthcare only.

## Where to see the changes

- **Sales / Operations → My Delivery Requests:** select a request to see its
  actual requested/proposed comparison in the right preview. Open **View
  Request** for full details; coverage is inside **Review & Decide**, above
  the authorized decision controls.
- **Warehouse → Delivery Requests:** the right preview uses the same comparison
  and destination metadata, with Warehouse-only batch location details.
- **Delivery Schedule:** DRQ-linked records show the same comparison and the
  canonical **View Request** action. Eligible **Delivered** and **Cancelled**
  actions continue through the existing shared services.
- **Prepare Stock Response:** the single live indicator follows the active
  step. Final response coverage appears with the **Review & Send** controls.
- **Create / Edit Delivery Request:** a separate optional **Delivery Location**
  field captures the actual delivery destination. Its 255-character limit
  matches the existing Transfer Out destination limit. It is not a source
  Warehouse rack selector.

The old compact item-count/first-three-items preview has been replaced by the
actual five-column table. All authorized requested lines remain accessible.
Name and code are kept together, and long comparisons scroll inside their own
table region. Source Warehouse locations are excluded from Sales views.

## Local update and migration

1. Extract the complete ZIP into a **new clean application folder**. Keep your
   existing local configuration and retained document storage in their normal
   locations. Never copy a test database URL into business configuration.
2. Stop local ERP processes before applying the schema change. Use the same
   supported Python environment and migration profile as the installed app.
3. From the application root, verify the package and inspect the existing
   Healthcare target:

   ```text
   .\.venv\Scripts\python.exe -m apex_runtime.migration_integrity
   .\.venv\Scripts\python.exe tools\database.py healthcare status
   .\.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0206-preview.json
   ```

   Use a new preview filename if it already exists. Review the returned target,
   identity, migration profile and pending revisions. A database already at
   0205's head should have only `20261122_0206_drq_location` pending. An older
   installation may have earlier retained migrations pending as well; review
   their existing release instructions before proceeding.
4. Use the retained local **APEX_UPDATE.bat** reviewed update workflow, or the
   existing CLI with the exact reviewed preview digest and exact local database
   name:

   ```text
   .\.venv\Scripts\python.exe tools\database.py healthcare apply --file healthcare-0206-preview.json --confirm <reviewed-preview-digest> --expected-database <reviewed-local-database-name>
   .\.venv\Scripts\python.exe tools\database.py healthcare verify
   ```

   The angle-bracket values are placeholders, not literal arguments. This build
   does not authorize a remote migration or deployment. Preserve the updater's
   existing target/identity checks and matching local/cloud history profile.
5. Start the local ERP normally and open the screens above. Reload an already
   open tab so it loads the new versioned page assets.

**Healthcare schema head:** `20261122_0206_drq_location`, following
`20261122_0204_sales_doe`. The same additive revision is included in the retained
local and cloud Healthcare histories. It adds only nullable
`delivery_requests.delivery_location VARCHAR(255)`. It performs no backfill,
stock movement, reset, renumbering, approval or business-record deletion.

**Independent Sierra Life head:** `life_0011_proposal_terms`, unchanged. Do not
apply the Healthcare migration to Life. Existing deployment-compatible
configuration remains included; nothing was deployed for this update.

## What missing values mean

- Celiac before a canonical PO assignment: **Awaiting Warehouse Assignment**.
- Private/Cash without a PO: **Not Applicable**.
- A legacy missing PO or destination: **Not Recorded**.
- An ordinary PO can use its actual saved Sales PO line delivery location when
  no explicit request destination exists. Hospital, Area and source stock racks
  are never relabelled as Delivery Location.
- No submitted Warehouse response: **Awaiting Warehouse Response**, with no
  fabricated response percentage or finalized zero proposal.
- No configured valid replacement equivalence: a clear non-percentage coverage
  state, not an invented 100%.

## Verification and limitations

Read **IMPLEMENTATION_REPORT_0206.md**, **tests/README_0206.md** and
**docs/verification_0206/results.json** for the actual executed checks. All
database tests use disposable local synthetic fixtures. No real Healthcare or
Life database was accessed or reset.

Native Chromium could not start because its process socket operation was
denied before page rendering. The included native browser tests are therefore
**unexecuted**, not passed. Run the documented desktop/tablet/mobile visual
checks in a permitted local environment before relying on visual acceptance.
