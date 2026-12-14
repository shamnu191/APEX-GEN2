# FactoryFlow 0309 • Verification record

> This document records its original build. For current instructions and verification, see [0319 release notes](RELEASE_0319.md) and [Factory operations](FactoryFlow.md). Older Raw Lots and routine raw inspection instructions are superseded.

> Historical 0309 reference. For the current 0312 setup and operating instructions, see [Factory operations](FactoryFlow.md). Current verification is in [0312 verification](Verification-0312.md).

December 12, 2026. All records were fictional and existed only in isolated PostgreSQL 16.2 databases. The test process used Python 3.12, the APEX runtime and headless Chromium. The production ZIP excludes test code, fixture logins, secrets, backups and seed orders. No live deployment, production read or production data change took place.

## Signed order-to-receipt pilots

The tests used both APEX applications, real PostgreSQL transactions, the signed exchange, authenticated request contexts with a test identity and the actual manufacturing, dispatch and receipt services. They did not simulate the final balances by writing the expected result. Some preparatory steps used direct synthetic account and master setup. The test did not drive a real employee through every form.

| 100-unit pilot | Physical receipt | Accepted missing | Good Healthcare inventory | Outstanding after approval | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Single shipment | 100 | 0 | 100 | 0 | Completed |
| 40 + 60, one damaged | 100 | 0 | 99 | 0 | Completed |
| 40 + 60, one damaged and one missing | 99 | 1 | 98 | 0 | Completed |

- The single-shipment run used an approved confirmation, opening material, a real slot, issue of 0.100 kg, completed output of 100, automatic quarantine, a passed check and manual release. The dispatch reached Healthcare, which recorded warehouse receipt and returned a signed acknowledgement. Final signed progress on the original PO showed zero outstanding.
- Both split trials started from fresh copies of 0308 and passed the normal two-workspace upgrade. The requester approved the first 40-unit shipment. The discrepancy stayed open until the customer approved the proposed resolution. Receiving the last 60 completed the PO. The shortage run recorded 38 good plus one damaged in the first receipt. The missing unit never entered Healthcare stock.
- JSON and Excel results agreed for receipt, settled quantity, pending delivery and discrepancy. The order report had 26 matching columns and the two shipment rows had 23 columns. All nine report layouts had aligned JSON headings and values. A later export check confirmed numeric whole-unit aggregates and text IDs. An email preparation warning concerned the synthetic account without a working mailbox. No live email was sent.

## Routing, masters and sales commitments

One Healthcare order containing the three production lines and a fourth unknown item created one Life parent, three stable children and four work items. The unknown product, wrong name, inactivity, incompatible unit, absent BOM and draft BOM all prevented a requirement for that item. A deliberately inconsistent UOM was supplied in a rolled-back fixture because assigned units are locked in the editor. Saving the corrected product and approving its BOM resumed that work automatically. It reused the existing Bakery child and increased the pending supply from 0.059 to 0.159, exactly 40 × 0.0025. Rechecking added nothing and retained the other item's approved quantity of nine. The signed progress update succeeded.

Separate one-line and two-line orders created only the necessary children. Repeated delivery caused no duplicates. A two-date proposal for 6 + 3 out of 10 and a later declined revision preserved the approved schedules. See the component checks below for identity, approval and workbook details.

## Production, Quality and authorizations

| Check | Observed result |
| --- | --- |
| Material reconciliation | Released stock supported 600 of 1,000 pieces. Two simultaneous orders could reserve no more than the shared 140 and 18 available. Fractional receipt and Quality release restored readiness. |
| Calendar | Parallel slots on different lines succeeded. Simultaneous confirmation of an overlapping slot produced one success and one conflict. |
| Execution | The tests covered lot issue, actual use, returns, corrections, production losses, interruptions and opening stock. A completed 500-unit batch first showed 500 in quarantine. |
| Quality | A 400 release and 25 rejection left 75 in quarantine. Failed or pending checks, missing evidence, a hold and unauthorized release attempts were blocked. A concurrent release produced HTTP 200 and 422, adding five units once. The separate release grant and recorded verification are mandatory. No elapsed-time release task is installed. |
| Physical eligibility | A hold prevented picking or later dispatch of staged stock. Excess quantity, expired lots and repeated dispatch were refused. A 200-unit dispatch reduced a tested 500-unit physical position to 300. |
| Line, supplier and customer restrictions | The extended non-admin suite passed 520 assertions. It covered current and legacy grants, revocation, separate customers on one supplier and line, an empty restricted list, authorized removal of limits, mixed-customer batch exclusion, evidence access, uploads, reports and exports. Invalid customer codes and unconfirmed restriction removal were blocked. These assertions include repeated route and scope checks. |
| Language and layout | The mounted Life shell rendered desktop order, report, planner and production views. Chromium switched the dashboard to Arabic over a local HTTP server, followed the 303 redirect and rendered RTL dashboard, orders and detail at 390 px. Selected desktop and mobile views showed no duplicate FactoryFlow IDs or page-width overflow. Master, planner and production component runs used a controlled outer shell. |

