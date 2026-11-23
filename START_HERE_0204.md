# APEX GEN2 0204 — Sales PO classifications, DOE, penalties and export

This complete application continues from **APEX_0203.zip**. The new functionality belongs to **Sierra Healthcare**: Facility Types, Delivery Mode, audited DOE fulfilment, descriptive penalties and the revised Sales PO Excel export. Existing Procurement, Warehouse, Delivery Requests, Admin item removal and the global Aurora shell remain in the package.

## Local update

1. Stop local APEX processes and workers. Extract the complete ZIP into a **new folder**. Use your existing private local configuration and supported Python environment; retain separately stored attachments/uploads in their established location. If the new folder has no environment, use the retained `SETUP_APEX.bat` instructions. Do not mix application files from different releases.
2. From the extracted `APEX_GEN2` directory, run the read-only source and database checks:

   ```powershell
   .\.venv\Scripts\python.exe -m apex_runtime.migration_integrity
   .\.venv\Scripts\python.exe tools\database.py healthcare status
   .\.venv\Scripts\python.exe tools\database.py life status
   .\.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0204-preview.json
   ```

   Use a new preview filename if that file already exists. Review the actual database identity, migration profile and pending revisions. Keep the migration profile matching your installed history.
3. Run the existing **APEX_UPDATE.bat** workflow to apply the reviewed local migration:

   ```powershell
   .\APEX_UPDATE.bat --no-start
   ```

   The updater retains its existing complete backups, review records and typed **UPDATE** confirmation. It checks both independent databases and applies only pending revisions. The local updater refuses remote connections and production mode. Do not bypass those checks or point a test run at company data.
4. Verify both schemas and start the application using the existing launcher:

   ```powershell
   .\.venv\Scripts\python.exe tools\database.py healthcare verify
   .\.venv\Scripts\python.exe tools\database.py life verify
   .\RUN_APEX.bat
   ```

If the updater stops, inspect its sanitized status and retained review records before retrying. Do not stamp, reset, downgrade or skip a revision. The earlier migration corrections remain included.

| Workspace | Existing connection variable | Centralized business database | Release head |
| --- | --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` | `20261122_0204_sales_doe` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` | `life_0011_proposal_terms` — unchanged |

For local testing, use dedicated local targets; the deployment database names above are architecture references, not instructions to connect tests to those databases. The new Healthcare revision follows `20261122_0203_item_removal` in both supported Healthcare migration profiles. It adds the Facility master, optional classification fields and four append-only DOE/penalty history tables. It does not post DOE, seed invented Facility Types, renumber POs, remove inventory or run a business reset. Existing records keep their historical classifications or blanks.

## Where to find the features

Select **Sierra Healthcare** with the existing workspace switcher and Module Launcher.

| Feature | Navigation | Application path |
| --- | --- | --- |
| Facility Types | **Master Data → Facility Types** | `/masters/facility-types/` |
| Sales PO classifications | **Operations → Sales Orders → Add or Edit Entry**, or an existing line's Edit controls | `/operations/add-entry` |
| DOE and Penalty History | **Operations → Sales Orders → open a line's details → DOE & Penalty History** | `/operations/sales-po/lines/<canonical-line-id>` |
| Revised PO workbook | **Operations → Sales Orders → Export Excel** | Existing authorized export action |
| Retained item-removal feature | **Admin → Remove Items from Inventory** | `/admin/inventory-removal/` |

The DOE/Penalty History link opens a full-width page for that exact canonical Sales PO line. It remains subject to the same Sales scope as the source line; entering a different ID in the address bar does not grant access.

## Permissions

Use the existing Admin permission controls. An ordinary Sales account does not receive the new mutation permissions automatically.

| Permission label | Purpose |
| --- | --- |
| Facility Types — View | Open and search the master |
| Facility Types — Create | Add a master value |
| Facility Types — Edit | Edit the name or description |
| Facility Types — Activate / Deactivate | Change whether a value may be newly assigned |
| Sales PO — Record DOE | Post DOE on an accessible, eligible line |
| Sales PO — Reverse DOE | Append a reasoned reversal on an accessible, eligible line |
| Sales PO — Manage Penalties | Add descriptions and append corrections within the permitted scope |

The existing Sales Orders view permission is also required for line history and actions. DOE financial values follow the existing restricted Sales visibility policy and the explicit DOE grants. Whole-PO penalties require access to the applicable PO lines. If a feature is not visible, confirm the Healthcare workspace and appropriate permissions before changing configuration.

## Facility Type and Delivery Mode

Add the company's actual Facility Type names in **Master Data → Facility Types**. The master supports name/description search, pagination, duplicate-name validation, editing with a reason, and activation/deactivation. It starts empty; no sample classification is treated as business data.

Use the searchable **Facility Type** selector in the Sales PO editor. **Delivery Mode** offers the two supported new values: **NUPCO WH** and **HOSPITAL WH**. Both fields are optional. Common defaults can be applied when creating several lines; individual lines retain their own assignments. Sales submissions continue through their existing approval process. Disabling a Facility Type does not erase or make historical assignments unreadable.

