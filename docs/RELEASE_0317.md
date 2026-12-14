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
