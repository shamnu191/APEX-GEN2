# APEX GEN2 0198 — Admin Reset: Backup Verification No Longer Mandatory

**Base:** Complete APEX 0197 application. **Local use only.** No deployment or reset performed during this update.

## What changed

Under **Sierra Healthcare → Modules → Admin Control → Inventory & Operational Reset**, the administrator may now use either reset mode **without selecting, creating, uploading or verifying a backup**.

The obsolete **Verify Backup** stage has been removed from the reset wizard. A current successful dependency diagnostic enables **Review Final Confirmation**. The reset remains a high-risk irreversible operation: without a recoverable backup, historical data deleted by **Complete Healthcare Operational Reset** may be impossible to recover. The screen explains this explicitly but does not block solely for missing backup evidence.

Still mandatory:

- Active **central ERP administrator** in **Sierra Healthcare**.
- An explicitly chosen reset mode; neither option is preselected.
- Read-only live diagnostics with **no unresolved blocking dependencies**.
- Unchanged inventory/operations snapshot at execution time.
- Correct Healthcare database identity and locked, atomic reset transaction.
- Fresh administrator password verification and a valid session/CSRF token.
- Meaningful maintenance reason, affirmative review and exact typed reset phrase.
- One-shot request identity, concurrent-reset protection, permanent audit and post-reset verification.

Existing backup-evidence records remain intact. If an API client explicitly submits a backup identifier, the server **still verifies it**; missing or `null` identifiers are now accepted. Completed runs without backup evidence explicitly record `backup_verification = NOT_PROVIDED`, `backup_id = null`, and **Backup: Not provided**.

## Migration — required before using 0198

A **Healthcare-only forward migration** makes the optional backup link nullable in the permanent `inventory_reset_runs` audit table:

`20261121_0198_backup_optional`

It follows `20261121_0197_inventory_reset` in both retained Healthcare profiles. There is **no Sierra Life migration**. It does **not** change stock, delete records, execute resets, modify primary keys or rewrite existing runs.

Run from the extracted **APEX_GEN2** root, in your intended local environment:

```powershell
python -m apex_runtime.migration_integrity
python tools/database.py healthcare status
python tools/database.py life status
python tools/database.py healthcare preview --file healthcare-0198-preview.json
```

Review the preview's workspace, database identity, migration profile, pending revisions and source checksum. If the local Healthcare database is named `project_two`, use `project_two` as the expected database; if it is another known approved local Healthcare database, supply **that actual database name**. Never apply to Sierra Life or a production database merely because the package exists.

```powershell
python tools/database.py healthcare apply --file healthcare-0198-preview.json --confirm ACTUAL_SHA256_FROM_REVIEWED_PREVIEW --expected-database YOUR_VERIFIED_HEALTHCARE_DATABASE
python tools/database.py healthcare verify
python tools/database.py life verify
```

The displayed `ACTUAL_SHA256_FROM_REVIEWED_PREVIEW` and `YOUR_VERIFIED_HEALTHCARE_DATABASE` are placeholders; substitute only verified current values. Do not stamp/downgrade to bypass a failed migration. Prior 0197 migration must have been safely applied or reviewed in the pending chain.

## Use the new administrator screen

1. Open **Modules → View All Modules → Admin Control → Inventory & Operational Reset** in Sierra Healthcare.
2. Explicitly select **Inventory Only Reset** or **Complete Healthcare Operational Reset**.
3. Click **Check Reset Dependencies** and review the impact; resolve any blockers.
4. Choose **Review Final Confirmation** (there is **no backup selection step**).
5. Enter a maintenance reason and your **current administrator password**.
6. Type the exact confirmation phrase for the mode and acknowledge the irreversible impact.
7. Only then can the privileged backend perform the requested reset. **Opening this module, selecting a mode, diagnosing or applying its migration does not reset data.**

Reset phrases are unchanged:

- Inventory Only: `RESET HEALTHCARE INVENTORY`
- Complete Operations: `RESET HEALTHCARE OPERATIONS`

## Verification performed for this package

- 7 standalone source/contract tests **passed** (`python tests/test_inventory_reset_optional_backup_0198.py`). They exercise the actual extracted validation functions without importing the live application or executing a reset.
- Source migration integrity verification **passed**; both Healthcare profiles now head at `20261121_0198_backup_optional` and Life history is unchanged.
- Python syntax compilation and Node JS syntax checks **passed**.
- The shipped Jinja template was **rendered**; two unselected mode options, administrator controls and removal of the backup UI were confirmed.

**Limits:** The live Flask/SQLAlchemy stack, PostgreSQL client and `jsdom` are unavailable here, and package installation failed because this environment cannot reach the dependency index. No actual Flask/PostgreSQL reset, migration apply or native-browser test was run against this release. Run the retained integration/DOM suites in your equipped local development environment before any real reset.

## Safety

The version intentionally allows resets **without verified recovery evidence**, exactly as requested. This materially increases the risk of irreversible data loss. It does **not** bypass authentication, dependency checks, identity checks, snapshot validation or transactional verification. No database reset was executed while building this ZIP.