There remains one canonical **PO Type** selector and master. The new fields do not create another PO Type system or rewrite the retained historical compatibility field.

**Edit Facility Type and Delivery Mode through the portal controls.** Partial Excel imports reject nonblank values for these two fields, including `[CLEAR]`, with an actionable message. Omitted or blank cells leave the stored classifications unchanged. The existing partial-upload rules for supported fields, explicit zero and authorized `[CLEAR]` continue to apply. The revised export is a report, not a blanket edit template; DOE and normal-line penalty descriptions must use their audited transaction workflows.

## Record, reverse and review DOE

DOE records a Sales PO quantity fulfilled by another company at Sierra Healthcare's expense. It reduces the open customer requirement without moving physical Warehouse stock.

1. Open the intended line's **DOE & Penalty History** page.
2. Select **Record DOE**. Enter the positive whole quantity, unit price difference, DOE date and applicable remarks. Enter **0** explicitly when no price difference applies.
3. Review the calculated DOE Value and post the entry. The server rechecks permission, line identity, status, current version and commitments. A conflicting booking, hold, delivery or pending commitment produces a controlled error; it is not silently cancelled.
4. The history and authoritative Remaining Quantity update only after the transaction commits. Identical retries return the existing transaction.

The shared remaining-quantity calculation is:

```text
Remaining = Ordered − Effective Invoiced − Active Booked − Active On Hold − Effective DOE
```

Effective invoicing retains the existing actual-invoice, historical-opening and explicit-match rules. DOE contributes once; it does not become an invoice or a Transfer Out.

For each entry, **DOE Value = Quantity × Unit Price Difference**. For several effective entries, quantities and values are summed independently. The displayed/exported effective unit difference is **total DOE Value ÷ total DOE Quantity**, rounded to the supported three decimal places. For example, 20 units at 5 plus 30 units at 3 produces **50 units**, **190.000 value**, and a **3.800 weighted unit difference**. Reversed entries remain visible but contribute zero to effective totals.

To correct a posted DOE, use **Reverse**, provide the mandatory reason, then record a corrected entry when appropriate. Posted evidence is not overwritten or deleted. Closed, cancelled or removed lines retain their history; use the existing authorized PO workflow to resolve their status before a permitted posting or reversal.

## Add and correct penalties

On the same page, select **Add Penalty**, choose **This PO Line** or **Whole Purchase Order**, and enter the description, optional date and supporting remarks. Multiple descriptions may be retained. **Correct** requires a reason and appends a new version while preserving the previous text and attribution.

These descriptive penalties remain separate from DOE price differences and the existing legacy monetary penalty-line workflow. Adding a description does not change stock, quantities or invoice totals. Permanent DOE/penalty evidence also remains preserved by maintenance ownership rules; a whole-business reset is blocked if deleting its referenced PO would orphan that evidence. The retained item-level inventory removal remains available independently.

## Revised Excel export

**Export Excel** produces one worksheet named **PO**, exactly **36 columns A–AJ**, with headers in row 1 and one row per canonical PO line. Current authorized filters apply to the full export, not just the visible queue page.

- **J:** PO Type; **K:** Delivery Mode; **L:** Facility Type.
- **W:** DOE Quantity; **X:** `DOE Unit Price Deffernce`; **Y:** DOE Value; **AJ:** Penalty Description. The workbook's supplied spelling in column X is retained; the UI uses “Difference.”
- Identifiers remain text to preserve leading zeros. Quantities, prices and VAT use numeric cells; dates use Excel dates. Financial fields remain protected for restricted users.
- Multiple bookings, invoices, DOE entries or penalties do not duplicate a PO line. Update Date represents saved business activity, not the time of export.

## Retained Admin item removal and update backups

**Admin → Remove Items from Inventory** continues from 0203. That page has **no email-configuration requirement and no verified-backup prompt**. It is separate from the local updater's existing migration backup/UPDATE process. This release neither executes a real inventory removal nor changes those established operation boundaries.

## Verification and limits

The final release evidence contains **550 distinct passing Python/HTTP/PostgreSQL checks**: **79 new 0204 checks** and **471 retained checks**. The broad run was **543 passed, 1 optional historical-controller reproduction skipped, 7 native-browser cases deselected**; the separate seven actual-XLSX import regressions also passed. The final standalone JavaScript controller/DOM suite was **103 passed, 0 failed**. The two real HTTP-rendered Transfer Out Step 2 controller cases passed and are already included in the 550, not counted again.

Migration integrity verified **474 tracked migration artifacts**, with all **470 prior artifacts unchanged**. Testing used isolated loopback PostgreSQL databases named `apex_test_*`, synthetic data and local fixtures. No company inventory was removed, no deployment was performed and no real notification was sent.

Native Chromium was blocked before page creation with `socket() failed: Operation not permitted`. Desktop/tablet/mobile visual geometry and native browser focus are therefore **not certified as passed**. See `tests/README_0204.md` for repeatable test commands and `IMPLEMENTATION_REPORT_0204.md` for the complete implementation evidence and limitations.