## Upgrade, recovery and packaging

- The local upgrade advanced one revision per workspace. A separate populated 0308 run retained the same original Healthcare PO, requester and supplier IDs and Life PO, linked customer, item name, line ID, supplier ID and 99,999,999-unit quantity. The migration created zero manufacturing Work and Item classifications from that history.
- The reciprocal signing check passed on a paired test installation. A newly initialized pair correctly warned about missing peer records before the fixture pairing. The Factory history transition is an independent readiness condition. Tests supplied the required test transition state where the full application needed it. No live transition or real identity repair was attempted.
- Both PostgreSQL custom-format archives restored into a separate clean local PostgreSQL server. The check matched four work items, 100 ordered, nine confirmed and zero produced in that particular routing fixture. Strict pairing verification also passed on the restored pair.
- The production cloud source check verified Healthcare head `20261212_0309_factory` and Life head `life_0023_factoryflow`. The cloud Healthcare profile has 202 revisions and Life has 23. The previous migration hashes were preserved. The local profile was used for database execution.
- Final syntax checks covered 1,738 Python files, 37 new or changed Jinja templates and seven new or changed JavaScript files. The application smoke pass returned HTTP 200 for 42 requests including dashboard choices, work, planning, Quality, inventory, shipping, the nine reports and corresponding exports. The previous Order Requests and Confirmed Orders links, earlier-order lists and an authorized parent PDF also worked. Old history and export shortcuts for a managed PO returned 404.

## Cache and performance

On the mounted order page with a completed two-shipment order, five warm full reads averaged 30 SQL statements, 121.02 ms elapsed, 95.49 ms CPU and 222,519 response bytes. Five matching signed cursor and ETag checks averaged 13 statements, 14.01 ms elapsed, 11.15 ms CPU and zero body bytes. Process peak RSS was 288,524 KiB in both samples. A subsequent line-table update invalidated that cursor and returned HTTP 200. The unchanged check is a server-side cache validation measurement. It does not measure browser storage throughput or guarantee production latency.

See the master benchmark below for the comparison to 0308. It showed extra database work and latency for the richer finished-product list. The selected measurements do not imply a speedup for every screen.

## Before rollout

- Validate the target database size, free disk, lock windows, backup policy and actual cloud profile on a restored staging pair. The optional Docker Compose profile was parsed but not started. No App Platform image was deployed.
- Use real roles and actual factory calendars to approve the workflow. Verify Microsoft 365 sign-in, live supplier email delivery, browser cache behavior after logout and account changes, production identity bindings, and handheld devices. There was no load test at customer volume or exhaustive unrelated ERP regression suite.
- The signed customer portal is the existing Healthcare workspace. Local supplier and customer scope do not provide independent external tenant onboarding. Some original English labels, errors and workbook headers remain. Raw-material receiving uses the confirmed material PO path. International raw-container tracking was outside the verified path.
- Check the [coverage matrix](FactoryFlow-Coverage.md) for remaining requirements, including third-party administration, delegated approvals, API coverage, alerts and evidence storage. The existing customer requester rule governs decisions. No regulatory recipe, hold duration or testing criterion is supplied.

## Component test notes

Each component section describes its own fixture. The separate integrated pilots above cover the signed path through dispatch and receiving.

## Healthcare and intercompany exchange

PostgreSQL 16.2, separate upgraded Healthcare and Life databases, synthetic records only. Issued real Procurement POs and dispatched them through the authenticated APEX transport. The three-line order created three children. An additional fourth, unknown item on the same order stayed blocked without affecting its siblings. Subsequent one-line and two-line orders created one and two children. Seven source lines produced six children with no duplicate products. An identical signed delivery was ignored. Existing Life products were resolved by exact code, name and piece UOM with different local primary keys. A signed customer acceptance of 6 plus 3 on two dates against 10 produced approved quantity 9 in both canonical supplier ledgers. A later rejected revision preserved 9. A repeated decision and an Admin acting outside requester ownership were blocked. The customer projection revision clock advanced, the Excel response succeeded, and Arabic RTL and English order sections rendered in Flask. These checks did not exercise a browser session, real tenants, physical shipment settlement or production data.

An isolated 20-render sample of the four-line customer panel averaged one SQL statement, 6.81 ms elapsed time and 6.57 ms process CPU per render once warm. The whole QA Python process peaked at 277,164 KiB. These numbers exclude the surrounding PO screen, network and browser. They do not predict DigitalOcean performance. The previous application did not have this panel.

## Masters and measured list performance

An isolated PostgreSQL 16.2 database with the Life migration, Flask factory routes and a test login and outer page shell was used. Checks covered both templates, preview and commit, duplicate BOM rejection, two materials, filtering, server lookups, exports, custom units, a fourth line, customer supply, decimal conversion, draft replacement, preservation of retired versions, stale submission rejection and denial of approval without the grant. Headless Chromium exercised seven master list and editor pages in English at 1366 px and Arabic RTL at 390 px. Committed lookups, add/remove, unit selection, raw upload preview and browser commit passed. Both master table definitions compiled in the APEX customization registry. The language switch translates controls and layout. Some validation messages remain in English. Names and user-entered notes retain the entered language.

