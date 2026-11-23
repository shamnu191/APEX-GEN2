# APEX GEN2 0207 — Sales PO Optional Opening Delivered Quantity

**Local development package. Not deployed. No business data or database has been modified.**

## Where the change is

Sierra Healthcare → Sales Orders → Upload Excel → **Download 36-Column Template**.

The existing `PO` worksheet retains all 36 column headings. For a **NEW Sales PO line**, provide the required identifying fields, ordered `QTY` (Q), VAT % and other normal creation fields. **Delivered (R) is optional**:

| QTY (Q) | Delivered (R) | New line initial Remaining (S) |
|--:|--:|--:|
| 100 | blank | 100 |
| 100 | 20 | 80 |
| 100 | 60 | 40 |
| 100 | 100 | 0 |

Leave **REMAINING QTY (S)** blank: it is calculated in the ERP. If supplied together with Delivered on a newly created line, the uploader checks that it equals QTY minus Delivered; it never treats that pair as a second independent historical invoice. An entered zero is a valid zero, not a blank.

The importer rejects negative, fractional or greater-than-ordered opening delivery quantities. It does not create fake stock movements, Warehouse Transfer Outs or invoices. It saves the opening Delivered balance on the same canonical Sales PO line; later valid transactions follow the existing services. Uploading a different Delivered Quantity for an **existing** PO line is not an authorized edit and is rejected.

**Important:** An opening delivered balance is a historical fulfillment record, not proof of an invoice. If a subsequent imported/issued Invoice refers to the *same* historical delivery, reconcile that overlap through the existing authorized invoice workflow; this update does not infer invoice-to-delivery matching from an Excel number. The existing invoice, DOE, booking and hold rules remain independent and are still applied by canonical tracking.

## Local installation / migration

1. Extract the full ZIP into a new clean application folder; bring your existing private `.env` and runtime configuration across securely. Do not copy old generated source files over this build.
2. Stop local ERP processes. Back up and verify the development Healthcare DB before applying schema changes. Nothing in this package automatically changes your business data.
3. From APEX_GEN2 root in the configured Windows Python environment, inspect the current database and schema:

```powershell
.\.venv\Scripts\python.exe -m apex_runtime.migration_integrity
.\.venv\Scripts\python.exe tools\database.py healthcare status
.\.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0207-preview.json
```

4. Review database identity, profile, revision chain and preview. If the Healthcare DB is already at `20261122_0206_drq_location` with no other issues, the pending 0207 change should be `20261122_0207_opening_delivery`. If your current version differs, do not stamp, skip, or overwrite revisions. You can use the retained `APEX_UPDATE.bat` reviewed updater after validating the preview, or:

```powershell
.\.venv\Scripts\python.exe tools\database.py healthcare apply --file healthcare-0207-preview.json --confirm <reviewed-preview-digest> --expected-database <reviewed-local-database-name>
.\.venv\Scripts\python.exe tools\database.py healthcare verify
```

The angle-bracket arguments are placeholders, not literal arguments. Your local Healthcare database might be named `project_two` while DigitalOcean is `defaultdb`. **The target must be the configured verified Healthcare database, never the Life database.**

5. Start the local app; download a *fresh* template (avoid cached copies). Upload a small test workbook to verify the desired comparison before committing. The UI is staged: **Upload & Compare → Review → Confirm**.

## Migration design

`20261122_0207_opening_delivery` adds a single Healthcare `operations_order_lines.opening_delivered_qty BIGINT NOT NULL DEFAULT 0` with an on-line constraint (`0 <= opening_delivered_qty <= quantity`). All existing rows are initialized to zero; no old delivery, invoice, stock, approval or numbering records are modified. Both existing Healthcare migration profile histories contain the same forward-only change. Life remains unchanged.

**No change to the 36 Excel headers:** `Delivered` stays column R, `REMAINING QTY` stays column S. Header R accepts new-line historical opening values through the updated upload controller.

## Evidence and limits

Review `IMPLEMENTATION_REPORT_0207.md` and `tests/test_sales_opening_delivered_0207.py`. Tests executed in this build cover isolated source logic, arithmetic, rendered PostgreSQL SQL, template header continuity and migration manifests. **Live Flask and PostgreSQL integration tests were not executable in the current environment.** The user’s actual database has not been opened. Do not consider a live migration or import proven until validated locally.

No deployment, cloud database operation or Git push was performed.
