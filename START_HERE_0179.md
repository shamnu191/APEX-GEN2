# APEX GEN2 0179 — Auto Allocation selection, batch export and blank Search

Complete application based on 0178. Changes are limited to Sierra Healthcare Auto Allocation. The current ERP-sized Modules ribbon, global Aurora shell, every Sierra Life file, stock/Remaining services, Booking workflow, database routing and migration history are unchanged.

## Using the corrected workflow

1. Open **Sierra Healthcare → Operations → Auto Allocation → Create Auto Allocation**.
2. Enter Minimum PO Coverage, Distribution, or both. Both blank is invalid. If both are entered, Distribution must be at least Minimum; equality is allowed. No hidden minimum is applied to Distribution-only planning.
3. Leave Search empty to include all authorized matching open lines, or enter optional Search/Area/Type/Schedule filters. Click **Auto Allocate**. Typing does not fetch results.
4. The backend plans shared stock across the matching candidate population before displaying up to 50 funded lines per page. Row checkboxes select individual lines; the **Select** heading checkbox selects/deselects only the current page. A partial page shows an indeterminate checkbox. Selections on other pages remain selected; **Clear Selection** clears the entire selection.
5. **Download Allocation Excel** works even with nothing selected. It exports the current visible funded page into exactly **PO Line Allocation** (one row per PO line) and **Batch Allocation** (one row per canonical batch/placement allocation). Both sheets use the same validated snapshot and are marked Proposed / Not Yet Booked. Repeated line/batch available quantities are context, not additive totals.
6. Auto Qty remains editable; Enter or leaving the field applies a controlled replan. Reductions scan past nonqualifying candidates. Previously selected invalid lines remain in review until resolved. Neither selection nor export books or reserves stock.
7. Review & Book, its separate ASN Excel, drafts, mandatory reference and optional delivery date remain available. Only **Confirm & Book** invokes the existing canonical Booking workflow.

## Explicit operational limits

The inherited safe limits remain **20,000 qualifying candidate PO lines**, **50,000 eligible stock positions**, and **1,000 manually selected/overridden lines per allocation**. Above these limits, the operation fails with a clear request to narrow scope; it does not silently display a truncated plan. Pagination is NOT a 50-candidate cutoff. Stock counters remain item/warehouse-specific; only a bounded set of pools is rendered at once.

## Local update safety

Extract to a fresh folder and preserve the correct root `.env`, stable signing keys and separately stored uploads. Keep backups and the working installation intact. First acceptance-test against restored local database copies.

```bat
SETUP_APEX.bat
APEX_UPDATE.bat --check-only
```

No migration or new dependency is added. Databases current on 0178 require no schema changes. After successful checks use the established `RUN_APEX.bat` workflow. If older migrations are pending, retain the backup-first, explicit-confirmation procedure in `APEX_UPDATE.bat`; never stamp, reset, downgrade or bypass guards.

Inherited heads: Healthcare `20261111_0159_auto_allocation`; Life `life_0009_central_scope`. Local database names may differ from cloud names; keep the existing environment configuration. The DigitalOcean pre-deploy migration behavior is unchanged; its release identifier was updated for 0179. No production database migration was run during packaging.

See `DIGITALOCEAN_UPDATE_0179.md` for production-specific release and verification notes. No deployment, GitHub write or access to user business databases occurred.
