# APEX GEN2 0366

Released 22 December 2026. The latest 0365 DigitalOcean archive and the preceding 0365 delivery contained the same 3,545 application files. This release continues from those files.

## Healthcare · Auto Allocation in Excel

Open **Operations → Auto Allocation → Excel**. The PO Requirements and Available Stock templates are unchanged. The first sheet of the automatic download now has this order.

| PO | Line | Area | Item Name | Batch | MFG | EXP | Requested Qty | Qty | Shelf Life % | GL | ASN Type | Priority |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |

**Sum Qty for stock usage.** Requested Qty repeats the original demand on every contributing batch and ASN. Count it once per PO and line. For a request of 1,000 split into 600 and 400, the two rows each show 1,000 requested. Their combined allocation is 1,000. Priority is the input priority. ASN Type retains the planner's own sequence and GL designation.

An Area supplied in the PO workbook is retained independently of distribution. A five-column input can omit it when sharing is disabled. Area remains mandatory on positive demand when distributing strictly between 0% and 100%. The second sheet and the allocation algorithm are unchanged. Minimum ASN Qty is inclusive, and zero distribution still allocates nothing. This report does not post stock or create bookings.

## Healthcare · Sales PO line

Select a line in **Operations → Sales PO**. Each line opens on **Line Details** with its six live quantities above the tabs. Expand any of the five sections to view the original fields. Draft fields stay in place while switching tabs.

- **Invoices** shows invoice references, authorized linked ASNs, effective quantities for this line, dates and receipt status.
- **Booking History** includes historical ASNs and bookings off the current schedule. Only Rejected and Not Delivered count as failed.
- **GR & SUS** shows one row per invoice. SUS uses the NUPCO invoice number. Missing references display an em dash. Values include VAT on this line's effective contributions only, using the invoiced prices, tax snapshots and existing cancellation rules. Restricted Sales accounts receive no monetary value or currency in the history response.

The first visit to either invoice tab loads one shared result. Booking History loads independently. Leaving the line cancels outstanding history work. A successful save invalidates that line's documents. The 0365 combined history response remains supported.

### Manual DOE

Expand **Line Details → DOE Details → Add DOE**. Record the date, whole quantity, unit price difference and remarks. The form previews the value to three decimal places. Opening the ordinary PO editor is unnecessary. Finish any unsaved PO edits before starting a separate DOE transaction.

Posting requires the existing DOE permission, a cancelled normal line and a valid Item Master link. The eligible DOE amount is the retained fulfilment balance after outstanding commitments, including uninvoiced deliveries and pending requests beyond the existing holds. The operational Remaining quantity of a cancelled line stays zero. The eligible DOE balance is displayed separately. A blocked action explains why. A stale line or changed reviewed balance requires fresh review. **DOE & Penalty History** retains recorded and reversed transactions.

## Life · Finished Products

1. Apply any filters in **Master Data → Finished Products** and click **Download BOM Template**. The workbook includes every matching authorized product, across pages.
2. Keep the seven headings. Each existing ingredient has its own row. A product without a recipe has one starter row. For a further ingredient, copy columns A through D to a new row and enter the raw material, weight and unit in E through G.
3. Enter all quantities for **one finished piece**. Repeat the same product weight and unit on every ingredient row. The product weight is used once. Keep item codes as text and select the material by its combined code and name. The unit and material dropdowns extend through the last Excel row.
4. Use **Upload BOM Excel** and review the complete recipe for each product. Rows may be separated or reordered. If needed, choose an authorized production line and select **Review changes**. Resolve all invalid entries before saving.
5. Check the proposed removals, enter the change reason and explicitly confirm replacements. **Save & Activate BOM** uses the existing versioned approval and audit workflow. An error rolls back the whole upload.

Blank ingredient rows, omitted products and unchanged recipes do not delete or replace any BOM. Omitting only part of an existing recipe proposes those ingredients for removal. The review shows them explicitly. Files with the signed 0365 horizontal layout can still be uploaded. New downloads always use seven columns.

The existing editor limit of 1,000 distinct ingredients per recipe remains. For large imports, use register filters and keep each recipe together. The application accepts up to 5,000 products, 50,000 worksheet data rows, 8 MB compressed and 32 MB expanded. The protected identity sheet binds codes to the originating Life database, permanent product and material identities, unit identities and recipe versions. Editing the visible worksheet does not change master identities.

## Deployment and rollback

Use the existing Stage 2 GitHub deployment, attached databases, signing keys, session configuration and encrypted environment bindings. Keep the existing PRE_DEPLOY command and read-only web startup. The packaged App Spec and both Alembic histories are unchanged. This update needs no new migration, one-time approval marker or App Spec upload. Keep the usual readiness and pairing checks enabled. To roll back application code, redeploy the verified 0365 commit with the same bindings. Keep committed business data and migration history. Save new row-based workbooks for use on 0366 or later if code is rolled back.

