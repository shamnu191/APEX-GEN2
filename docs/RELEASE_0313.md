# APEX GEN2 0313 — Production and Quarantine

## Scope and reference

This is the complete build 0312 application with the supplied `APEX_0312_Production_Distinct_States (1).html` and `APEX_0312_Production_Quarantine_Integrated(1).html` designs connected to Sierra Life's production orders and quality records. The reference layout, graphics, scene states, colors, tables, panels and dialogs were reused and scoped to these workspaces. Demo records, Reset Demo controls and in-memory business mutations are excluded.

The actual application header, workspace switcher, login, module launcher and existing permissions remain the application-owned shell. All business reads and writes use the existing Sierra Life database/session. Healthcare business source and migration history are unchanged. The two-workspace, two-database architecture is retained.

## Workflow changes

Production completion automatically receives finished output in the protected `SL-QUARANTINE` warehouse / `FG-QUARANTINE` system holding location. No warehouse-location input is requested from the production operator. The same rule is applied by the service even if an old client submits a location. Batch dates, output/waste limits, material reconciliation and completion idempotency still apply.

The first positive release of a newly produced batch asks for the warehouse storage destination. The system moves only released units from Quarantine to that position on the original receipt. Later releases of the batch use the same destination. Rejection alone needs no destination. Rejected physical units remain in Quarantine until the existing reviewed disposition process handles them. Dispatch consumes the released position. Original production output and production waste are separate from Quality rejection.

Quality checks and manual decisions remain required according to the batch's configured checks and the user's permissions. No file upload is required to record a passed result, clear a hold, release a batch or make released stock eligible for shipping. Existing attachments remain in history. Dates, holds, failed/pending tests, active products, eligible locations, quantities, revision checks and manual verification remain enforced.

Production Completed derives current Quality totals from all linked output batches, independent of output-table pagination. Changing from Quality back to Production reloads those authoritative records. Returning from another browser tab refreshes the active view unless an action is being edited. No animation changes business quantities and there is no background polling timer.

## Database upgrade

Apply the new Life migration `life_0026_quarantine_ui`, following `life_0025_workflow`. It adds the managed Quarantine flag, the released-position reference and related constraints, and removes the old database requirement to attach a file before a Quality check can be Passed. Historical batches default to their original single-position representation. No historical receipt, decision, document, identity or user grant is deleted or rewritten.

Use the existing reviewed updater / `APEX_UPDATE.bat` locally, or the existing authorized DigitalOcean PRE_DEPLOY gate. Preserve the current environment configuration and storage. Healthcare's head remains `20261213_0311_workflow`. Do not stamp, reset or remove migration histories. No added runtime dependency is needed.

## Verification completed

- Actual application import: 622 registered routes; SQLAlchemy mapper configuration passed.
- Python syntax, seven affected Jinja templates and all three workspace JavaScript files passed syntax checks.
- PostgreSQL dialect compilation passed for the new relationships, release destination lookup/locking, shipping query, inventory position locking and quality filters.
- The exact new migration SQL applied successfully in an isolated PostgreSQL 16.2 single-user process. Historical attachment references and unmanaged batches were retained; test-status and release-position constraints were exercised.
- Focused service checks passed manual-verification requirements, hold/failed-check blocking, no-upload check results, destination validation, partial/full release, rejection, conservation of physical quantities, dispatch from released stock, over-release refusal and historical single-position compatibility.
- DOM/API checks passed Quarantine rendering, string BIGINT IDs, result submission without uploads, partial release 500 with 680 remaining, final release 680 with 1,180 released, removal from the pending list and retained selected detail.
- Production rendering checks passed distinct Pending/Running/Completed scenes, linked partial release totals, nine-decimal material values and large integer formatting.
- The package's source-only predeployment gate passed migration histories, immutable reference data, required fonts, workbook templates and packaged cache resources.

## Verification limits

This environment could not start a networked PostgreSQL server or run Chromium. The database migration checks used PostgreSQL's socket-free single-user process; service/DOM checks used isolated fixtures. A full authenticated browser workflow against a running database and a pixel-by-pixel browser comparison were not completed here. The supplied reference styling and graphics were reused, but exact rendered matching should be checked in the deployment browser. No live deployment or real production data was modified.

The deliverable contains the complete application and no verification harness, fixture database, private configuration, browser download or temporary environment.
