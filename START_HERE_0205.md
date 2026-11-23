# APEX GEN2 0205 — Sales PO Download Template Correction

## What was wrong

APEX 0204 updated Sales PO **Export Excel** to the revised New PO workbook, but
`/operations/template.xlsx` (the **Download Template** button in **Sales Orders → Upload Excel**)
still invoked the older Operations upload-template generator. The two Excel files
therefore had different headings.

## What is corrected

1. The existing **Download 36-Column Template** button now downloads
   `Sales_PO_36_Column_Template.xlsx` with one **PO** worksheet, the *exact* 36
   headings A–AJ from the revised workbook and blank data rows beginning in row 2.
2. The Sales PO **Export Excel** and template use the same header definition.
3. The current smart Excel importer recognizes all 36 headings, including
   `Price`, `QTY`, `REMAINING QTY`, `DOE Unit Price Deffernce`, `DOE Value`,
   `Total PO Price`, `Total Delivered Price` and `Total Remaining Price`.
4. Older official partial-update and PENALTY-line headings are still recognized.
5. The 36-column report's **Penalty Description** is a reference-only summary,
   not permission to create a legacy negative adjustment. Direct DOE and Penalty
   entries continue through **Record DOE** and **Add Penalty** in Sales PO details.

## How to use the updated template

Navigate to **Sierra Healthcare → Sales Orders → Upload Excel → Download 36-Column Template**.
The route stays `/operations/template.xlsx` so existing navigation links remain valid.

- For existing-line updates, always include `PO Number`, `Line Number` and
  `NUPCO Code`. Blank optional cells mean **No Change**. A typed zero is a
  real quantity/value. Supported optional fields accept `[CLEAR]` where
  explicitly documented by the existing importer.
- For new normal lines, include required `QTY` and `VAT %`, plus any other
  creation fields required by the existing Sales Order import validation.
- **Price**, `VAT %`, `QTY`, `Schedule Date`, `Remarks` and other supported
  editable fields use the current approval/preview service.
- `REMAINING QTY` retains its previously approved *reviewed quantity-target*
  behavior for existing lines; it does **not** directly rewrite invoices,
  bookings, holds, DOE or other canonical fulfillment history.
- Grey header columns are calculated, derived or reference-only. Leave their
  cells blank for uploads. Brown header columns (`Delivery Mode`, `Facility Type`)
  are managed through the Sales PO editor; the importer rejects nonblank
  classification changes with an explicit message rather than pretending they
  were saved.
- `DOE Quantity`, `DOE Unit Price Deffernce`, `DOE Value`, and
  `Penalty Description` are display/report fields. Add or correct those through
  the authorized DOE and Penalty workflows, **not** by typing them into Excel.
- This template's row 2 is empty. The instruction row in the original reference
  workbook is **not** included as import data.

## Local-only setup

1. Unpack `APEX_0205.zip` into a clean local folder.
2. Preserve your `.env` and private database configuration outside the ZIP.
3. Install/use the same Python dependencies and environment as APEX 0204.
4. Run existing safe database status checks before starting the ERP.
5. If the database is already at revision `20261122_0204_sales_doe`, **0205
   requires no new Alembic migration**. Earlier pending revisions must still
   be handled through the established reviewed updater process.
6. Open Upload Excel and download the revised template. A browser tab or cached
   earlier XLSX file will not change by itself; use a fresh download.

No migrations, user data writes, new database, or deployment are needed for the
0205 template correction. Sierra Life is unchanged.

## Verification limits

Offline header/parser checks and source syntax verification were executed.
The local environment does not have Flask, Flask-SQLAlchemy or a PostgreSQL
connection, so authenticated HTTP download and actual database import have
**not** been executed here. See `IMPLEMENTATION_REPORT_0205.md` for exact evidence.
