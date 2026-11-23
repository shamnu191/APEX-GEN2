# APEX GEN2 0209 — Sales PO Facility Name

**Scope:** Sierra Healthcare Sales Orders only. APEX 0208 is the starting build. Local development package; no deployment or real database modification was performed.

## What's new

- **Facility Name** is an optional, line-level text field (maximum 200 characters), stored independently of **Facility Type**. No new Facility Name master is created and no names are fabricated for older records.
- Sales PO create/edit and the Sales approval workflow preserve the field. It appears immediately before Facility Type in line-level details.
- Sales Orders → Upload Excel → **Download 37-Column Template** now produces one `PO` sheet with **37 columns (A–AK)**. **L = Facility Name** and **M = Facility Type**. All later headings are shifted right by one, without changing their spelling or business calculations.
- **Sales PO Export Excel** uses the same 37 headings and exports the saved Facility Name in column L.
- The staged Sales PO Excel import recognizes Facility Name for new lines and permitted partial updates. Blank means no change on an existing line; use `[CLEAR]` when the established partial-update workflow permits an explicit clear. Old 36-column templates remain recognized.
- Facility Type stays assigned via Master Data / the PO editor, not via Excel. DOE/Penalty/financial and stock-derived fields remain protected.

## Local update (no changes to production)

1. Stop the ERP and extract **APEX_0209.zip** into a fresh local folder. Move your private `.env` into the new installation securely; never put it in a shared archive.
2. Ensure Healthcare still uses `DATABASE_URL` and Sierra Life uses independent `SIERRA_LIFE_DATABASE_URL`.
3. From `APEX_GEN2`, use the existing virtual environment:

   ```powershell
   .\.venv\Scripts\python.exe -m apex_runtime.migration_integrity
   .\.venv\Scripts\python.exe tools\database.py healthcare status
   .\.venv\Scripts\python.exe tools\database.py life status
   ```

4. The new Healthcare-only migration is **`20261122_0209_facility_name`**, with predecessor `20261122_0207_opening_delivery`. It adds nullable `facility_name VARCHAR(200)` to `operations_order_lines` and `sales_order_approval_lines`. The migration does not rewrite or delete historical business data and does not touch Life.
5. Back up your local Healthcare database using your existing process, verify the pending revision, and use the included **`APEX_UPDATE.bat`** reviewed preview/apply workflow. Do not stamp, reset, or skip revision history to get it to run.
6. Restart the ERP after a successful migration. Download the template and check columns K/M and the new L column before uploading live data.

## Tests and limitations

See `IMPLEMENTATION_REPORT_0209.md` and `tests/README_0209.md`. Static tests, XLSX contract tests, Jinja syntax, and JavaScript syntax were executed locally. **Flask and PostgreSQL were not installed in this build environment**, so live importer, migration apply, authenticated browser and database transaction tests could not be completed here. Use a disposable Healthcare PostgreSQL database to rehearse before adopting this release in a populated environment.
