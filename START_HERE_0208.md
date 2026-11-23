# APEX GEN2 0208 — Delivery workflow and status correction

This is one complete application package built from the supplied APEX_0207.zip.
It applies to Sierra Healthcare only. No deployment or real business database
operation was performed during implementation.

## What to check first

Open **Delivery Schedule → an eligible prepared request → Delivered**.
The existing Transfer Out workflow now loads its controller on the Operations
delivery route. When the approved header and stock are valid, it opens at
**Step 2 — Allocated Stock** with the approved batches and locations locked.

If a legacy request has no actual Delivery Location, Step 1 explains the missing
field. Enter the real location and select **Continue**. The server validates
the request, permissions, approved allocation, and header before moving to
Step 2. It does not substitute the hospital name for the missing location.

The normal Transfer Out route retains Step 1. Continue shows specific inline
validation messages and proceeds when the required fields are valid. Stock
moves only after the final confirmation; opening Step 2 does not deduct stock.

Sales My Delivery Requests, Warehouse Delivery Requests, and Delivery Schedule
share the same effective delivery status. **Delivered is green** and is shown
only after actual validated fulfillment. A partially delivered request is not
included in the Delivered filter. Approval/acceptance history remains separate.

## Local installation

1. Stop your local ERP processes and extract this ZIP into a clean application
   folder. Retain your private environment configuration securely; do not copy
   older application source files over this build.
2. Keep Healthcare on its existing `DATABASE_URL` and Life on its distinct
   `SIERRA_LIFE_DATABASE_URL`. The cloud identities remain `defaultdb` and
   `apex_sierra_life`. Do not point either workspace at the other's database.
3. From the new application's root, run the existing read-only checks:

   ```powershell
   .\.venv\Scripts\python.exe -m apex_runtime.migration_integrity
   .\.venv\Scripts\python.exe tools\database.py healthcare status
   .\.venv\Scripts\python.exe tools\database.py life status
   ```

4. **0208 adds no migration.** If you are already running the completed 0207
   schema, there is no additional schema change for this release. The Healthcare
   head remains `20261122_0207_opening_delivery`; the Life head remains
   `life_0011_proposal_terms`.
5. If the status check finds older pending revisions, use the retained reviewed
   updater or the existing preview/apply workflow. Follow the corresponding
   earlier release instructions, including START_HERE_0207.md for its opening
   Delivered Quantity column. Do not stamp, reset, downgrade, or skip revisions.
6. Start the ERP through your existing local launcher. Public asset URLs include
   a content fingerprint, so the corrected wizard and status scripts receive
   new URLs after the application restarts.

The supplied DigitalOcean configuration and update tools are retained. This
delivery does not authorize or perform deployment.

## Retained Sales PO import behavior

For a new Sales PO line, optional Delivered Quantity still records an opening
delivery balance. With QTY 100 and Delivered 20, initial Remaining is 80; with
Delivered blank and Remaining left for ERP calculation, initial Remaining is
100. The Delivery Request PO selector now also uses this opening balance. An
imported opening quantity does not create a physical Transfer Out or turn a
later Delivery Request green/Delivered.

## Verification and limits

Read IMPLEMENTATION_REPORT_0208.md and tests/README_0208.md for executed checks,
the original failure evidence, and reproducible commands. Native browser access
was blocked in the build environment. PostgreSQL, authenticated Flask HTTP,
Jinja, and JavaScript DOM checks are reported separately; native browser
rendering and desktop/tablet/mobile geometry are not claimed as verified.

The package includes opt-in native-browser regression tests for the wizard and
the status views. Run them against disposable local test databases, never the
retained business databases.
