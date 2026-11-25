# APEX GEN2 0219 — local update

This complete application continues from the verified 0218 release. It contains amended-line confirmation actions, cancelled-item re-addition, Full PO Ready, and INT/OH references. Existing 0218 features remain included.

1. Stop local APEX processes and extract the ZIP to a new folder. Retain your normal local database backup and existing uploaded/user files.
2. Copy your existing local configuration into the extracted application. Use your existing virtual environment or the normal `SETUP_APEX.bat` process. No new runtime dependency is required.
3. Keep Healthcare `DATABASE_URL` pointing to `defaultdb`, and Life `SIERRA_LIFE_DATABASE_URL` pointing to `apex_sierra_life`. Do not reset or merge them. No real credentials are included.
4. **0219 introduces no migration.** If current at 0217/0218, no migration apply is required. From the extracted APEX_GEN2 folder, use the existing read-only checks:

```bat
.venv\Scripts\python.exe -m apex_runtime.migration_integrity
.venv\Scripts\python.exe tools\database.py healthcare status
.venv\Scripts\python.exe tools\database.py healthcare verify
```

Healthcare head: `20261124_0217_inplace_holds`. Life head: `life_0011_proposal_terms`. For an older local database, use the existing reviewed pending-migration process; this update adds no Life migration.

Start normally using `RUN_APEX.bat`.

## Using the changes

- Pending Orders: select a PO, then **Confirm Quantity** for an issued unanswered line. The existing supplier form asks for its normal reference/dates/remarks. Confirmed siblings are unchanged. If the amendment is saved but not issued, use **Issue / Place Amendment** through the existing supplier email workflow. Sierra lines remain Factory-owned.
- Amend PO: search for the fully cancelled Item. **Previously Cancelled** identifies eligible history. Adding it creates a new line/version; it does not reopen the cancelled line. Active or conflicting stock obligations still block duplication.
- Open Orders: **Add to Ready to Ship** opens the selected PO's staging page. **Full PO Ready** fetches all eligible lines across pages/filters, then asks for one Ready Date. Edit quantities, deselect, clear or restore as needed, review and confirm. Nothing is staged on navigation or draft preparation. The existing 200-line submission limit is retained with an explicit message for larger eligible sets.
- New Inventory references use **INT-000001** style. New Operations holdings use **OH-000001**; Warehouse remains **WHH-000001**. Counters are separate. Existing INV/WHH references remain unchanged.

See `IMPLEMENTATION_REPORT_0219.md` and `docs/verification_0219/TEST_RESULTS.md` for actual verification and limits. Earlier release guides are historical context. Local development only; nothing was deployed.
