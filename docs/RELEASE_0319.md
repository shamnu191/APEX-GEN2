# APEX GEN2 0319 — Raw inventory, BOM demand and Inventory actions

Release prepared 14 December 2026. Complete application continued from the exact delivered `APEX_0318_Factory_Access_Dispatch_Inventory_Correction_Complete.zip` (SHA-256 `0eb8dbd9d422d5e894aa84abb06de12a88caeda40bb232b9707f8f906e953e92`).

## Changes

### One normal raw Inventory workflow

Raw materials are received through existing Inventory Direct Entry, Inventory Excel and the existing supplier receipt path. The native raw supplier PO action opens the normal receipt with its exact permanent PO-line identity. Normal Inventory permissions apply; an additional Material Requirements/Quality grant is not required to receive raw stock. Compatible UOM conversion and exact fractional quantities are preserved. Physical placement remains required where the existing receipt flow creates Unallocated stock. Eligible physically placed stock becomes available without another receipt or routine raw inspection/release action.

The separate Raw Lots screen, receive/update forms, navigation and Customer Supplies BOM checkbox are removed. Old Raw Lots bookmarks redirect to normal Inventory; obsolete mutation endpoints reject the retired operation. The internal RawLot record remains only for source/position traceability and historical foreign keys. It owns no additional quantity. No Quality test, regulatory clearance, customer ownership transfer or second stock receipt is fabricated.

Normal manufacturing requirements use factory-owned eligible stock and the normal Supplier Master. Historical actual customer/external ownership, explicit HOLD/REJECTED/QUARANTINE states, real flags, removal, expiry and other legitimate restrictions remain enforced. Relocations and alternate-location returns inherit the exact source restrictions, including destinations whose original base quantity is zero but whose net stock is positive.

### Current BOM for the uncommitted remainder

Save & Activate BOM updates affected uncommitted work and material requirements using the latest approved recipe and exact UOM conversion. Reconciliation separates finished units already committed to Pending/Started production and historical slots before converting the remaining units with the new recipe. It never subtracts an old recipe's raw quantity from a new recipe's requirement.

Existing production bookings and historical slot/batch allocations retain their original BOM IDs. Starting issues the booked recipe once through the canonical movement ledger. Partial completion, cancellation, consumption and returns retain their original source links. Current planning coverage, shortages, Add to Production preview, FEFO/manual confirmation and material issue use the same eligible positions and live balance policy. Already placed purchasing commitments remain historical commitments; affected unplaced shortage requests can be retired or adjusted without deleting them.

The secondary historical planner can explicitly link an existing Pending Production Order by permanent ID when both planner and production rights apply. The work, quantity, line and original recipe must agree. An unlinked historical slot remains an independent commitment; matching names or quantities never silently merge records. Ambiguous overcommitment is reported for review. Cancelling timing alone does not release the production booking.

### Flag, Unflag and Remove from Inventory

The existing Inventory services and StockActivity ledger support normal raw and finished-product actions. Flag/Unflag requires an authorized Inventory editor and a reason. Flag scope is stated as the exact receipt and its actual positions. Flagging preserves physical quantity and blocks new use; existing commitments must be safely cancelled or replanned first. Unflag preserves expiry, restricted ownership and mandatory finished-product controls.

Remove uses the exact position ID, entered quantity, reason, current password and stable retry identity. Partial or full removal is checked against the current uncommitted balance under lock. One immutable movement reduces the live balance; the original receipt, position quantity, batch, dates, source references and history remain. Database constraints reject source mismatches and updates/deletion of marked balance movements. Retrying the same operation does not post another movement. Same-named batches on unrelated receipts/items are unaffected.

Finished products retain active-line/customer scope, quarantine, authorized manual release, partial rejection and final warehouse placement. Rejected quarantine disposal requires the applicable release authority and cannot later be released a second time. Inventory Summary remains batch-first, with expandable exact positions, Qty-only Life display, stable string BIGINT identities, default 10-row pages and the numeric Enter page-size control.

### Bounded automatic refresh and cache synchronization