A local read benchmark used 1,000 additional classified Items split equally across the categories, with a draft per finished product. Median of nine warm calls, page size 10. Timings cover server list retrieval with access context primed and Python allocation tracing enabled. They exclude login, HTML rendering and network time. CPU is Python process CPU time. Memory is peak traced Python allocations per call.

| Retrieval | SQL statements | Elapsed ms | CPU ms | Peak KiB |
| --- | ---: | ---: | ---: | ---: |
| 0308 general Item query | 2 | 7.89 | 6.59 | 57.98 |
| Raw Materials | 2 | 10.22 | 7.17 | 50.48 |
| Finished Products including line filter and BOM states | 4 | 11.51 | 8.67 | 46.81 |

The added classification and BOM details cost time on this fixture. Page queries use bounded batches. These measurements cannot predict DigitalOcean or browser-cache performance.

## Raw inventory and purchasing

A local PostgreSQL 16.2 copy of 0308 accepted the measure migration. Two test components at 0.20 and 0.03 per piece, with 140 and 18 released and an extra lot held, allowed exactly 600 of 1,000 units. A competing 101-unit order had zero capacity. Supplier drafts grouped the resulting 80.20 and 15.03 shortages. Reducing the first commitment to 600 left draft balances of 0.20 and 3.03. A 500-unit test issue drew 100 and 15, and returning 0.2 of each left 40.2 and 3.2 with 100 and 6 producible. Recalculation retired the first shortage and kept 2.83 on the second. A simulated placed order entered the supplier review state. Confirmation and a 2.83 receipt passed through the open-order query and receipt workflow. The second order stayed at six until manual release, then supported 101. These service and route tests isolated session authorization and commit handling. Live email and delivery were not exercised.

Two simultaneous PostgreSQL transactions on independent Life sessions committed in 0.163 and 0.309 seconds in the local concurrency run. Both shared exactly 140 and 18 units of reserved raw stock across the two competing requirements and yielded a single draft with two lines. This run isolated administration lookup, notification and publication side effects. Material requirements, stock, incoming supply and consumption XLSX exports were reopened with four, three, one and two data rows respectively. Primary identifiers were checked as text.

## Planner and Healthcare workbook

PostgreSQL 16.2, Flask domain harness, simulated planner permissions and base shell. Verified creating named shifts, adjusting limits, multi-work allocations, simultaneous slots across lines, overlap and changeover blocks, required approval after changing a deadline, version conflict, line minimum, maintenance start block, start and completion, Day / Week / Month, search, XLSX and suggestions. Healthcare template and parser produced valid string IDs for two codes with leading zeros, and blocked duplicate, missing, formula, fractional and zero rows. Browser and permission testing of the complete Healthcare wizard are separate from this parser test.

Chromium rendered the actual planning view in English at 1,366 pixels and Arabic RTL at 390 pixels, with no page-width overflow or JavaScript errors in this test. Both views selected suggested times. The Healthcare Create PO browser test used the actual template, script and PostgreSQL-backed upload parser with controlled supplier search and outer layout. Two uploaded rows of 11 and 22 reached Review as 33 total. Reimport was blocked. The test stopped before creation and supplier placement.

Two concurrent confirmations for the same production line and time produced one successful update and one 422 conflict. A warm 20-render sample for one line and its weekly bookings averaged 12 SQL statements, 25.54 ms elapsed and 19.69 ms process CPU per render, with peak Python process memory of 155,012 KiB. The fixture used an isolated PostgreSQL 16.2 cluster, shared test app context, simulated authenticated grants and a minimal outer shell. These figures exclude normal login, the full office layout and external network latency. Build 0308 had no corresponding planner screen.

## Shipment and receipt component checks

Isolated PostgreSQL service tests exercised a released quantity of 80 from 100 produced. The checks blocked excess picks, expiry, a Quality hold before or after picking, dispatch pending approval, repeat dispatch and excess residual quantities. Picking and approving 20 reduced physical stock from 100 to 80 only on dispatch. A simulated signed-inbox receipt acknowledgement for 18, including one damaged unit, left a discrepancy. The test settled two missing units with a buyer decision, then rejected and cancelled a separate pick of 60. Replaying a staging key did not duplicate it.

A separate Healthcare PostgreSQL fixture used dispatch batches of 15 and 5. Three receipt lines of 12, 3 and 5 included two damaged units, leaving 18 units in inventory. Tests rejected a wrong batch, altered dates, excess lot quantities and repeat over-receipt, and replaying the first receipt key was idempotent. Ordinary stock entry still rejected current-day MFG. Both English and Arabic shipping templates rendered in an isolated layout with unique explicit IDs and inline JavaScript passed syntax checks. These service tests used controlled actors, fixture dispatch data and local approval calls. They did not verify live transport, real accounts, physical controls or browser interaction.
Both isolated databases retained Partially Dispatched after all 20 approved units on a 100-unit PO were received. The remaining 80 unconfirmed units prevented a Received status.
