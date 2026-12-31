# APEX GEN2 0398

## Warehouse operation

In Sierra Healthcare open Inventory → Damage and Samples. The Active filter includes stock awaiting clearance, remaining samples and earlier requests awaiting approval. Use All records to find a completed delivery or a released record. The register opens with no selection. Search with Enter or Search.

- New Record starts with the type. Select one product and receipt, check the shelves and enter the quantities. Each shelf retains its own balance. Review alone has no inventory effect.
- Mark as Damaged supports multiple verified photos and documents. Damage stays on its original shelves. Remove releases only what remains. Clear from Warehouse needs the destruction serial and physical removal confirmation. Its Destruction Form is separate from Damage Proof.
- Add to Samples sets goods aside immediately. Deliver Samples posts the reviewed split on Confirm. Customer and Requested By are recorded separately from the signed-in operator. New deliveries need no approval. Delete reverses only that delivery and puts those units back into samples at their original positions. Use Remove separately to free the remaining samples. Eligibility is checked again for current restrictions and expiry.
- Holds reduce availability once. Only clearing damage, delivering samples and reversing a delivery produce new physical ledger entries. The older approval route remains available for earlier pending requests. No legacy quantity is reserved or deducted on upgrade. The Warehouse Receipt damage report is independent.

## Product identity and stock

Use Master Data → Items → Edit → Flavours to configure child codes. Keep the original parent as the sales item. Use the exact flavour code in stock entry or Excel. An ambiguous parent or trade code requires a choice. Omitted flavour definitions remain intact. Deactivation preserves linked stock history.

An Inventory editor with Inventory Summary access can open the selected item → Unassigned Flavour → Assign Flavour. Check the receipt and every listed location, choose the flavour and confirm. The assignment applies to that receipt and its positions. It does not create stock or allocate an order. The last assignment removes the unassigned section. An ordinary product retains its existing Stock Details control.

The Inventory Summary export keeps the parent totals and adds Flavour Stock for matching configured receipts. The ASN request workbook is unchanged.

## Rollout and rollback

Keep the existing App Spec, PostgreSQL bindings, session and event keys, storage bindings, normal paired PRE_DEPLOY job, readiness checks and worker drain. The three reviewed Healthcare revisions follow 20261231_0397_asn_evidence in both migration directories. They add child codes and a nullable receipt relationship, shelf records with exact positions and an event ledger, and staged proof owners with verified file links. The receipt ownership constraint enforces new values without a full historical validation scan. Life retains life_0056_task_files. There is no data backfill or new cross-workspace write.

1. Check both database identities and the current backup. Let PRE_DEPLOY run once. It must verify the paired targets, migrations, document registry and both schema contracts. Web startup remains read-only.
2. Require /readyz on the candidate and allow the old workers to drain before enabling operational use of the new functions. Confirm Damage Proof and Destruction Form in Healthcare Document Storage Settings. Both default to required and use the existing inventory damage destination when configured. Verify the approved OneDrive folder and permitted file types. No new credentials are included.
3. Check one authorized record, its shelf totals and a read-only account. Verify actual camera capture and remote retrieval on the devices used by warehouse staff.
4. If cutover fails before new activity, keep the verified 0397 service on the additive schema. Preserve the migration history. Once new shelf or flavour activity exists, retain 0398-aware stock and code guards during any rollback. Older code cannot enforce these reservations or preserve flavour selections in new postings. Prefer a forward repair. Do not drop tables, remove evidence, stamp versions or replay movements.

## Verification on disposable data

- Compared the supplied 0397 CMDOR source with the previous release. Exercised the paired upgrade with existing posted damage, approved, rejected and pending samples. Four original 50-unit positions remained 49, 49, 50 and 50. All four detail pages rendered. Paired 0397 checks accepted the expanded databases.
- Also applied the histories to two blank local databases and provisioned reciprocal identity and schema evidence in a disposable setup harness. Individual unpaired initialization stopped at the verification gate until pairing. After pairing, PRE_DEPLOY initialized the registry and the read-only gate passed. This exercised a freshly provisioned pair. It does not establish unattended provisioning of unpaired databases. The combined app returned 200 on /healthz and /readyz and redirected unauthenticated requests for both workspaces.
- Ran the complete 15-action same-label example twice. Strawberry remained 25. Vanilla finished at 90 physical and 90 usable after one clearance. Checked D1 and D2 separately, repeated undo, undo after release, zero-balance reopening and simultaneous final deliveries. Only one competitor succeeded. The nine physical position movements were retained. Tested expiry, denial of excess quantities and unauthorized actions. Separately verified 100 → 92 → 100 physical with 20 → 12 → 20 sample units and 80 usable, and 100 → 80 physical after damage clearance. Cross-checked ledger, Summary, shelf quantities and movement labels.
- Used local PostgreSQL and a simulated OneDrive provider for two PNGs and a PDF plus a separate destruction form. Checked rejected proof, reused tickets, retry, repeated clearance, removal, replacement, restricted warehouse access and unchanged stock during document corrections.
- Tested a 60/40 stock import for the same batch and dates, an unchanged Item Master round trip, leading zeros, deactivation, wrong parent, ambiguous identifiers, duplicate code races and inventory import retries. Checked international receipt posting and pending allocation. A mixed hospital return kept the exact child IDs. One 50-unit booking drew 30 Vanilla and 20 Strawberry from two B01 receipts. Availability returned from 75 to 125 after release.
- Tested the plain item, A001 and B002 assignments, one active flavour with 46 receipts, two shelves, two users, stale confirmation, cancellation, view-only access and filtered Excel. Chromium desktop and 390 × 844 dark mobile emulation exercised assignment against local endpoints. Proof interactions, repeated camera input, drag and drop, retry, clearance and sample splits used browser fixtures. Mobile simulation is separate from physical phone and installed PWA testing.

## Local performance observations

Warmed synthetic PostgreSQL measurements are indicative. For the Inventory upload comparison, both service versions used the same disposable schema. Confirmation was measured through flush before rollback.

| Operation | 0397 SQL calls | 0398 SQL calls | Median elapsed ms, 0397 → 0398 | Median process CPU ms, 0397 → 0398 |
| --- | ---: | ---: | ---: | ---: |
| 100-row plain-item preview | 3 | 2 | 57.6 → 62.1 | 54.5 → 61.1 |
| 10-batch confirmation | 54 | 34 | 59.7 → 40.8 | 35.7 → 22.5 |
| Summary parent query | 1 | 1 | 22.44 → 24.40 | 1.79 → 1.87 |
| Stock detail query | 1 | 1 | 15.61 → 17.52 | 1.07 → 1.50 |
| Two-position live query | 1 | 1 | 10.67 → 13.94 | 1.65 → 2.34 |

The initial inventory comparison showed extra read cost for the live shelf checks. Peak process RSS was 313628 and 314624 KiB respectively. PostgreSQL plans used the position and folded code indexes. Item detail expansion scopes position lookups and skips repeating parent operations totals on flavour pages. Final warmed Damage and Samples register and detail requests measured 9.41 and 13.06 ms with 7 and 12 SQL statements including user context. Item, batch and position lookups took 5.83, 22.85 and 39.27 ms with 5, 6 and 6 SQL statements. No polling or background document reads were added.

Checks used synthetic local records. No live DigitalOcean cutover, production data, genuine OneDrive transfer, physical handset camera, signed live factory handover or desktop Excel session was used. Outgoing email was unavailable in the isolated booking test. External delivery and production performance remain unverified.