The owning database transaction appends indexed affected-material signals. It does not hold a shared checkpoint row while writing business stock rows. A reconciliation captures exact visible signal IDs and acknowledges only those IDs after its successful calculation. A late commit with a lower sequence ID remains pending. Rollback preserves both business and refresh consistency. Reconciliation output, including provisional reservations and derived surplus, does not create an endless refresh loop.

Reviewed statement triggers cover 34 input tables (102 insert/update/delete triggers), including stock, BOMs, work/production commitments, native supply, master eligibility and genuine holds. Timed offer expiry and stock expiry are tracked independently of new business writes. The existing maintenance cycle drains bounded pools; authorized reads refresh dirty pools in their permitted scope. Unchanged reads make a lightweight clock query rather than repeating stock hydration and netting.

The existing centralized business cache includes the relevant source dependencies. Internal refresh bookkeeping and live stock-action dialogs are not persisted as business datasets. Changed views refresh their current committed window without reloading the whole page. Draft filters, unsaved edits, selected rows and scroll remain. A user/workspace change or revoked access clears protected data and dialogs and prevents a late response from restoring them. All write actions still validate authoritative PostgreSQL records.

## Reported GF510 scenario

Actual isolated data included 3,000 KG in eligible unexpired batches 123 and 1412, latest approved BOM version 6 at 10 g per piece, 5,000 approved pieces and a 3,000-piece schedule. The existing Work initially pointed to the retired 250 g recipe.

| Check | Verified result |
| --- | --- |
| 3,000-piece schedule requirement | 30 KG |
| 5,000-piece total requirement | 50 KG |
| Can Produce, with no other limiting material | 5,000 pieces |
| Shortage | 0 |
| First eligible FEFO batch | 123 |
| Existing and newly received work | Current uncommitted recipe applied |
| Mixed historical example | 1,000 Pending pieces retain 250 KG; the remaining 4,000 pieces require 40 KG at 10 g |
| Start/retry | Original recipe issued once; retry posts no second issue |

## Migration and deployment

A fully migrated 0318 installation requires four new additive Life revisions:

| Revision | Purpose |
| --- | --- |
| `life_0030_raw_inventory` | Verified canonical raw trace evidence, normal raw receipt policy and safe obsolete-inspection reconciliation |
| `life_0031_demand_bom` | Historical slot/batch BOM snapshots; uncommitted remainder can use the current version |
| `life_0032_inventory_actions` | Exact immutable ledger balance links, fractional internal movement quantities and genuine flag/control distinction |
| `life_0033_material_refresh` | BIGINT checkpoints/signals, indexes and reviewed transactional source triggers |

Life ends at `life_0033_material_refresh`. Healthcare's local/cloud head stays `20261213_0318_inventory`; all Healthcare application files and all 399 previously packaged migration-manifest entries remain unchanged. The 403-entry current manifest verifies the four additions too. There is no new runtime dependency, mandatory environment variable, authoritative database, worker, account recreation, peer overwrite or repeated Factory transition.

Use the existing paired updater or DigitalOcean PRE_DEPLOY command `python -m deploy.predeploy_gate --migrate`. Keep Healthcare `defaultdb` through `DATABASE_URL` and Life `apex_sierra_life` through `SIERRA_LIFE_DATABASE_URL`, with separate sessions, transactions and migration histories. Retain signing keys, instance UUIDs, peer records, storage and configuration. See the current root `DIGITALOCEAN_DEPLOY.md` and `docs/FactoryFlow.md` for the reviewed status/preview/apply procedure.

Migration and follow-up reconciliation preserve quantities and source history. Verified stock blocked solely by obsolete routine inspection becomes eligible; real holds, flags, rejection and external ownership do not. Ambiguous positions remain restricted with an explanation. An authorized reviewer can inspect a bounded window using:

```shell
python -m tools.raw_inventory_reconcile status --admin-id LIFE_ADMIN_ACTOR_ID --limit 200
```

`LIFE_ADMIN_ACTOR_ID` is the existing permanent Life actor mapped to a currently authorized shared Administrator. For an applicable correction, inspect exact `--position-id` values, review the returned evidence digest, then use `apply` with those same IDs, `--confirm` and a reason. The tool rechecks and locks the evidence, preserves quantities and ownership, and records the correction. It cannot override a real restriction or merge identities. No follow-up tool run is necessary for already valid normal stock.