## Verification completed

Tests ran against isolated synthetic Healthcare and Life PostgreSQL 17 databases with the application, Flask handlers, Chromium and openpyxl. Database fixtures and all test tools are outside the release.

| Area | Observed result |
| --- | --- |
| Allocation compatibility | Compared 1,200 generated scenarios with the 0365 planner, each with Minimum ASN Qty enabled and disabled. All 2,400 comparisons matched for allocation decisions, original result fields, summary and Inventory Usage. Independently checked demand, priority, conservation and the full-or-skip threshold. |
| Excel download | Both upload templates matched 0365 byte for byte. Reopened the five browser-generated results. Verified all 13 headers, filter through M, frozen row, leading zeros, numeric amounts and priority, date formats, shelf-life percentages, ASN labels and batch totals. The 1,000-unit line with priority 31 retained its Area and requested quantity on the 600 and 400 rows in two ASN groups. |
| Distribution | Blank and 100% kept Area. The five-column file worked without sharing. Missing Area with sharing was rejected. With distribution at 50%, a 500 threshold, demands of 500, 500 and 1,000 and 930 on hand, the decisions were 500, 0 and 430. Zero distribution returned zero allocation. |
| Line history | On first open there was no history request. Revisiting all tabs issued one invoice and one booking request. Unsaved remarks survived switching. A delayed response from the first line could not overwrite the second. A successful edit refreshed the active history and retained the open line. The earlier combined history API also responded successfully. |
| Invoice arithmetic | One invoice covered two lines for the same item. The first had contributions of 20 less 2 cancelled plus 5, totalling 23 units and SAR 264.500 including VAT. The second had 80 units and SAR 920.000. The paired GR and NUPCO references stayed intact. A pending invoice showed dashes. A fully cancelled contribution showed zero. |
| History and access | The admin saw four invoices and the restricted account saw three. The response for restricted Sales access omitted money and currency. An inaccessible line and an unauthorized DOE action were denied. Seven historical records included an approved ASN, a confirmed delivery, rejected, not delivered, cancelled and returned documents and a standalone booking. Exactly two counted as failed. |
| Manual DOE | Admin and non-admin posts for 35 and 8 from 1,000 yielded 965 and 992 eligible units. With only ordinary PO viewing plus explicit DOE posting, a user posted the entire 1,000 without an Edit switch. Active and unlinked lines explained the block. Stale versions, changed balances and overposting were rejected. Two simultaneous identical submissions returned the same transaction ID, with one creation. A reversal restored the balance and the cancelled line retained its history after reopening. |
| BOM workbook | A single browser click produced a seven-column workbook with 93 products and 97 component or starter rows. Reordering left all six original recipes unchanged. Checked a filtered download, dropdown ranges, active-line selection and a round trip of 500 grams with 0.25 kg and 1 PCS. Earlier signed 0365 templates were also accepted. |
| BOM activation | Inserted and appended rows, interleaved products and used decimal quantities and aliases. The browser confirmed ten recipes and 34 components. Counts included 1, 3 and 23 with product weight fixed at 500 grams. Verified a nine-place decimal, unchanged prior versions, no duplicate save on retry, ten unchanged on re-upload and 16 unchanged on a fresh full round trip. Existing production, booking, consumption and inventory receipt snapshots compared equal. |
| BOM validation | Rejected conflicting weights and units, duplicate ingredients, incompatible units, incomplete entries, unknown materials, code and name errors, zero weights, changed review data, stale versions, a foreign database identity and unauthorized scope. Saved records were unchanged following invalid submissions. Removal required confirmation and preserved the previous version. Ingredient review used 17 SELECT statements for both one and 23 components in the measured route test. |
| Access test rerun | One test constructed the Life route from the wrong local URL. A separate test omitted the template token during line selection. The corrected tests passed using the actual route and retained review token. Two restricted accounts received HTTP 403. An inactive line was rejected, then an authorized line was selected and persisted. |
| Deployment | On the local PostgreSQL pair, PRE_DEPLOY verified both workspace contracts and pairing with no schema changes. Build 0366 returned HTTP 200 for /healthz and twice for /readyz. The 0365 application then returned HTTP 200 for /readyz against the same pair. The existing App Spec passed doctl schema validation. The four changed JavaScript files passed syntax checks. |

## Verification limits

The local databases contained synthetic records. No production data was accessed and no deployment was performed. The live DigitalOcean cutover, production workload, existing customer configurations, desktop Excel and other browser or mobile clients remain unverified. Workbooks were edited and reopened programmatically. Chromium exercised the actual APEX download, review and confirmation screens. The rollback check verified local application readiness on the same schemas. It did not simulate overlapping live traffic.
