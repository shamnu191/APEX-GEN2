# APEX GEN2 0388 · Sierra Healthcare · ASN Booking

## Clear Allocation

Open Operations → ASN Booking → Clear Allocation. The button uses the existing allocation grant, independently of Add ASN Booking. The individual Allocate and Remove Allocation actions keep their existing eligibility checks.

Search by item name, code or batch. A matching batch is highlighted along with the other lots that would be released. One selection covers the entire ASN. Separate receipts with the same batch number appear separately. Locations on the same receipt are summed for display and remain separate in the release and audit. Each booking line contributes to Booked Qty once. Allocated Qty is the unissued reservation. The details pane labels now distinguish the two quantities.

Select All takes a snapshot of the filtered results across pages. You can deselect individual ASNs and review the references and quantities per unit. A different search starts a new selection. Cancel or close to leave the reservations intact. Only Confirm Clear Allocation posts a release. Signed selections and confirmations expire after 30 minutes. Refresh and review again if a selected record changes. If a response is lost, retry the same confirmation to retrieve the original outcome.

The operation includes actual reservations on open New and Approved ASNs. An unreserved Excel instruction alone does not qualify. A successful release retires the selected header's pending batch instructions and records them in the audit so approval cannot recreate the cleared reservation. Later reallocation uses the existing authorized process. The service excludes blocked sources, inaccessible sibling lines, closed or returned records and unreconciled issue evidence. On a partially issued reservation, only the verified unissued remainder is eligible. The Released Allocations stage also counts only this remainder.

## Deployment

The baseline is APEX_0387_DigitalOcean.zip. No new migration, migration marker, permission grant, environment variable or background job is needed. No stock or ASN changes occur at deployment. The two migration histories, Sierra Life code, signed intercompany processing and deploy/app.yaml are unchanged.

1. Deploy the full package with the existing GitHub and DigitalOcean workflow. Retain the live App Spec bindings, database pair, session and signing keys, capacity, PRE_DEPLOY job, probes and graceful drain. Keep automatic migration restricted to PRE_DEPLOY.
2. Check that pairing and both database contracts pass and the new instance is ready before cutover. Open ASN Booking on the new release. Save any open drafts before refreshing an older tab.
3. If needed, roll back the application to 0387 using the same database pair and keys. A rollback keeps committed releases and audit history. Reallocation requires an authorized action.

## Verification on disposable data

- PostgreSQL 16 and Chromium in an isolated local application. The paired read-only gate verified both identities and migration histories, including Healthcare 20261229_0387_returns and Life life_0055_adjust_zero.
- Searching B01 showed the 60 PCS B01 row and 20 PCS B02 row on a 100 PCS booking. Clearing that ASN restored 60 and 20 available at the two original positions. Both physical balances stayed at 5,000. The other ASN retained its 100 PCS on B01. The selected ASN stayed Approved with 100 booked, zero allocated and 100 remaining to allocate. PO totals and delivery date were unchanged.
- Two lines with 150 booked included two receipts labelled B01 and three positions for that label. The separate lots remained identifiable. A mixed-unit check kept KG and PCS separate. An ASN added after selection was excluded.
- A filtered selection of 27 ASNs spanned two pages. Deselecting one released 405 PCS on the other 26, including Approved and New Excel reservations. Reapproval after clearing a New reservation did not restore the instruction. Authorized reallocation remained possible.
- View-only, creation-only, revoked, wrong-user, tampered, duplicate and missing-confirmation attempts were rejected. Allocation-only access succeeded. Empty warehouse scope, flagged stock, pending instructions without reservations, cancelled, rejected and not-delivered records were excluded.
- With a synthetic confirmed transfer of 12 against 80 reserved, only 68 were released. The history stage showed 68, issued stayed 12 and the remaining requirement was 88 of 100. A fully consumed reservation was excluded.
- Concurrent identical submissions and an independent competing review produced one release. A retry after commit returned the recorded result. A concurrent change to issue progress under the Transfer Out locks rejected the whole selection, including a second unaffected ASN. No new physical stock movements were recorded. Audit entries identified the actor, reference, source positions, batches and amounts.
- Desktop 1440 × 900 and touch emulation 390 × 840 covered search, Enter, filters, grouped rows, paging, cross-page selection, the 180 PCS warning, Cancel, Escape and dark styling. The browser issued no allocation list request before opening or while typing. A double click sent one confirmation. The affected cards and selected preview refreshed without losing the register filter or selected ASN.
- With warm authorization, listing 2 and 27 matches each used two SQL statements. Select All and review each used one data query in both cases. These are local observations.

The tests used synthetic records, the Excel validation and creation services, and simulated competing issue progress. They did not run a live customer dispatch, a production Excel upload, a physical phone test or a DigitalOcean rollout. Production volumes and timings remain unverified.
