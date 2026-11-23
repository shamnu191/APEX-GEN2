# APEX GEN2 0210 — Partial supplier confirmations

This complete application continues from **APEX_0209.zip**. The update applies to **Sierra Healthcare → Procurement → Pending Orders / Open Orders**.

## What is fixed

Confirming one PO line leaves the other lines available in **Pending Orders**. The same canonical PO can appear in **Open Orders** with only its finally accepted, operationally eligible lines. Confirming the remaining lines later preserves the original PO, line IDs, ordered quantities, previous responses, remarks and movement history.

- Pending Orders shows a compact confirmation summary and a per-line **Confirm** action.
- Select one or several lines explicitly; unselected lines are never submitted as confirmed.
- A partial save keeps the selected PO accessible, refreshes the line states and preserves queue filters.
- Required Factory purchaser decisions remain pending. An earlier accepted quantity does not authorize new operations while its current revision awaits a required decision.
- Open quantities and Excel use the existing canonical authority and commitment calculations, including cancellations and historical dispatch/receipt records.
- **Confirmation Diagnostic** in Pending Orders / Purchase Orders downloads a read-only evidence workbook for affected historical POs.

## Local update

1. Stop your **local** ERP processes. Extract **APEX_0210.zip** into a fresh folder; it contains the complete `APEX_GEN2` application.
2. Retain your private local environment configuration separately. Healthcare continues to use `DATABASE_URL`; Life continues to use its independent `SIERRA_LIFE_DATABASE_URL`. Configure only disposable/local targets for testing. This package does not connect to or update your cloud databases automatically.
3. Use the existing supported Python environment and application dependencies. From the application root, check the retained histories:

   ```powershell
   .\.venv\Scripts\python.exe -m apex_runtime.migration_integrity
   .\.venv\Scripts\python.exe tools\database.py healthcare status
   .\.venv\Scripts\python.exe tools\database.py life status
   ```

4. **0210 adds no migration.** If 0209 is already applied, no new schema operation is required. The Healthcare head remains `20261122_0209_facility_name`; the independent Life head remains `life_0011_proposal_terms`.
5. If an older local installation has pending migrations, use the retained reviewed migration workflow. Preview first with `python tools/database.py healthcare preview --file healthcare-migration-review.json`, inspect the exact pending revisions, and follow the existing local updater instructions. No stamping, reset, downgrade or historical data rewrite is part of this fix.
6. Start the application using the existing local launcher. Sign in with the existing Procurement permissions and open **Pending Orders**.

## Quick confirmation check

On a synthetic three-line PO, confirm A, then C, then B. After A and C, the PO must stay in Pending and those earlier quantities/remarks must remain intact. Open shows only eligible accepted lines. After B, it leaves Pending only when no required supplier or purchaser decision remains.

An explicit zero response is an **Unable to Supply** response; an unanswered line is still **Pending**. For ordinary external suppliers, a confirmed quantity below ordered retains the existing shortfall workflow. Sierra Factory quantity/date/condition changes retain the existing purchaser approval process.

## Existing affected POs

The corrected queries recover pending visibility from actual line evidence, including a historical parent stored as `OPEN`. This works without a repair migration or startup data rewrite.

Download **Confirmation Diagnostic** to inspect stored parent status, actual line response, quantities, current purchaser proposal, previous/current queue membership and history evidence. Ambiguous historical movements are clearly flagged for an authorized reviewed correction; the diagnostic never invents a supplier confirmation.

## Verification and limits

See **IMPLEMENTATION_REPORT_0210.md**, **tests/README_0210.md** and **docs/verification_0210/** for the exact executed checks. The build was tested against isolated local PostgreSQL fixtures and JavaScript DOM/controller fixtures. Native Chromium could not launch in this environment, so desktop/tablet/mobile visual behavior is not certified here.

All Sierra Life source files, all migration histories and the existing **Sales_PO_37_Column_Template.xlsx** remain unchanged. No real business database was accessed, no real stock was moved and nothing was deployed.
