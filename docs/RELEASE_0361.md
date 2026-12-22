# APEX GEN2 0361 · Sierra Life BOM Excel entry

This release continues APEX 0360 DigitalOcean. It adds Excel entry to Sierra Life → Master Data → Finished Products. The individual BOM form, Finished Products export, Raw Materials upload, Factory tracking and Sierra Healthcare application files are unchanged.

## Working with a template

1. Filter the Finished Products register, then open **BOM Excel Template**. The template includes every matching product across the register pages within the editor's scope. The preview pages keep the workbook together in memory. The two original material groups expand for longer recipes.
2. Enter the product content and the raw materials for one finished piece. Use the code and name together in each material cell. Use **+ Add Raw Material** at the right to add three columns at a time. The current limit is 1,000 materials per recipe.
3. **Download Excel Template** saves the complete grid as a macro-free workbook. Keep the product rows, their order, headings and protected sheets intact. Use **Upload BOM Excel** to review a filled workbook. **Edit template** reopens the grid for corrections, extra groups or a new download. A download does not activate a recipe.
4. Review new and changed recipes, including the listed removals. Use the status counts to filter the review. **Edit row** opens the corresponding product. For a product missing its production line, choose an available line during review and run **Review changes** again. The line selection and change reason belong to this review and are not workbook columns.
5. Resolve every invalid row before saving. Enter the change reason, confirm any replacements, then choose **Save & Activate BOM**. Blank and unchanged rows do not create versions. A blank recipe cannot delete an existing BOM. A stale workbook requires a fresh template and review.

All BOM weights use the existing positive decimal and conversion limits. The workbook uses readable units such as PCS, kg, grams, mg, L and mL. Unit symbols can be case-sensitive. Product content and per-piece material quantities are separate from order and stock units. Excel has a 15-significant-digit numeric limit. APEX retains the original higher precision for unchanged numeric projections. Use the APEX grid when editing values beyond Excel's precision. The existing master import limits are 5,000 products and 8 MB per workbook, with a 32 MB expanded limit. Narrow the filters for larger selections.

## Identity and approval

The workbook includes an authenticated, encrypted snapshot bound to the local Life database. The product rows carry the original permanent identities, names, codes and version fingerprints. The associated measurements and material labels resolve against existing Life records. The server repeats authorization and validation at review and confirmation. The same Finished Products edit and BOM approval rights apply at each entry point.

Confirmation binds the reviewed values, conversions, production lines and removals to the authenticated reviewer. It takes the existing Factory transaction lock, locks current records and calls the individual Save & Activate routine in product ID order. One commit covers the complete batch. The existing version, audit, production and reservation rules remain in force. No master records, stock transactions or units are created by parsing a workbook. The workflow adds no polling or background jobs.

## Local verification

Tests used isolated PostgreSQL databases with synthetic records, Flask requests with fixture identities, generated workbooks and a local Chromium session. The browser exercised the rendered register and dialog through local application handlers. Unrelated remote session and notification services were isolated. Server permissions and CSRF were also checked through Flask. These checks did not use a live customer database.

- A 90-product register returned every matching row across nine pages. A scoped editor saw 89 products. An out-of-scope workbook was rejected. Filtered, empty, view-only and missing-approval cases were checked. An unassigned product offered only the authorized active production line.
- One-, two- and four-material recipes were activated. The existing longer BOM reopened with all four groups. Each of the first two additions increased the column count by three with no additional request. Reopening, extending and downloading the filled workbook kept the entered values. A 1,000-group workbook round-tripped.
- Text item codes with leading zeros, protected identities, editable cells, frozen columns, material lists and unit lists were checked. The 500 grams product with 0.25 kg and 1 PCS retained its values and units. Decimal precision, standard conversions, mixed units and aliases were exercised. All 2,144 active catalogue labels resolved back to their original identities in the fixture.
- Blank rows, reordered ingredients, aliases and an unchanged re-upload created no revisions. Unknown or ambiguous units, invalid quantities, wrong identifiers, duplicate products or materials, incomplete groups, incompatible units, formula cells and stale versions were rejected. Invalid material and quantity errors identified the Excel row and column.
- The reviewer saw explicit ingredient removals. Missing change reasons, unconfirmed replacements and changed review payloads were blocked. An approved update appeared in the individual editor. The previous version remained in history with the new version and three associated audit events for the change.
- One invalid row prevented a mixed import from posting. A forced failure during the second activation rolled back both changes, profiles and audit entries. Concurrent confirmations yielded one successful commit and one stale response. A retry created no duplicate revision.

## DigitalOcean

Use the existing Stage 2 bindings and deployment sequence with the maintained `deploy/app.yaml`. Keep the application secret stable for sessions and previously downloaded workbooks. The PRE_DEPLOY job retains exclusive migration responsibility. Web startup remains read-only. Both independent histories and the signed intercompany protocol are unchanged. Code rollback to 0360 needs no schema downgrade. Saved versions remain regular Life BOM records. Excel entry requires 0361.

The local paired PRE_DEPLOY and read-only startup checks passed without schema changes. Both /healthz and /readyz returned HTTP 200. The readiness response identified 0361. The combined application registered the five BOM Excel endpoints only in Life. Both new assets were served, and a request with the 0360 Life asset revision redirected to the current revision.

The package validates both migration profiles and the maintained App Spec. The DigitalOcean CLI schema-only validation also passed. No live deployment, production sign-in, native desktop Excel session or production-scale load test was performed.

