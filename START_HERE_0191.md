# APEX GEN2 0191 — Local-Only Warehouse UI Correction

1. Back up your current local application directory and verify you have the latest working APEX 0190 code/database state before replacing source files.
2. Extract the **entire** `APEX_0191.zip` archive, preserving its `APEX_GEN2/` root and all files. It is a complete application, not a partial patch.
3. Keep your existing local `.env` configuration and PostgreSQL databases. **Do not replace your `.env` with `.env.example` and do not reset/stamp/downgrade databases.** The 0191 Warehouse display-only change requires **no new database migration**.
4. If you have not yet applied earlier APEX 0190 migrations, read `START_HERE_0190.md` and review/apply only the legitimately pending revisions using that version's safe preview/apply process before running the application.
5. Run your existing local `RUN_APEX.bat` / standard application startup, open Sierra Healthcare → Warehouse → Delivery Requests and verify both Celiac PO selection and Prepare Stock Response. A forced browser refresh may be helpful; the changed table CSS/JS URLs are versioned `?v=0191`.
6. To rerun the targeted standalone visual tests where Python, pytest, Playwright and a compatible Chromium are available: `python -m pytest -q tests/test_warehouse_po_balance_0191.py`.

### Expected visual result

**Celiac PO selection:** Select | PO Number | PO Line | Item Code / NUPCO | Item Name | Remaining Eligible Quantity | Available Stock | Requested Quantity | Quantity to Prepare.

**Stock response:** The same first nine columns, plus Stock Response / Validation. All requested items stay on the same preparation page; original ordered PO quantity is not shown as an extra column. PO ordered quantities, available stock, Celiac calculations and Remaining Eligible Quantity services remain unchanged.

**Scope:** Sierra Healthcare Warehouse UI only. Sierra Life and its database unchanged. **Local development only — do not deploy.**
