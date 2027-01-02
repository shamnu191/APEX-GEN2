# APEX GEN2 0400

This release continues APEX_0399_DigitalOcean_CMDOR.zip. It keeps one login and application, independent Sierra Healthcare and Sierra Life permissions, sessions and PostgreSQL transactions, and the signed intercompany channel.

## Deploying from 0399

Use the existing DigitalOcean configuration merge procedure in DIGITALOCEAN_DEPLOY.md. Keep production bindings private. The job, web service, Dockerfile, Gunicorn configuration, port, drain settings, health probes and session configuration are unchanged. Run the existing PRE_DEPLOY gate with APEX_AUTO_MIGRATE=true and wait for readiness before sending traffic to the new instance.

Healthcare uses DATABASE_URL and defaultdb. Revision `20270101_0400_pallets` adds one nullable NUMERIC(24,9) column to items. Existing rows start blank. The local and cloud migration sources match. Life uses SIERRA_LIFE_DATABASE_URL and apex_sierra_life. Its head remains `life_0057_invoice_files`. No backfill, new database, identifier sequence or index is required. Keep the compatible column if reverting application code. Do not drop it or reset either database.

## Using the changes

- **Items.** Pallet Capacity follows Pack Size. Use the Stock UOM in which the request quantity is expressed. Enter positive whole numbers for PCS and whole-unit products. Fractional raw-material units accept up to nine decimal places. The value must be below 10¹⁵. Pack size, net weight and factory order unit remain separate. Clear a value explicitly in Edit Item. Blank capacity alone leaves the item eligible.
- **Excel.** Use Download Template for current active suppliers, types and readable units. The supplied offline starter is in `SIERRA_HEALTHCARE/app/modules/items/assets/Item_Master_Upload_0400.xlsx`. G through J are Pack Size, Pallet Capacity, Product Net Weight and Stock UOM. For an existing parent, use a valid Item ID, Item Code or unique NUPCO Trade Code and a capacity. A shared NUPCO Code alone is insufficient. Leave flavour capacities empty. Old layouts and blank cells preserve the value. Use text cells for exact values over Excel's 15 significant digits.
- **ASN Booking Request.** Pending and Completed use the saved capacity at download time and each original requested quantity. Column G repeats the integer ceiling for that request line on each batch row. For 1,000 PCS with 800 per pallet and batches of 600 and 400, G shows 2 twice. Count the line once. I shows 600 and 400. Unavailable or incompatible capacity, nonpositive quantity or a result above Excel's exact 15-digit range leaves G editable and blank. No download writes a booking, allocation or GL. The standard ASN import is unchanged.
- **Back to List.** Each register return uses its own module destination. On a side-by-side view the action focuses the register and keeps the current detail state. On a stacked screen it returns to the list. Existing wizard, module navigation, cancellation and close actions remain distinct. The same stylesheet and placement logic ship in both workspaces.
- **Delivery Note Proof.** For an eligible delivered note, Take Photo asks a touch device for the rear camera. Upload Proof remains available for file or gallery selection. Photos use the existing proof slot, file policy, access checks and OneDrive destination. A cancelled capture leaves the note alone. For an unsupported camera format, select an allowed image. Retry first refreshes the slot after a failed transfer.

## Verification on isolated data

