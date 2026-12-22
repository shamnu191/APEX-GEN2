# APEX GEN2 0364 · Excel ASN allocation

Open **Sierra Healthcare → Operations → Auto Allocation → Allocation method → Excel**. The existing Excel option now opens the planner directly. A tab still displaying the previous one-workbook workspace must be refreshed. The previous workspace validation action returns a refresh instruction. Choose POs and existing saved allocation records keep their original workflows.

## Preparing the two files

Use the two Download Template buttons to obtain the blank, formatted PO_Requirements.xlsx and Available_Stock.xlsx workbooks. Downloading a template leaves selected files and settings intact.

Use .xlsx workbooks with one header row in the first relevant sheet. The existing file limits apply to each workbook separately, up to 2 MB and 20,000 data rows. Keep references as text to preserve leading zeros. Use real Excel dates or DD-MM-YYYY and whole quantities. Where necessary, select the corresponding headers on screen.

| Workbook | Columns |
| --- | --- |
| PO Requirements | PO, Line, Item Name, Qty, Area, Priority |
| Available Stock | Item Name, Batch, MFG, EXP, Qty |

Area is required on positive-demand lines only when Stock Distribution is greater than 0% and less than 100%. Five-column PO files remain valid otherwise. The name match ignores case and repeated spaces. Check the full product description, including strength and manufacturer. Combine identical stock rows before uploading. Distinct quantities for the same item, batch and dates are added together.

## How allocations work

1. **Allocate** validates the files and optional settings. The planner works from the original file contents each time. Lower priority numbers are handled first. Equal priorities follow the PO file order. Stock is used by earliest expiry, then manufacture date and batch. The calculation uses a single Riyadh date.
2. With Stock Distribution blank or 100%, priority allocation can cover the full order. A zero setting allocates nothing. Minimum PO Coverage gives the minimum positive quantity for a line, rounded up. Initial targets are rounded down. Distribution must be at least the minimum coverage.
3. For a distribution strictly between 0% and 100%, each item’s remaining stock is shared automatically. Areas receive the same percentage of outstanding demand, then each area’s share is distributed in proportion to its remaining line quantities. Largest remainders are used at each level. File order settles exact ties. The planner recalculates invalid shares before selecting extra batches. A line may reach its full quantity.
4. The two passes are combined by line and batch before ASN grouping. A blank shelf-life filter permits every valid unexpired batch. A mixed line splits when stock with at least 66% shelf life accounts for at least 100 pieces and at least 30% of the final allocation. The With GL group comes first. A mixed line below the split threshold stays together With GL. A line with only high-shelf-life stock is Without GL.
5. The downloaded workbook contains **ASN Allocation** and **Inventory Usage**. The screen lists shortfalls, unmatched items and skipped lines. **Reset** clears the inputs and results.

Allocation uses uploaded values only. Reports and labels do not create bookings, reservations, movements, guarantee letters, external submissions or PO changes. Input files, calculations and downloads are scoped to the request and the current browser view. The planner creates no saved allocation draft.

## Local verification

The integrated application ran with synthetic accounts and separate local PostgreSQL 16 databases. Chromium followed the Operations menu and downloaded 26 workbooks. Reopened workbooks were checked for sheet names and order, column headers, filters, frozen rows, cell types, positive allocations and original stock reconciliation per batch. The checks included the following cases.

- The two-line 1,300-piece priority run produced 600 + 400 and 300. The 25% minimum and 80% initial distribution case produced 800, 640, 0 and 60.
- At 30% distribution, four equal areas each received 500. With unequal area demand the final lines were 125, 375 and 1,000. With additional stock all three lines filled and 100 remained. Tied shares rounded to 2, 2 and 1 across areas and within an area.
- Missing Area, minimum recalculation, line and batch merging, precise shelf-life thresholds, all specified GL split boundaries, partial quantities, numbering across lines, excluded and unmatched stock, duplicate entries, invalid dates, header mapping, leading zeros, reset and repeat calculations were checked.
- An administrator and a separate editor could download. View-only submission was rejected. CSRF checks applied. The retired validation action did not process submissions. SQL instrumentation observed no Healthcare database writes on the planner requests. Choose POs and Saved Allocations opened normally.
- A separate synthetic calculation with 5,000 PO lines and 5,000 stock rows produced 12,191 line/batch rows. Allocated and remaining quantities reconciled for every batch.

The existing paired PRE_DEPLOY check and local readiness check passed for the prepared local installation. Use the current DigitalOcean deployment structure and Stage 2 configuration with the existing credentials and paired databases. No schema migration or data conversion is introduced. Verify rollout 0364 at /readyz after deployment.

Live DigitalOcean traffic, production data, other browser engines, and end-to-end confirmation of unrelated live bookings were outside this test. A pre-existing fresh-install issue was observed in the Healthcare create-admin command, which referenced an undefined WORKSPACE. Test identities were provisioned locally. This release leaves that separate command unchanged.

## MDOR template correction

The two approved blank templates and explicit download actions are included. Their source, packaging, and offline workbook upload round-trip are checked separately from the original integrated browser checks above. No allocation calculation, database, or deployment setting is changed by this correction. Refresh an existing 0364 planner tab after deployment.