## Actual verification

Verification used isolated PostgreSQL 16.2 databases named `defaultdb` and `apex_sierra_life`, the actual reviewed migration commands and current application services. It did not use a SQLite substitute or schema creation alone for the final migration/service checks. Signed login/introspection checks used isolated Healthcare credentials and mapped Life identities.

The final regression coverage includes:

- Direct Entry and Excel exact conversion, approved aisle allocation, optional raw dates, normal Inventory rights, neutral regulatory state and duplicate/concurrent receipt prevention.
- Native supplier PO receipt and approved remaining quantity validation; no duplicate receipt, stock trace or movement.
- Fractional Pending Placement through the actual authorized route: 0.125 KG followed by 1.875 KG from the same 2 KG receipt, original operation-key retries, exact destination/internal movement accounting, and unchanged whole-unit nonraw placement. The rendered form preserves nine decimal places, exact BIGINT identities and quantities above JavaScript’s safe integer range.
- Fractional relocation, zero-base destination issue/return and exact source restriction inheritance through actual Transfer Return and Holding release. The Holding create/cancel/reconciliation helper calls were reviewed in source but were not separate functional cases in this release. A CLEAR/CLEARED receipt cannot bypass a historical CUSTOMER/HOLD trace through generic dispatch.
- Current/stale/mixed BOM demand, Save & Activate effects, original Pending/Started recipe preservation, manual and FEFO booking, stale preview rejection, partial output/quarantine and cancellation/return.
- Real independent PostgreSQL races for competing production bookings, booking versus Flag, booking versus Remove, and competing stock removals.
- Exact flag/removal scope, quantity preservation, expiry after Unflag, over-removal rejection, genuine View/Edit checks, line/customer protection, immutable ledger guards and finished-product rejection/disposal/release interactions.
- Header-only hold release, UOM/supplier activation, native PO placement/response/cancellation, old and new source item IDs, timed offer expiry and convergence after reconciliation's own legitimate source changes.
- A real two-backend checkpoint/source lock-order case and an out-of-order signal commit; no deadlock and no lost lower-ID signal. An additional real movement/reconcile race reproduced PostgreSQL 40P01 through the StockActivity Item/PO foreign keys. Reconciliation now uses FOR NO KEY UPDATE for those parent rows, retaining business-row exclusion while allowing foreign-key key-share checks. Both transactions then committed; exact total stock, requirement, allocation, shortage, Can Produce and a new 3 KG FEFO booking remained correct.
- Authenticated dirty GETs for Sales orders, order detail/workspace, materials, shortages, reports and Add to Production; next protected request denies a revoked line assignment. First login without a factory Profile also works.
- JavaScript DOM checks for exact IDs above 2^53, decimal text, idempotent retries, duplicate clicks, failure drafts, no-store action reads, current-window updates and user/workspace/revocation cleanup. The BOM editor has no Customer Supplies control or payload and previews 10 g as 0.01 KG.

A separate signed dispatch/receiving smoke passed seven checks on a fresh migrated pair: reviewed reciprocal pairing; Healthcare PO/item/line exchange; actual Life Quality release of 10 documented opening-stock units; exact removal of 2 and Stage/Dispatch of the remaining 8; signed Healthcare pending receipt while Healthcare stock was still zero; explicit Warehouse Receiving creating one 8-unit receipt with idempotent replay; and signed acknowledgement back to Life. Life retained its original receipt/release history of 10, removal of 2, dispatch of 8 and net balance zero throughout receipt acknowledgement. This used the real signed LocalTransport and separate database transactions, without mocked business decisions.

The dispatch test starts with documented opening stock and real Quality release. The BOM suite separately verifies new production entering quarantine. They are complementary service tests, not a claim of one continuous browser scenario from production completion through Healthcare receipt. SMTP was unconfigured in the isolated test; in-app notifications and business transactions ran.