- PostgreSQL 16 passed paired fresh installation and populated 0399 upgrade checks. The upgrade ran one Healthcare revision. Both workspaces reported ready and the document registry verified. HTTP /healthz and /readyz returned 200. Existing migrations, the signed transport configuration and the packaged DigitalOcean policy are retained.
- Item tests covered creation, edits, clearing, invalid number and range handling, fractional kilograms down to 0.000000001, leading zeros, audit records, sparse updates, duplicate and conflicting identifiers, unchanged re-upload, parent and flavour export and re-import, and the actual 0399 generated workbook. The 0400 online template included 2,144 units in this test. Starter upload, preview and confirmation were exercised against Flask. Net weight, Stock UOM, Factory Order UOM, barcode, SFDA and shelf life survived the round trip.
- Workbooks exported by the application at 800 PCS per pallet gave 1, 1, 1, 2, 2, 2 and 3 for 1, 799, 800, 801, 1,000, 1,600 and 1,601. Tests covered two POs, mixed and missing capacities, 600/400 splits, 400 only, unallocated lines, an existing ASN selection, valid and invalid GL tokens, completed evidence and older saved results. A historical request for 1,000 retained that quantity when the live line showed 19. Changing capacity from 800 to 400 changed the new download from 2 to 3. No INSERT, UPDATE or DELETE occurred in the instrumented downloads.
- A 210-line export extended whole-number validation to G218, quantity validation to I218 and the filter to M218. The 10 AM default, blank invoice, delivery date and ASN fields, leading zeros, batch dates and original print settings were retained. The supplied form defines a print area of A1. Set a different print range in Excel when printing the entire sheet. Ten simultaneous or queued downloads on three threads produced independent workbooks.
- Chromium desktop and emulated iPhone 13, Pixel 7 and iPad layouts covered representative register returns, including Stock Adjustment in both workspaces, Damage and Samples, ASN Booking Request, Sales PO, Invoicing, Delivery Notes, Tasks, Item Master and creation views. Checks included unsaved tasks, the Damage and Samples discard prompt, single visible 44 px return targets, direct URLs and filtered page 2. Opening another app tab and using Alt+Q retained the original tab and filter. The changed templates parsed in both workspaces.
- With a simulated OneDrive backend, the camera path exercised cancellation, capture error fallback, invalid and oversized files, delayed callbacks after switching notes, a forced transfer failure, retry and double-tap protection. Preview, download, authorized removal, normal selection, replacement and desktop drag-and-drop passed. The server rejected pending (409), view-only (403), invalid content (415) and oversized (413) attempts. Recovery kept the original evidence identity for a pending note while blocking replacement. Delivery and inventory state remained unchanged.

## Performance measurements

These are paired local medians for 0399 → 0400. Alternating requests used the same host, comparable synthetic PostgreSQL data and authenticated sessions. Each route had two warmups and ten timed trials, or six timed trials for the item workbook endpoints. Wall and current-thread CPU times are in milliseconds. SQL counts include request overhead. The comparison row measures the server-side comparison directly. Bytes measure response bodies before HTTP compression.

| Operation | SQL statements | Wall ms | CPU ms | Response bytes |
|---|---:|---:|---:|---:|
| Pending ASN, 210 lines | 15 → 15 | 103.93 → 104.93 | 88.67 → 82.71 | 17,407 → 17,503 |
| Completed ASN, one line | 15 → 15 | 43.98 → 46.95 | 30.16 → 34.49 | 15,663 → 15,666 |
| Items, filtered page 2 | 16 → 16 | 87.41 → 92.82 | 74.76 → 81.60 | 199,774 → 201,391 |
| Item details | 9 → 8 | 37.01 → 37.82 | 26.97 → 26.52 | 865 → 889 |
| Compare 250 rows | 12 → 10 | 86.60 → 84.26 | 73.06 → 69.63 | — |
| Delivery Note details | 35 → 35 | 436.95 → 479.88 | 306.47 → 347.31 | 2,001 → 2,001 |
| Task detail page | 21 → 21 | 102.55 → 123.18 | 80.36 → 99.75 | 169,382 → 169,703 |
| Items template | 9 → 9 | 702.70 → 593.32 | 689.06 → 578.77 | 96,136 → 98,905 |
| Items export, 250 parents | 11 → 11 | 649.86 → 612.10 | 624.91 → 599.62 | 26,766 → 27,648 |

The pending export used 15 statements for both one and 210 unallocated lines. The request joins capacity and type using permanent IDs. The export path fetches only the required fields, releases the transaction before formatting and caches only the empty form. Item details load flavours together. The comparison skips unnecessary unit lookups. Unit names for custom codes on a list page are fetched in a batch. Template generation reuses cell styles and releases its connection before workbook formatting.

PostgreSQL EXPLAIN ANALYZE with buffers showed the item primary key serving the three distinct pending items and the evidence index serving the completed record. The 210-line request accounted for 210 of 213 request lines, and comparison matched 250 of 253 items. Small scans at this selectivity were reasonable. The sampled plans showed no temporary writes. No new index was justified.

Timing varied. Template, report and comparison medians improved. Some reads, especially the Task and Delivery Note detail endpoints, were slower in this run even with unchanged query counts. Showing Take Photo uses the metadata already in the note response. These results do not predict production latency.

## Verification limits

Production records and services were untouched. The measurements exclude network transit and live provider latency. Browser emulation does not verify physical cameras, native permission prompts, iOS Safari, installed-app OS behavior or every module and role combination. The workbook checks used automated XLSX readers and XML inspection. No desktop Excel print session was used. The packaged App Spec was checked against the bundled schema and deployment rules locally. The DigitalOcean CLI was unavailable. Live DigitalOcean deployment and Microsoft Graph were not exercised.
