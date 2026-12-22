# APEX GEN2 0365 · Minimum ASN Qty in Excel allocation

**Sierra Healthcare → Operations → Auto Allocation → Allocation method → Excel**

The 0364 DigitalOcean release already included the two download controls. This release keeps their IDs, routes, access checks and single-click behavior. Downloading a template leaves the current files, mapping, settings and results in place. Only **Allocate** starts a calculation.

## Workbooks and settings

| Template | Single sheet | Header order |
| --- | --- | --- |
| PO_Requirements.xlsx | PO Requirements | PO, Line, Item Name, Qty, Area, Priority |
| Available_Stock.xlsx | Available Stock | Item Name, Batch, MFG, EXP, Qty |

Both templates are blank and use a frozen, styled first row. Enter PO, Line and Batch as text to keep leading zeros. Enter whole quantities and a whole Priority starting at 1. Enter real Excel dates for MFG and EXP. They display as DD-MM-YYYY. Workbook validation supplements the existing server checks. Previously supported header aliases, Priority before Area, manual mapping and five-column PO files remain supported. Area is required for every positive-demand line whenever Stock Distribution is strictly between 0% and 100%.

**Minimum ASN Qty** is optional. Leave it blank or enter 0 to use the original percentage rules. The screen accepts up to 999,999,999,999,999 PCS, matching the whole-quantity range in the workbooks. Plain digits and correctly grouped thousands are accepted. Reset clears the field with both files, mappings and results.

For a positive threshold, priority and original upload order still determine each turn.

1. At or below the threshold, fill the entire original PO line from eligible stock of the same item, using earliest expiry first. Multiple batches may contribute. When the full amount is unavailable, the planner takes nothing and shows the eligible balance at that turn in the shortfall reason.
2. Above the threshold, use the percentages on the entire original line. A resulting ASN may be smaller than the threshold. The threshold is never compared with a batch, remaining balance or GL group.
3. Blank Stock Distribution keeps the full initial target. Explicit 0% allocates nothing. Distribution below Minimum PO Coverage is rejected. When sharing is active, only larger lines participate in the proportional area and line calculations.
4. Both passes merge before the existing 66% shelf-life and GL split tests. The combined quantity of a fully funded line stays intact across any permitted split.

The planner uses the two uploads within one request. It ends the clean authorization read transaction before processing the workbooks. No supplier or inventory query supplies template data. Each calculation starts again from the original uploaded stock. The automatic download retains **ASN Allocation** and **Inventory Usage**. This workflow cannot reserve inventory, change POs, create bookings, issue a guarantee letter or submit to NUPCO.

## Verification on 22 December 2026

The final Chromium run used the combined local application with an isolated pair of PostgreSQL 17 databases and synthetic users. It reopened 68 allocation reports and 12 template downloads. The checks covered exact filenames, sheet names, ordered headers, styles, frozen rows, validation, leading zeros, dates, correct item and batch data, continuous ASN numbering and GL labels. No line exceeded its demand. Each batch's allocated and remaining quantities summed to its original stock.

| Test | Observed result in PCS |
| --- | --- |
| Threshold 1,000, coverage 25%, distribution 30%, requests 800 / 1,000 / 2,000, stock 2,400 | 800 / 1,000 / 600 |
| Same requests, stock 1,700 | 800 / 0 / 900. The middle line showed 900 eligible at its turn. The last line received 600 initially and 300 through sharing. |
| Same 1,700 pieces, threshold changed to 500 | Initial 240 / 300 / 600. The remaining 560 split into 118 / 147 / 295. Final 358 / 447 / 895. Restoring 1,000 reproduced 800 / 0 / 900. |
| Threshold 1,000, distribution 30%, requests 1,000 / 1,001, stock 1,300 | 1,000 / 300 |
| Request 999 with 400 and 599 eligible | 999 across two GL groups |
| Request 999 with 400 and 598 eligible | 0. All 998 remained available and a later larger line could use them. |
| Request 999 with only 599 eligible after the shelf filter | 0. Excluded, expired and unrelated stock stayed unused. |
| Two areas requesting 800 and 1,500 with stock 700 | 0 / 700. The latter received 450 initially and 250 through sharing. |

The first-pass balances, coverage floors and participants were checked separately for six boundary cases. Additional checks included the following.

- Template downloads before selection, after selection, during mapping, after calculation and while paging preserved state. Files filled with line 00010 and batch 00042 uploaded directly. Reordered and aliased headers, five-column files, missing Area, invalid dates, duplicates, manual mapping and Reset were exercised.
- The screen and direct submissions rejected negative, fractional, malformed and out-of-range thresholds. Coverage alone, distribution alone, both, neither, explicit 0%, the smallest positive threshold and the upper limit were checked.
- Each of 16 baseline scenarios ran with the threshold blank and again with 0. All 32 matched the original 0364 calculation, including allocation rows, GL grouping, inventory balances and shortfall summaries. The cases included proportional rounding ties, recalculation, priority, batch merging and GL boundaries. Another 1,200 seeded in-memory cases checked full-line decisions, priority-turn balances, conservation of stock and parity with the rule disabled.
- Administrator and editor sessions produced independent results. View-only requests to both download routes and Allocate returned HTTP 403. A missing CSRF token was rejected. Choose POs and Saved Allocations opened. The instrumented Excel requests showed no database writes.
- One PO line and 5,000 PO lines with 5,000 stock rows each used 13 existing request-level reads. The larger case produced 11,680 allocation rows and 5,930 ASN groups in 2.68 seconds of server processing. The two connection checkouts lasted 4.6 and 7.0 milliseconds. These local timings are observations, with no production performance guarantee.

## Deployment and limits

Use the current Stage 2 DigitalOcean settings and existing GitHub deployment path. Keep the live database bindings, domains, capacity, signing keys and environment values. The maintained App Spec remains in `deploy/app.yaml`. No new schema revision or manual data update is needed. PRE_DEPLOY retains responsibility for migrations. Keep the web role read-only at startup. After rollout, check `/readyz` for HTTP 200 and `X-APEX-Rollout` equal to `0365`. Refresh an existing 0364 planner tab to load the new field. Reverting the application code to 0364 uses the same database schemas.

The Healthcare Git ignore file previously excluded the two planner workbooks on a fresh checkout. Both now have explicit exceptions, just like the existing invoice and Sales PO templates. Include the updated Healthcare .gitignore file when copying these sources into the deployment repository.

The local PRE_DEPLOY gate verified both workspace contracts with no schema changes. Build 0365 returned HTTP 200 for liveness and both readiness probes with the expected readiness rollout ID. Build 0364 subsequently started with the same databases and its readiness probe returned 200. The local App Spec schema check and application configuration check passed. No production data, live DigitalOcean cutover, remote traffic, other browser engines or external NUPCO actions were tested. Live booking and posting workflows were outside this Excel-only change.