A separate real upgrade rehearsal applied the exact 0318 migration chain, inserted five historical fractional raw positions, then applied all four 0319 revisions. The database instance UUID, all original quantities and all original positions remained. Routine inspection and old verified RELEASED stock became normal eligible inventory; genuine HOLD, external ownership and a real flag remained restricted. All 102 source triggers installed and their signals rolled back with the source transaction.

Local and production/cloud source gates pass. Python, Jinja and changed JavaScript syntax checks pass. Test programs, sample data, temporary databases, benchmark fixtures and debugging artifacts are excluded from the production ZIP.

## Measured performance

Measurements are local isolated comparisons, not a DigitalOcean latency guarantee. The 36,000-position fixture has 360 eligible raw positions. For the candidate loader comparison, the 0318 loader and validator are extracted from the supplied baseline and compared with 0319 using the same eligible set. Python `tracemalloc` is enabled for both, which adds overhead. Database pages were populated during setup: “first” means a cold ORM/application read, not an empty operating-system/PostgreSQL page cache.

| Raw candidate read | 0318 first | 0318 repeat | 0319 first | 0319 repeat |
| --- | ---: | ---: | ---: | ---: |
| Elapsed | 6,841.1 ms | 6,066.3 ms | 154.3 ms | 207.8 ms |
| CPU time | 6,676.6 ms | 5,839.0 ms | 90.1 ms | 94.5 ms |
| Database execution/round-trip timing | 361.3 ms | 265.6 ms | 67.3 ms | 116.5 ms |
| SQL queries | 1 | 1 | 1 | 1 |
| ORM rows hydrated | 36,000 | 36,000 | 360 | 360 |
| Peak traced Python allocation | 183.1 MiB | 183.0 MiB | 2.53 MiB | 2.53 MiB |

Eligibility and positive net quantity are filtered in SQL before ORM hydration. The scoped materialized balance CTE prevents the query planner from repeatedly rescanning the canonical balance projection.

The Inventory action-opening comparison uses a 36,000-position receipt. It compares the retained full receipt-detail path with the new bounded 10-position action context, not total module opening time:

| Repeated action-context read | 0318 full detail | 0319 bounded action context |
| --- | ---: | ---: |
| Elapsed | 6,285.3 ms | 70.7 ms |
| SQL queries | 80 | 8 |
| SQL timing | 2,139.0 ms | 50.7 ms |
| CPU time | 5,301.6 ms | 21.3 ms |
| Response size | 24,162,957 bytes | 1,390 bytes |

First reads were 6,887.9 ms and 79.4 ms respectively. The baseline first read increased process RSS by about 220 MiB. The bounded path did not increase the already established process high-water mark; that does not mean the application uses zero RAM.

For a material pool with 1,004 open Work records, a dirty reconcile took 2,130.8 ms, 76 SQL queries and 1,615.3 ms CPU in the recorded run. Ten unchanged checks each used one SQL query and took 0.579–0.836 ms, with no stock or full-netting query. Process high-water RSS remained 314.39 MiB throughout those unchanged checks. This is the material refresh check, not an entire authenticated page request.

A full signed order-detail GET including first login without a factory Profile and dirty reconciliation took 3,426.9 ms (158 Life queries and 42 Healthcare queries). The unchanged second GET took 92.4 ms (37 Life queries and 12 Healthcare queries) and performed no material netting. The HTML response remained 223,613 bytes; this separate full-page test does not claim a network reduction. The JavaScript unchanged-clock check separately verifies that background synchronization does not download an unchanged register window.

## Boundaries and historical conflicts

No live production database, deployment, user permission, pairing, account or stock record was modified. These tests establish the stated isolated service, database and DOM behaviors. They are not full visual browser testing, every-device certification, or live DigitalOcean throughput measurements. The existing invoice, Auto Allocation and Healthcare business workflows were preserved in source; this release did not rerun every historical ERP test.

Historical stock with real ownership/restriction conflicts and independently overlapping legacy commitments remains for authorized review. No claim is made that an unseen production conflict has been corrected. The application's safeguards show the actual reason rather than manufacturing stock or silently altering history. Signed deployment configuration, live credentials, physical inventory and site-specific Quality evidence remain the deployed environment's authoritative inputs.
